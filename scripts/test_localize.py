import unittest
from lxml import html

from catalog import encode
from localize import french, numbers, render


class LocalizeTests(unittest.TestCase):
    def test_move_link(self):
        el = html.fromstring('<p>See <a href="#griffin"><strong>Griffin</strong></a>.</p>')
        _,tags = encode(el)
        render(el,tags,'{1}{2}Griffon{/2}{/1} : <suite>')
        self.assertEqual(el.find('a').get('href'),'#griffin')
        self.assertEqual(el.find('a/strong').text,'Griffon')
        self.assertIsNone(el.find('suite'))

    def test_broken_link(self):
        for invalid in ('Griffon','{1}Griffon','{1}{/1}Griffon','{1}A{/1}{1}B{/1}'):
            el = html.fromstring('<p>See <a href="#griffin">Griffin</a>.</p>')
            _,tags = encode(el)
            with self.assertRaises(ValueError):
                render(el,tags,invalid)

    def test_space_only_emphasis(self):
        for source,value in [(' ', ' '), ('word', ' '), (' ', '')]:
            el = html.fromstring(f'<p>A<strong>{source}</strong>B</p>')
            _,tags = encode(el)
            if value and source == ' ':
                render(el,tags,'A{1} {/1}B')
                self.assertEqual(el.text_content(),'A B')
            else:
                with self.assertRaisesRegex(ValueError,'empty marker'):
                    render(el,tags,'A{1}' + value + '{/1}B')

    def test_numbers(self):
        self.assertEqual(numbers('roll {1}2d6+3{/1}'), numbers('lancez 2d6+3'))
        self.assertNotEqual(numbers('2d6+3'),numbers('2d8+3'))
        self.assertNotEqual(numbers('−1'),numbers('+1'))

    def test_release_refuses_missing(self):
        from unittest.mock import patch
        import localize
        real_load = localize.load
        def incomplete(path):
            rows = real_load(path)
            rows[0].pop('fr',None)
            rows[0].pop('retained',None)
            return rows
        with patch.object(localize,'load',incomplete):
            with self.assertRaisesRegex(ValueError,'Incomplete release'):
                french(False)

    def test_hosted_links_and_translation(self):
        from localize import hosted
        document, report = french(True)
        self.assertEqual(report['numeric_warnings'],[])
        tree = html.document_fromstring(document)
        self.assertIn('en français',tree.find('.//h1').text_content())
        self.assertFalse(tree.xpath('//a[@download or @id="language-switch"]'))
        site = html.document_fromstring(hosted(document,'fr'))
        self.assertEqual(site.xpath('//a[@id="language-switch"]/@href'),['../en/'])
        self.assertEqual(site.xpath('//a/@download'),
                         ['daggerheart-srd-2.0.html','daggerheart-srd-2.0.fr.html'])


if __name__ == '__main__':
    unittest.main()
