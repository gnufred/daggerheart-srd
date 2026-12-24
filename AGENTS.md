# Daggerheart SRD reader

This repository builds one portable, offline HTML reader per Daggerheart SRD version. The current reader is `daggerheart-srd-2.0.html`, generated from `../pdfs/srd-20.pdf`.

## Requirements for every version

- Treat the supplied, version-specific SRD PDF as the authoritative source. Keep every rule, example, heading, list item, profile, table value, credit, license statement, and meaningful illustration in source reading order.
- Preserve the original wording, punctuation, inline bold and italic emphasis, and light-theme color palette. Use corresponding readable colors for the dark theme. Preserve source-specific heading and callout styling and the printed table cell fills. The font stacks support the source typefaces when installed and use local sans and serif alternatives otherwise.
- Keep one continuous reading column. The nested left index must expand and collapse, and users must be able to hide the whole index, change the reading font size, change theme, and enter and exit fullscreen.
- Keep tables responsive at narrow and wide screen widths, including large font settings. When a table grid becomes too wide, show each row as an entry with its original column labels and associated values. Preserve merged-cell relationships. Avoid horizontal scrolling.
- Apply the original uniform row fill across every cell, including empty values that have no PDF text position to sample. Preserve any explicit individual cell fills and the original blank values.
- Keep the runtime deliverable as one `.html` file. Embed scripts, styles, and illustrations in the document. Use local browser font stacks and avoid network dependencies or a local server. Preserve source link targets.

## Project layout

| Path | Purpose |
| --- | --- |
| `scripts/pdf_source.py` | Reads the tagged PDF, maps marked content to original glyph runs, extracts styles and source links, and verifies coverage. |
| `scripts/build.py` | Reflows the source into semantic HTML, builds the index and responsive tables, and audits each rendered text unit. |
| `reader/template.html` | Reader shell and controls. |
| `reader/reader.css` | Source color palette, light and dark themes, typography, and responsive layout. |
| `reader/reader.js` | Index navigation, reader preferences, fullscreen, and responsive table behavior. |
| `daggerheart-srd-<version>.html` | Generated standalone reader. |
| `audit-<version>.json` | Source checksum, page and structure coverage, table and profile inventory, and verification results. |
| `scripts/verify_reader.cjs` | Real-browser checks for offline operation, contents, controls, and responsive layouts. |

## Build and validate

Use Python 3.10 or later with PyMuPDF and pikepdf. Install the build requirements in a Python environment if they are missing.

```bash
python -m pip install -r requirements.txt
python scripts/build.py
python scripts/build.py --check
```

The default command builds SRD 2.0 and its audit. The check regenerates both in memory and compares them with the saved files. The original build used the system PyMuPDF 2.3 binding (MuPDF 1.28.7) and pikepdf 10.18.4. Use the same toolchain for byte-for-byte regeneration when possible.

Run the browser checks with Node.js and an installed Chromium-compatible browser. Set `CHROME_BIN` to its actual executable. An optional final argument saves screenshots and layout results in a directory of your choice.

```bash
CHROME_BIN=/path/to/chromium node scripts/verify_reader.cjs daggerheart-srd-2.0.html
```

The verifier opens the file with browser network emulation offline, checks the inventory, exact light-theme source colors, complete linked words, empty table cell fills, interaction controls, and bullet alignment, and measures 56 combinations of viewport width, font size, and sidebar state. It uses Chromium's own sandbox by default.

## Add a future SRD version

1. Place the new PDF in the `../pdfs/` directory. Identify its actual SRD version and source checksum.
2. Generate a new versioned reader and audit. For example, if the next source is `srd-21.pdf` for version 2.1, run the following command.

   ```bash
   python scripts/build.py --pdf ../pdfs/srd-21.pdf --version 2.1
   python scripts/build.py --pdf ../pdfs/srd-21.pdf --version 2.1 --check
   CHROME_BIN=/path/to/chromium node scripts/verify_reader.cjs daggerheart-srd-2.1.html
   ```

3. Review any extractions that the new PDF's structure, figures, fonts, or glyph encodings require. The builder intentionally fails when structure references, unknown private glyphs, source characters, or generated links do not reconcile. Adapt the extractor to the new format and document verified corrections before regenerating.
4. Check the original PDF and generated HTML side by side for representative prose, lists, wide/merged tables, stat blocks, illustrations, and domain cards. Compare the audit counts with the new source, and rerun the browser checks at small and wide sizes and at large font settings.
5. Keep existing versioned HTML and audit files available for future changes. Update this document's current version and default source when a new release becomes the primary reader.

## Source fidelity and audit rules

The current PDF contains 224 pages, 18,940 marked references, 51 tagged tables, 311 stat block figures, and 10 domain illustrations. The extractor reads all marked content, including text inside figures, and compares the entire original glyph sequence with the marked copy. It retains each source reference in HTML metadata so a reader unit can be traced back to the original page and MCID.

Reflow normalizes layout whitespace, joins printed lines, translates the PDF's private-use oldstyle digits and arrow to readable Unicode, expands ligatures, and removes overlapping placeholder spaces inside ligatures. Normalize each physical glyph and its Unicode continuations together before matching source link rectangles, so a link covers the complete printed word. The repeated running footer and printed page numbers are represented by page anchors and source-page metadata. The contents display linked titles and use the printed numbers to resolve their destinations. The six trait groups in the Difficulty Benchmarks table become six captioned tables so every original value and label stays readable on narrow screens.

Render the source's 940 tagged list items and 56 additional printed bullets as semantic lists with a separate marker and text column. The additional bullets come from the Combat Wheelchair examples and environment stat blocks whose PDF tags describe ordinary paragraphs or figures. The reader keeps wrapped text aligned with the start of each bullet's body.

Render the Warlock sphere of influence examples in a single comma-separated paragraph. Each example keeps its original source reference, wording, and emphasis, with commas serving as reader presentation separators.

The source PDF may contain misspellings or inconsistent capitalization. Preserve the source wording. The audit checks non-whitespace characters and the exact bold/italic character sequences, requires every structure reference to be consumed once, and checks generated HTML text units and anchor targets. Resolve future extraction discrepancies against the source and record any verified glyph or layout correction.

For version 2.0, the existing reviewed `../agent-srd/Entries/` compendium provided an additional cross-check for all 311 profiles, 210 domain cards, 346 weapons, 76 armor pieces, 120 items, and 120 consumables. Keep the PDF as the source of truth when the compendium has normalized spelling or layout artifacts.
