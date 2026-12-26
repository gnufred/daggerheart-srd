"""Generate offline and hosted editions, without changing the English source audit."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from lxml import etree, html

from catalog import (AUDIT, BASE, ENGLISH, MARKER, MECHANIC, ROOT, VERSION, digest,
                     load, passages, read_english, signature, status)
from review import validate_report


def numbers(text):
    plain = MARKER.sub('',text)
    plain = re.sub(r'(\d+)(?:st|nd|rd|th)\b',r'\1',plain)
    return Counter(MECHANIC.findall(re.sub(r'(\d+)s\b',r'\1',plain)))


def render(el,tags,value):
    """Only copy source tags and attributes. Text and tails are escaped on output."""
    if not value.strip() or not MARKER.sub('',value).strip():
        raise ValueError('empty translation')
    if Counter(MARKER.findall(value)) != Counter((s,str(i+1)) for i in range(len(tags)) for s in ('','/')):
        raise ValueError('missing or duplicated marker')
    anchors = [n for n in el if n.get('class') == 'page-anchor']
    icons = [n for n in el if n.tag == 'img']
    for node in list(el):
        el.remove(node)
    el.text = None
    for node in anchors:
        node.tail = None
        el.append(node)
    stack = [(None,el)]
    def emit(text):
        parent = stack[-1][1]
        if len(parent):
            parent[-1].tail = (parent[-1].tail or '') + text
        else:
            parent.text = (parent.text or '') + text
    start = 0
    for m in MARKER.finditer(value):
        emit(value[start:m.start()])
        close,key = m.groups()
        if close:
            if key != stack[-1][0]:
                raise ValueError('unbalanced markers')
            translated = stack.pop()[1].text_content()
            original = tags[int(key)-1]
            # PDF emphasis sometimes covers only the space between phrases.
            if not translated.strip() and not (translated.isspace() and
                    original.tag != 'a' and original.text_content().isspace()):
                raise ValueError('empty marker')
        else:
            src = tags[int(key)-1]
            node = html.Element(src.tag,dict(src.attrib))
            stack[-1][1].append(node)
            stack.append((key,node))
        start = m.end()
    emit(value[start:])
    for image in icons:
        image.tail = None
        el.append(image)


def ui(tree,preview):
    labels = json.loads((BASE.parent/'interface.json').read_text())
    tree.set('lang','fr')
    used = {'Download for offline reading'}
    for el in tree.xpath('//title|//meta[@name="description"]|//header//*|//header|//aside[@id="index-panel"]|'
                         '//div[@class="sidebar-heading"]//*|//nav|//button|//main|//footer/h2|//summary[not(ancestor::nav)]'):
        for attr in ('aria-label','title','content',None):
            old = el.get(attr) if attr else el.text
            if old and old.strip() in labels:
                used.add(old.strip())
                new = old.replace(old.strip(),labels[old.strip()])
                if attr:
                    el.set(attr,new)
                else:
                    el.text = new
    # The cover heading follows an empty page anchor, so it is a tail in lxml.
    anchor = tree.find('.//h1[@class="cover-title"]/span[@class="page-anchor"]')
    anchor.tail = labels[anchor.tail]
    script = tree.find('.//script')
    for key,value in labels.items():
        literal = "'"+key+"'"
        if literal in script.text:
            script.text = script.text.replace(literal,json.dumps(value,ensure_ascii=False).replace('<','\\u003c'))
            used.add(key)
    if set(labels)-used:
        raise ValueError(f'Unmatched reader strings: {set(labels)-used}')
    for el in tree.xpath('//footer/p|//details[@class="source-front-matter"]/p'):
        el.set('lang','en')
    if preview:
        tree.find('.//div[@class="reader-brand"]').text = 'Brouillon · SRD français'
        tree.find('.//title').text += ' · Brouillon'


def navigation(tree):
    targets = {el.get('id'):el for el in tree.xpath('//*[@id]')}
    for link in tree.xpath('//nav//a[@data-section]'):
        target = targets[link.get('data-section')]
        suffix = ''
        if ' · ' in link.text and ' · ' not in target.text_content():
            other = link.xpath('../../ul//a')[0]
            suffix = ' · ' + targets[other.get('data-section')].text_content()
        link.text = target.text_content().strip() + suffix
        if target.get('lang'):
            link.set('lang',target.get('lang'))
    for el in tree.xpath('//th[@data-label]|//td[@headers]'):
        if el.tag == 'th':
            el.set('data-label',el.text_content().strip())
        else:
            parts = list(dict.fromkeys(targets[k].text_content().strip() for k in el.get('headers').split()))
            if len(parts)>1 and all(p.isdigit() for p in parts):
                parts = [parts[0]+'–'+parts[-1]]
            el.set('data-label',' / '.join(parts))


def structure(tree):
    return {field:Counter(tree.xpath(f'//@{field}')) for field in
            ('id','href','headers','colspan','rowspan','src','data-source-refs','data-index-heading',
             'data-figure-ref','data-source-pages','data-source-unit','class')}


def inventory(tree):
    refs = set(' '.join(tree.xpath('//@data-source-refs')).split())
    refs.update(tree.xpath('//@data-figure-ref'))
    empty = tree.xpath('//*[@class="cell-value" and not(normalize-space(.))]/..')
    filled = sum(any('source-fill-' in el.get('class', '') for el in (cell,cell.getparent()))
                 for cell in empty)
    return dict(
        source_pages=len(tree.xpath('//*[@class="page-anchor"]')),
        source_structure_references=len(refs),
        responsive_tables=len(tree.xpath('//article//table')),
        rendered_empty_cells=len(empty),
        rendered_empty_cells_with_fill=filled,
        stat_blocks=len(tree.xpath('//*[starts-with(@class,"stat-block ")]')),
        domain_cards=len(tree.xpath('//*[@class="card-heading"]')),
        source_illustrations=len(tree.xpath('//article//img')),
        rendered_list_items=len(tree.xpath('//*[@class="list-row"]')),
        index_headings=len(tree.xpath('//*[@data-index-heading]')),
        source_links_rendered=len(tree.xpath('//article//a[ancestor-or-self::*[@data-source-refs]]')),
    )


def french(preview):
    tree = read_english()
    original = structure(tree)
    rows = {}
    for file in BASE.glob('*/*.jsonl'):
        for item in load(file):
            if item['id'] in rows:
                raise ValueError('Duplicate entry '+item['id'])
            rows[item['id']] = item
    counts = Counter()
    warnings = []
    for _,source,el,tags in list(passages(tree)):
        key = source['id']
        item = rows.pop(key)
        if any(item.get(k)!=v for k,v in source.items()):
            raise ValueError(f'Stale source {key}')
        state = status(item)
        if state == 'retained' and not preview and item.get('review') != signature(item):
            raise ValueError('Incomplete release: unreviewed retention '+key)
        if item.get('previous') and not preview:
            raise ValueError('Unresolved source change '+key)
        counts[state] += 1
        if state == 'missing':
            el.set('lang','en')
        elif not item.get('retained'):
            if numbers(item['en']) != numbers(item['fr']):
                warnings.append(key)
            try:
                render(el,tags,item['fr'])
            except ValueError as exc:
                raise ValueError(f'{key}: {exc}') from exc
    if rows:
        raise ValueError('Unexpected translation IDs')
    if not preview and (warnings or set(counts)-{'retained','verified'}):
        raise ValueError(f'Incomplete release: {counts}, check numbers in {warnings[:10]}')
    if not preview:
        validate_report()
    ui(tree,preview)
    navigation(tree)
    result = serialize(tree)
    rendered = html.document_fromstring(result)
    if structure(rendered) != original:
        raise ValueError('French reader changed source anchors, links, tables, references or illustrations')
    english = json.loads(AUDIT.read_text())
    measured = inventory(rendered)
    expected = dict(english, domain_cards=210)
    for key, value in measured.items():
        if expected[key] != value:
            raise ValueError(f'French {key} count {value} differs from English {expected[key]}')
    return result,dict(**measured,version=VERSION,language='fr',preview=preview,coverage=counts,
                       numeric_warnings=warnings,html_sha256=digest(result),english_sha256=digest(ENGLISH.read_text()))


def serialize(tree):
    return '<!doctype html>\n'+html.tostring(tree,encoding='unicode',method='html')+'\n'


def hosted(document,lang):
    tree = html.document_fromstring(document)
    other,name = ('fr','Français') if lang=='en' else ('en','English')
    link = html.Element('a',{'class':'toolbar-button','id':'language-switch',
                             'href':'../'+other+'/','lang':other,'hreflang':other})
    globe = etree.SubElement(link, 'svg', {
        'aria-hidden': 'true', 'width': '15', 'height': '15', 'viewBox': '0 0 16 16',
        'fill': 'none', 'stroke': 'currentColor', 'stroke-width': '1.4',
    })
    etree.SubElement(globe, 'circle', cx='8', cy='8', r='7')
    etree.SubElement(globe, 'ellipse', cx='8', cy='8', rx='3', ry='7')
    etree.SubElement(globe, 'path', d='M1 8h14')
    etree.SubElement(link, 'span').text = name
    tree.find('.//div[@class="toolbar-start"]').append(link)
    # Only the hosted cover offers downloads. A saved file never needs its sibling.
    note = tree.find('.//p[@class="cover-note"]')
    downloads = etree.SubElement(note.getparent(),'p',{'class':'cover-note'})
    prompt = 'Download for offline reading'
    downloads.text = (json.loads((BASE.parent/'interface.json').read_text())[prompt]
                      if lang == 'fr' else prompt) + ' · '
    for code, label in [('en','English'),('fr','Français')]:
        name = f'daggerheart-srd-{VERSION}' + ('.fr' if code == 'fr' else '') + '.html'
        item = etree.SubElement(downloads,'a',href='../'+name,download=name,lang=code)
        item.text = label
        if code == 'en':
            item.tail = ' · '
    style = etree.SubElement(tree.find('head'),'style')
    style.text = """
a.toolbar-button { color: inherit; text-decoration: none; }
@media (max-width: 480px) { .reader-brand { display: none; } }
"""
    script = etree.SubElement(tree.find('body'),'script')
    script.text = (ROOT/'reader/language.js').read_text()
    return serialize(tree)


def build(output,preview):
    document,report = french(preview)
    output.mkdir(parents=True,exist_ok=True)
    (output/'index.html').write_text((ROOT/'reader/root.html').read_text())
    for lang,text in [('fr',document),('en',ENGLISH.read_text())]:
        (output/lang).mkdir(exist_ok=True)
        (output/lang/'index.html').write_text(hosted(text,lang))
        name = f'daggerheart-srd-{VERSION}'+('.fr' if lang=='fr' else '')+'.html'
        (output/name).write_text(text)
    (output.parent/f'audit-{VERSION}.fr.json').write_text(json.dumps(report,indent=2)+'\n')
    print(report['coverage'], 'Numeric warnings:',len(report['numeric_warnings']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preview',action='store_true',help='allow English fallback for local testing only')
    parser.add_argument('--output',type=Path,default=ROOT/'.local'/'daggerheart-srd')
    args = parser.parse_args()
    build(args.output,args.preview)
