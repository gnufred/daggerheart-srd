"""Import independent results for the exact text read. Keep editorial notes private."""
import argparse
import json
from collections import Counter
from pathlib import Path

from catalog import BASE, ROOT, VERSION, digest, load, signature, write

REPORT = BASE.parent/f'review-{VERSION}.json'
UI = BASE.parent/'interface.json'
DICTIONARY = ROOT/'DICTIONARY.md'


def ui_rows():
    return [dict(id=f'ui.{i}', source=en, fr=fr)
            for i,(en,fr) in enumerate(json.loads(UI.read_text()).items(),1)]


def validate_report():
    report = json.loads(REPORT.read_text())
    if report['dictionary_sha256'] != digest(DICTIONARY.read_text()):
        raise ValueError('Dictionary changed. Reopen affected entries for review.')
    if report['interface'] != {row['id']:signature(row) for row in ui_rows()}:
        raise ValueError('Interface translation requires review')
    return report


def import_review(directory, revision, full):
    results = {}
    counts = Counter()
    for path in sorted(directory.glob('*.json')):
        data = json.loads(path.read_text())
        if results.keys() & data.keys():
            raise ValueError(f'Overlapping reviews in {path}')
        results.update(data)
    if not results:
        raise ValueError('No review records')
    report = json.loads(REPORT.read_text()) if REPORT.exists() else dict(
        version=VERSION, passes=[], interface={})
    files = {path:load(path) for path in sorted(BASE.glob('*/*.jsonl'))}
    for rows in [ui_rows(), *files.values()]:
        for row in rows:
            key = row['id']
            if key not in results:
                if full:
                    raise ValueError('No review for '+key)
                continue
            stamp, findings = results.pop(key)
            if stamp != signature(row):
                raise ValueError('Outdated review for '+key)
            counts['passages'] += 1
            if findings:
                counts['flagged'] += 1
                for severity, reason, suggestion in findings:
                    if severity not in ('meaning','idiom','term','source') or not reason or not suggestion:
                        raise ValueError('Incomplete finding for '+key)
                    counts[severity] += 1
            if key.startswith('ui.'):
                report['interface'][key] = None if findings else stamp
            elif findings:
                row['flagged'] = stamp
            else:
                row.pop('flagged',None)
                row.pop('previous',None)
                row['review'] = stamp
    if results:
        raise ValueError('Unknown IDs '+str(list(results)[:5]))
    report['passes'].append(dict(revision=revision, **counts))
    report['dictionary_sha256'] = digest(DICTIONARY.read_text())
    for path,rows in files.items():
        write(path,rows)
    REPORT.write_text(json.dumps(report,indent=2)+'\n')
    print(counts)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('directory',type=Path)
    cli.add_argument('revision',help='Reviewed commit')
    cli.add_argument('--full',action='store_true',help='Require every ID including the interface')
    args = cli.parse_args()
    import_review(args.directory,args.revision,args.full)
