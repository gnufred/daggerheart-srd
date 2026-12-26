import unittest
from lxml import html

from catalog import BASE, load, passages, read_english, reconcile, signature, status


class CatalogTests(unittest.TestCase):
    def units(self, body):
        tree = html.document_fromstring('<article><h2 id="story" data-index-heading>Story</h2>'+body+'</article>')
        return [r for _,r,_,_ in passages(tree)]

    def test_insertion_and_changed_source(self):
        item = '<p data-source-refs="3.15">Test the door.</p>'
        original = dict(self.units(item)[0],fr='Vérifiez la porte.')
        original['review'] = signature(original)
        earlier = '<p data-source-refs="3.14">Look around.</p>'
        current = self.units(earlier + item)[-1]
        self.assertEqual(reconcile(current,original),original)
        changed = reconcile(self.units(item.replace('Test','Open'))[0],original)
        self.assertEqual(status(changed),'missing')
        self.assertEqual(changed['previous'],original)
        self.assertEqual(status(dict(original,fr='Autre texte')),'corrected')

    def test_snapshot(self):
        doc = read_english()
        ids = set()
        coverage = set()
        expected = {}
        for path,row,el,tags in passages(doc):
            self.assertNotIn(row['id'],ids)
            ids.add(row['id'])
            expected.setdefault(path,[]).append(row)
            coverage.update(row['refs'])
        for path,rows in expected.items():
            stored = load(BASE/path)
            self.assertEqual(len(rows),len(stored),path)
            for original,saved in zip(rows,stored):
                self.assertEqual(original,{k:saved[k] for k in original},path)
        self.assertEqual(set(expected),{str(p.relative_to(BASE)) for p in BASE.glob('*/*.jsonl')})
        uncovered = [e.get('data-source-unit') for e in doc.xpath('.//*[@data-source-unit]')
                     if e.get('data-source-pages')!='1' and e.text_content().strip()
                     and not set(e.get('data-source-refs').split()) <= coverage]
        self.assertEqual(uncovered,[])

    def test_flagged_stamp_blocks_verification(self):
        row = dict(id='test',source='abc',fr='Cible')
        row['review'] = row['flagged'] = signature(row)
        self.assertEqual(status(row),'flagged')
        self.assertEqual(status(dict(row,fr='Adversaire')),'corrected')

    def test_only_notation_can_be_retained(self):
        row = dict(id='test',source='abc',retained='damage notation',en='d8 phy')
        self.assertEqual(status(row),'retained')
        with self.assertRaises(ValueError):
            status(dict(row,en='Roll a die.'))


if __name__ == '__main__':
    unittest.main()
