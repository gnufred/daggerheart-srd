# Daggerheart SRD 2.0 HTML reader

Build a self-contained HTML reader using the supplied English Daggerheart SRD 2.0 PDF. Make the entire document comfortable to read and navigate while preserving its rules text, structure, colors, and emphasis. Open the finished file directly in a modern browser, including offline.

## In scope

- Use `../pdfs/srd-20.pdf` as the authoritative source. Include all 224 pages' substantive content, including the cover credits, license notice, rules, tables, stat blocks, examples, and appendices.
- Preserve the original wording, punctuation, heading hierarchy, lists, bold, italics, and meaningful colors. Reflow the content into a single reading column.
- Make tables readable at every supported window size and font size without horizontal scrolling. Preserve every column label, value, row relationship, and source row order.
- Provide a collapsible left-hand index with nested sections and direct navigation into one continuous, single-column document. Scroll naturally through adjacent sections.
- Provide light and dark reading modes, font size decrease and increase controls, and a fullscreen button.
- Deliver `daggerheart-srd-2.0.html` as one portable file containing all SRD content, CSS, JavaScript, and visual assets needed at runtime.
- Keep the entire project at `/home/fred/Documents/DH/srd`, initialize a Git repository there, and write an `AGENTS.md` explaining how to build, validate, and update the reader for future SRD releases.

## Initial findings

The source is a tagged PDF with real text, embedded font subsets, 74 nested bookmarks, and 51 tagged tables. It includes stat blocks and domain graphics. A structured conversion can preserve text and formatting, but we need to check the reading order, table cells, and incorrectly encoded characters against rendered source pages. Some stat blocks are tagged as figures and require geometry-aware extraction so that no profile text is lost.

The existing `../agent-srd` material comes from the same PDF and can help cross-check coverage. The PDF remains the source of truth because that material contains normalized and rearranged text.

## Reader design

- The reading pane contains the full SRD in source order. The index jumps to stable heading anchors and supports expansion and collapse of section groups. The sidebar can be hidden to give the reader the entire available width.
- A compact toolbar provides the light/dark toggle, font size controls, and a fullscreen toggle using the browser's fullscreen support.
- The light theme uses the source's original charcoal ink, white background, grays, and other meaningful accents. The dark theme adapts those colors for readable contrast. Preserve inline bold, italic, and bold-italic styling and the visual hierarchy throughout.
- Use a normal table grid where the labels and values fit comfortably. When they do not, change to stacked rows with the source column names attached to their corresponding values. The layout responds to the reader pane's width and font size, including when the sidebar is opened or closed. Text wraps within the available width.
- Build the HTML from reusable local conversion code and a versioned content model. Inline all runtime assets, styling, and behavior in the final reader file.

## Implementation and verification

1. Initialize Git in the requested folder. Record the source version and PDF checksum. Inspect the PDF's tags, font spans, colors, bookmarks, tables, links, and figures.
2. Implement a reproducible extraction workflow. Use PDF structure for headings, reading order, lists, and table relationships, with positioned spans for inline emphasis and stat blocks nested inside figures. Document verified corrections to text-encoding defects and layout artifacts. Check that the generated content covers every page and every source section.
3. Generate semantic HTML, including the original contents, tables, lists, stat blocks, illustrations, credits, and license notice. Use meaningful source text and stable anchors for navigation, and retain source page references in metadata for auditing. Use the available source fonts where practical and preserve the original font weights and emphasis across the document.
4. Implement the responsive reader shell and controls, then generate the self-contained HTML file. Check that it runs from a local file with embedded assets and scripts while offline.
5. Compare the output against the original PDF. Verify text completeness, sequence, all table cells and their labels, special glyphs, headings, links, and inline styling. Normalize layout line breaks and verified extraction artifacts while preserving source wording and punctuation.
6. Exercise index expansion and navigation, theme toggling, font size changes, fullscreen entry and exit, small and large browser widths, and responsive tables. Confirm there is no horizontal overflow and no hidden information at supported font settings.
7. Write `AGENTS.md` with the source-of-truth policy, content regeneration and auditing commands, file structure, and process for adding future SRD versions. Deliver the standalone HTML and keep the reusable implementation in the local repository.
