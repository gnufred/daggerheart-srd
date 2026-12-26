"""Export the verified English SRD as versioned, contextual French translation units."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from lxml import html

ROOT = Path(__file__).resolve().parents[1]
VERSION = '2.0'
BASE = ROOT / 'translations' / 'fr' / VERSION
ENGLISH = ROOT / f'daggerheart-srd-{VERSION}.html'
AUDIT = ROOT / f'audit-{VERSION}.json'
MARKER = re.compile(r'\{(/?)(\d+)\}')
MECHANIC = re.compile(r'(?<!\w)[+−-]?(?:\d*d\d+(?:[+−-]\d+)?|\d+)(?!\w)', re.I)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def read_english():
    source = ENGLISH.read_text()
    report = json.loads(AUDIT.read_text())
    if report['html_sha256'] != digest(source):
        raise ValueError('Rebuild and verify English before exporting')
    return html.document_fromstring(source)


def group(page):
    for end, name in [(2,'contents'),(6,'creation'),(9,'domains'),(31,'classes'),
                      (38,'ancestries'),(45,'origins'),(55,'rules'),(74,'equipment'),
                      (84,'loot'),(96,'gm'),(158,'adversaries'),(180,'environments'),
                      (189,'campaign'),(206,'supplements'),(224,'cards')]:
        if page <= end:
            return f'{name}/{page:03}.jsonl'
    raise ValueError(page)


def encode(element):
    """Keep structural anchors/images in place. Number only inline styling and links."""
    tags = []
    def visit(node):
        result = node.text or ''
        for child in node:
            if child.tag != 'img' and child.get('class') != 'page-anchor':
                if child.tag not in ('strong','em','span','a'):
                    raise ValueError(html.tostring(node, encoding='unicode')[:300])
                tags.append(child)
                n = len(tags)
                result += f'{{{n}}}' + visit(child) + f'{{/{n}}}'
            result += child.tail or ''
        return result
    return visit(element).strip(), tags


def passages(tree):
    section = 'daggerheart'
    positions = Counter()
    seen = set()
    for el in tree.find('.//article').iter():
        if 'data-index-heading' in el.attrib:
            section = el.get('id')
        if el.get('class') == 'sphere-examples':
            continue
        if el.tag not in ('p','h1','h2','h3','h4','h5','h6','caption') and el.get('class') not in (
                'list-content','cell-value','tier-value','toc-label') and not (
                el.tag == 'span' and 'data-source-unit' in el.attrib):
            continue
        if el.get('class') == 'cell-value' and el.find('./span[@class="tier-value"]') is not None:
            continue
        holder = el
        while holder is not None and 'data-source-refs' not in holder.attrib:
            holder = holder.getparent()
        if holder is None or holder.get('data-source-pages') == '1':
            continue
        refs = holder.get('data-source-refs').split()
        if not refs:
            if el.text_content().strip():
                raise ValueError(el.text_content())
            continue
        page = int(refs[0].split('.')[0])
        en,tags = encode(el)
        if not en:
            continue
        role = (el.get('class') or el.tag).split()[0]
        stem = f'{refs[0]}.{role}'
        positions[stem] += 1
        key = f'{stem}.{positions[stem]}'
        if key in seen:
            raise ValueError(key)
        seen.add(key)
        shape = [(t.tag,sorted(t.attrib.items())) for t in tags]
        fingerprint = digest(json.dumps([en,shape],ensure_ascii=False))[:20]
        unit = dict(id=key,section=section,refs=refs,source=fingerprint,en=en)
        yield group(page),unit,el,tags


def signature(entry):
    return digest(json.dumps([entry['source'],entry.get('fr',entry.get('en'))],ensure_ascii=False))[:20]


def status(entry):
    if entry.get('flagged'):
        return 'flagged' if entry['flagged'] == signature(entry) else 'corrected'
    if entry.get('retained'):
        text = MARKER.sub('',entry['en'])
        damage = re.fullmatch(r'd\d+(?:\+\d+)? (?:phy|mag|phy/mag)',text)
        if 'fr' in entry or (not damage and re.search('[a-zA-Z]',text.replace('d',''))):
            raise ValueError('Invalid retention '+entry['id'])
        return 'retained'
    if not entry.get('fr'):
        return 'missing'
    if entry.get('review') == signature(entry):
        return 'verified'
    if entry.get('review'):
        return 'corrected'
    return 'drafted'


def load(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def write(path,rows):
    data = ''.join(json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n' for row in rows)
    if path.exists() and path.read_text() == data:
        return
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(data)
    tmp.replace(path)


def reconcile(new,old):
    if old and old['source'] == new['source'] and old['section'] == new['section']:
        return {**old,**new}
    if old and (old.get('fr') or old.get('previous')):
        new['previous'] = old
    if not re.search('[a-zA-Z]', MARKER.sub('',new['en']).replace('d','')):
        new['retained'] = 'number, dice or symbol'
    return new


def export():
    groups = defaultdict(list)
    for name,row,_,_ in passages(read_english()):
        groups[name].append(row)
    for name,rows in groups.items():
        path = BASE/name
        existing = {r['id']:r for r in load(path)}
        merged = [reconcile(r,existing.pop(r['id'],None)) for r in rows]
        if existing:
            raise ValueError(f'{path}: source entries removed, reconcile before export: {list(existing)[:5]}')
        write(path,merged)
    return groups


def progress():
    stats = defaultdict(Counter)
    for path in sorted(BASE.glob('*/*.jsonl')):
        for row in load(path):
            stats[path.parent.name][status(row)] += 1
    for name,data in stats.items():
        print(name,dict(data))
    print('Total',dict(sum(stats.values(),Counter())))


if __name__ == '__main__':
    export()
    progress()
