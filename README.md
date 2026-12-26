# Online SRD 2.0 (Unofficial)

[Start reading](https://gnufred.dev/daggerheart-srd/) in English or reopen the language you last selected. The language link in the toolbar keeps your current section. A direct link always opens the requested language.

| Edition | Read online | Download a single HTML file |
| --- | --- | --- |
| English | [English reader](https://gnufred.dev/daggerheart-srd/en/) | [daggerheart-srd-2.0.html](https://gnufred.dev/daggerheart-srd/daggerheart-srd-2.0.html) |
| Français | [Lire en français](https://gnufred.dev/daggerheart-srd/fr/) | [daggerheart-srd-2.0.fr.html](https://gnufred.dev/daggerheart-srd/daggerheart-srd-2.0.fr.html) |

Pour lire hors ligne, utilisez le lien de téléchargement en haut du document en ligne. Chaque fichier contient le texte, les illustrations et les commandes de lecture dans une seule langue. La version française est une traduction indépendante du texte anglais.

## Rebuild and verify

The checked-in English reader and its audit are the source for localization. With Python 3.10+ and lxml installed, run the following from the repository root.

```bash
python -m unittest discover -s scripts
python scripts/localize.py
```

The build produces the root language redirect, both hosted readers and the two downloads in `.local/daggerheart-srd/`. It writes the French audit one directory above the website. GitHub Pages checks the saved downloads and French audit against this build before deploying. Only the five HTML files go to Pages.

See [the contributor guide](AGENTS.md) for PDF extraction, previews, independent review and browser tests. The [English–French dictionary](DICTIONARY.md) records the project's terminology.

## Attribution and license

This product includes materials from the [Daggerheart System Reference Document 2.0](https://www.daggerheart.com/srd/) © Critical Role, LLC. All rights reserved. Darrington Press created the source material, which is licensed under the [Darrington Press Community Gaming License 2.0 (DPCGL 2.0)](https://darringtonpress.com/wp-content/uploads/2026/08/DPCGL_2.0_AUG_26_2026.pdf).

Frédéric Potvin prepared this independent HTML adaptation under DPCGL 2.0. Changes include responsive layout, navigation and accessibility improvements, table and list reformatting, and minor editorial corrections. The adaptation was made directly from the official PDF. There are no known prior third-party modifications.
