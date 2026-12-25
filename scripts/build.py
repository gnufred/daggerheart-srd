#!/usr/bin/env python3
"""Generate and audit the portable, single-file SRD reader from a tagged PDF."""

from __future__ import annotations

import argparse
import base64
import difflib
import hashlib
import html
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from pathlib import Path

from pdf_source import Box, Link, Node, PdfSource, Ref, Rgb, Run, Style

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PDF = ROOT.parent / "pdfs" / "srd-20.pdf"
SPACE = re.compile(r"\s+")
LOOT_HEADERS = ["roll", "loot", "description"]
DOUBLE_PERIOD_FIXES: dict[Ref, str] = {
    (41, 5035): "spend a Hope instead..",
    (203, 15986): "you create on your own..",
    (214, 17579): "you gain a Hope..",
}
# The Everyday Hero armor table prints these labels in regular type. Match
# the bold italic treatment of the same armor features in the core equipment.
ARMOR_FEATURE_EMPHASIS: dict[Ref, str] = {
    (192, 14636): "Flexible:",
    (192, 14643): "Heavy:",
    (192, 14647): "Very Heavy:",
}


def escape(value: str) -> str:
    return html.escape(value, quote=True)


def normalize(text: str) -> str:
    return SPACE.sub(" ", text).strip()


def label_key(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).casefold().replace("&", " and ")
    return " ".join(re.findall(r"[a-z0-9]+", text))


def slug(text: str) -> str:
    return label_key(text).replace(" ", "-") or "section"


@dataclass(frozen=True)
class Piece:
    text: str
    style: Style
    link: Link | None = None


@dataclass
class RichText:
    pieces: list[Piece] = field(default_factory=list)

    @property
    def plain(self) -> str:
        return "".join(piece.text for piece in self.pieces)

    def styles(self) -> tuple[str, str]:
        """The actual non-whitespace characters rendered in bold and in italics."""
        return (
            "".join(re.sub(r"\s", "", piece.text) for piece in self.pieces if piece.style.bold),
            "".join(re.sub(r"\s", "", piece.text) for piece in self.pieces if piece.style.italic),
        )

    def without_links(self) -> RichText:
        return RichText([Piece(piece.text, piece.style) for piece in self.pieces])

    def slice(self, start: int, end: int) -> RichText:
        pieces = []
        offset = 0
        for piece in self.pieces:
            limit = offset + len(piece.text)
            if limit > start and offset < end:
                pieces.append(Piece(piece.text[max(0, start - offset):min(len(piece.text), end - offset)], piece.style, piece.link))
            offset = limit
        return RichText(pieces)

    def strip(self) -> RichText:
        text = self.plain
        return self.slice(len(text) - len(text.lstrip()), len(text.rstrip()))

    @property
    def empty(self) -> bool:
        return not self.plain.strip()


def compact(pieces: list[Piece]) -> RichText:
    result = []
    previous_space = True
    for piece in pieces:
        text = SPACE.sub(" ", piece.text)
        if previous_space:
            text = text.lstrip(" ")
        if not text:
            continue
        previous_space = text.endswith(" ")
        if result and (result[-1].style, result[-1].link) == (piece.style, piece.link):
            result[-1] = Piece(result[-1].text + text, piece.style, piece.link)
        else:
            result.append(Piece(text, piece.style, piece.link))
    if result:
        last = result[-1]
        if last.text.rstrip(" "):
            result[-1] = Piece(last.text.rstrip(" "), last.style, last.link)
        else:
            result.pop()
    return RichText(result)


def reflow(runs: list[Run]) -> RichText:
    """Join printed lines, keeping real spaces, punctuation, and inline styles."""
    pieces = []
    previous = None
    for run in runs:
        if previous is not None and pieces:
            new_line = previous.ref[0] != run.ref[0] or (
                not run.rotated and not previous.rotated and abs(run.baseline - previous.baseline) > 1.4
            )
            last_text = pieces[-1].text
            hyphenated = new_line and last_text.rstrip().endswith("-") and run.text.lstrip()[:1].isalpha()
            if hyphenated:
                piece = pieces[-1]
                pieces[-1] = Piece(piece.text.rstrip(), piece.style, piece.link)
                text = run.text.lstrip()
            else:
                text = run.text
                # The source provides spaces in most spans. A gap between
                # consecutive spans on the same baseline can also define one.
                gap = run.x_start - previous.x_end if not previous.rotated and not run.rotated else 0
                has_separator = not last_text or last_text[-1].isspace() or not text or text[0].isspace()
                if not has_separator and (new_line or gap > max(1.0, run.style.size * 0.19)):
                    pieces.append(Piece(" ", previous.style, previous.link if previous.link == run.link else None))
            pieces.append(Piece(text, run.style, run.link))
        else:
            pieces.append(Piece(run.text, run.style, run.link))
        previous = run
    return compact(pieces)


@dataclass
class Line:
    runs: list[Run]

    @property
    def text(self) -> RichText:
        return reflow(self.runs)

    @property
    def left(self) -> float:
        return min(run.x_start for run in self.runs if run.text.strip())

    @property
    def baseline(self) -> float:
        return self.runs[0].baseline

    @property
    def size(self) -> float:
        return max(run.style.size for run in self.runs)


def lines_for(runs: list[Run]) -> list[Line]:
    lines = []
    for run in runs:
        if not lines or run.ref[0] != lines[-1].runs[0].ref[0] or abs(run.baseline - lines[-1].baseline) > 1.4:
            lines.append(Line([run]))
        else:
            lines[-1].runs.append(run)
    return [line for line in lines if not line.text.empty]


def combine_text(parts: list[RichText]) -> RichText:
    pieces = []
    for part in parts:
        if part.empty:
            continue
        if pieces:
            pieces.append(Piece(" ", pieces[-1].style))
        pieces.extend(part.pieces)
    return compact(pieces)


def split_bullet(text: RichText) -> tuple[RichText, RichText] | None:
    """Keep the source bullet and the body as separate, styled text runs."""
    match = re.match(r"^([•◦])\s*(?=\S)", text.plain)
    if match is None:
        return None
    return text.slice(0, 1), text.slice(match.end(), len(text.plain))


@dataclass
class Heading:
    title: str
    level: int
    id: str
    page: int
    box: Box
    children: list[Heading] = field(default_factory=list)


@dataclass
class Block:
    node: Node
    text: RichText
    box: Box
    heading: Heading | None = None
    icon: Node | None = None

    @property
    def page(self) -> int:
        return self.node.first_page

    @property
    def tag(self) -> str:
        return self.node.tag


def extract_blocks(source: PdfSource) -> list[Block]:
    """Flatten article and story containers, keeping semantic blocks intact."""
    containers = {"Root", "Document", "Article", "Story"}
    blocks = []

    def add(node: Node) -> None:
        if node.refs:
            blocks.append(Block(node, reflow(source.runs_for(node.refs)), source.bounds(node)))

    def visit(node: Node) -> None:
        if node.tag in containers:
            for child in node.nodes:
                visit(child)
        elif node.tag in {"Table", "L", "TOC", "Figure"}:
            add(node)
        elif any(child.tag == "Table" for child in node.nodes):
            inline = []
            for child in node.children:
                if isinstance(child, Node) and child.tag == "Table":
                    if inline:
                        add(Node(node.tag, inline, node.page))
                        inline = []
                    visit(child)
                else:
                    inline.append(child)
            if inline:
                add(Node(node.tag, inline, node.page))
        else:
            add(node)

    visit(source.tree)
    by_page = defaultdict(list)
    for block in blocks:
        by_page[block.page].append(block)

    result = []
    for page, page_blocks in sorted(by_page.items()):
        icons = [b for b in page_blocks if b.tag == "Figure" and b.text.empty]
        figures = [b for b in page_blocks if b.tag == "Figure" and not b.text.empty]
        prose = [b for b in page_blocks if b.tag != "Figure"]
        for icon in icons:
            x, y = icon.box[:2]
            candidates = [b for b in prose if b.tag.startswith("H") and b.box[0] < x and abs(b.box[1] - y) < 22 and abs(b.box[2] - x) < 75]
            if not candidates:
                raise ValueError(f"Page {page}: unplaced domain illustration {icon.node.refs}")
            match = min(candidates, key=lambda b: abs(b.box[1] - y) + 0.5 * abs(b.box[2] - x))
            if match.icon is not None:
                raise ValueError(f"Page {page}: two illustrations matched {match.text.plain}")
            match.icon = icon.node

        # The tagged stories provide the prose's logical reading order. Figure
        # objects appear in a different paint order, so sort the complete cards
        # by printed column and vertical position. A heading in the right column
        # can begin the next tier after the left column's final card.
        midpoint = source.widths[page] / 2
        figures.sort(key=lambda b: (b.box[0] >= midpoint, b.box[1]))
        if not figures:
            result.extend(prose)
        elif not prose:
            result.extend(figures)
        elif not prose[0].text.empty and all(b.box[3] <= prose[0].box[1] for b in figures):
            result.extend(figures + prose)
        elif len(prose) == 1:
            result.extend(sorted(figures + prose, key=lambda b: (b.box[0] >= midpoint, b.box[1])))
        elif all(b.box[1] >= max(p.box[3] for p in prose) for b in figures):
            result.extend(prose + figures)
        else:
            raise ValueError(f"Page {page}: mixed figure and prose ordering needs review")
    # In the source appendix, a wrapped card title can have its continuation
    # incorrectly tagged as ordinary body text. The following Level line and
    # matching bold heading typography establish which words form the title.
    merged = []
    index = 0
    while index < len(result):
        block = result[index]
        if index + 2 < len(result) and block.tag.startswith("H4."):
            continuation, level = result[index + 1:index + 3]
            if (level.tag == "Body.Domain.Level" and continuation.tag in {"Body", "Span_body", "NormalParagraphStyle", "_No_paragraph_style_"}
                    and block.page == continuation.page == level.page and continuation.text.plain.isupper()
                    and all(piece.style.bold for piece in continuation.text.pieces if piece.text.strip())
                    and abs(continuation.box[0] - block.box[0]) < 3 and abs(continuation.box[1] - block.box[1]) < 19):
                node = Node(block.tag, block.node.children + continuation.node.children, block.page)
                block = Block(node, reflow(source.runs_for(node.refs)), source.bounds(node), icon=block.icon)
                index += 1
        merged.append(block)
        index += 1
    return merged


def figure_title(source: PdfSource, block: Block) -> RichText:
    lines = lines_for(source.runs_for(block.node.refs))
    title_lines = [lines[0]]
    for line in lines[1:]:
        if all(run.style.font.startswith("Eveleth") for run in line.runs if run.text.strip()):
            title_lines.append(line)
        else:
            break
    return reflow([run for line in title_lines for run in line.runs])


def assign_headings(source: PdfSource, blocks: list[Block]) -> list[Heading]:
    headings = []
    hierarchy = []
    section = ""
    in_class = False
    in_subclass = False
    table_group = False
    table_tier = False
    used = set()

    def add(block: Block, title: str, level: int) -> None:
        nonlocal hierarchy
        while hierarchy and hierarchy[-1].level >= level:
            hierarchy.pop()
        base = "-".join([hierarchy[-1].id, slug(title)]) if hierarchy else slug(title)
        # Avoid absurdly long links and distinguish repeated source headings.
        if len(base) > 132:
            base = f"{hierarchy[-1].id[:70]}-{slug(title)}"
        candidate = base
        suffix = 2
        while candidate in used:
            candidate = f"{base}-{suffix}"
            suffix += 1
        used.add(candidate)
        heading = Heading(title, level, candidate, block.page, block.box)
        block.heading = heading
        if hierarchy:
            hierarchy[-1].children.append(heading)
        else:
            headings.append(heading)
        hierarchy.append(heading)

    for block in blocks:
        tag = block.tag
        title = block.text.plain
        if not title:
            continue
        if tag == "Figure":
            add(block, figure_title(source, block).plain, 4)
        elif block.page == 1 and title.upper() == "DAGGERHEART":
            add(block, title, 1)
        elif block.page == 2 and title.upper() == "CONTENTS":
            add(block, title, 1)
        elif tag == "H1":
            section = ""
            in_class = in_subclass = False
            table_group = table_tier = False
            add(block, title, 1)
        elif tag == "H2":
            section = label_key(title)
            in_class = in_subclass = False
            table_group = table_tier = False
            add(block, title, 2)
        elif tag == "H3_Shaded_Black" and section == "classes":
            in_class = True
            in_subclass = False
            add(block, title, 3)
        elif tag == "H3" and in_class and title.upper().endswith(" SUBCLASSES"):
            in_subclass = True
            add(block, title, 4)
        elif tag == "H3_Shaded_Grey" and in_class and in_subclass:
            add(block, title, 5)
        elif tag == "Callout_1_header" and in_class:
            in_subclass = False
            add(block, title, 4)
        elif tag in {"H4.5", "H5.indent"}:
            # Class fact lines and feature paragraphs contain prose as well as a
            # label. Preserve their formatting without making the whole line an
            # index heading.
            continue
        elif tag == "H3" and section in {"weapons", "armor"}:
            table_group = title.upper().endswith(" TABLES")
            table_tier = False
            add(block, title, 3)
        elif tag == "H3.5" and table_group and title.upper().startswith("TIER "):
            table_tier = True
            add(block, title, 4)
        elif tag == "H4.5_Black" and table_tier:
            add(block, title, 5)
        elif tag.startswith("H") and len(tag) > 1 and tag[1].isdigit():
            level = int(tag[1])
            if in_class and level >= 4 and in_subclass:
                level = min(level + 2, 6)
            elif in_class and level == 3:
                level = 4
            add(block, title, level)
        elif tag == "Callout_1_header":
            add(block, title, 4)
    return headings


class LinkResolver:
    def __init__(self, source: PdfSource, headings: list[Heading]):
        self.source = source
        self.headings = list(self.walk(headings))
        self.labels = defaultdict(list)
        for heading in self.headings:
            self.labels[label_key(heading.title)].append(heading)
        self.source_labels = defaultdict(list)
        for runs in source.runs.values():
            for run in runs:
                if run.link is not None:
                    self.source_labels[run.link].append(run.text)
        self.resolved: dict[Link, str] = {}
        self.fallbacks = []

    @staticmethod
    def walk(headings):
        for heading in headings:
            yield heading
            yield from LinkResolver.walk(heading.children)

    def find_heading(self, label: str, page: int | None) -> Heading | None:
        # Table-of-contents leaders and environment type annotations are
        # presentational text, absent from the source target headings.
        label = re.sub(r"\.{2,}\s*\d+\s*$", "", label)
        keys = [label_key(label), label_key(re.sub(r"\s*\([^()]*\)\s*$", "", label))]
        for key in keys:
            if key in self.labels:
                return min(self.labels[key], key=lambda heading: abs(heading.page - (page or heading.page)))
        candidates = [heading for heading in self.headings if heading.page == page]
        if not candidates:
            return None
        key = keys[0]
        match = max(candidates, key=lambda heading: difflib.SequenceMatcher(None, key, label_key(heading.title)).ratio())
        if difflib.SequenceMatcher(None, key, label_key(match.title)).ratio() >= 0.72:
            return match
        return None

    def resolve(self, link: Link) -> str:
        if link in self.resolved:
            return self.resolved[link]
        if link.uri:
            href = link.uri
        else:
            label = "".join(self.source_labels[link]).strip()
            heading = self.find_heading(label, link.destination)
            if heading is not None:
                href = f"#{heading.id}"
            else:
                href = f"#page-{link.destination}"
                self.fallbacks.append({"source_page": link.page, "label": label, "destination": link.destination})
        self.resolved[link] = href
        return href


def style_classes(style: Style) -> str:
    classes = []
    if style.font.startswith("Eveleth"):
        classes.append("display-thin" if "Thin" in style.font else "display-heavy")
    elif "Slab" in style.font:
        classes.append("slab")
    elif "Medium" in style.font:
        classes.append("medium")
    if style.color != (35, 31, 32):
        classes.append("c-" + "".join(f"{component:02x}" for component in style.color))
    return " ".join(classes)


def inline(text: RichText, resolver: LinkResolver, enable_links: bool = True) -> str:
    result = []
    for piece in text.pieces:
        rendered = escape(piece.text)
        if piece.style.bold:
            rendered = f"<strong>{rendered}</strong>"
        if piece.style.italic:
            rendered = f"<em>{rendered}</em>"
        classes = style_classes(piece.style)
        if classes:
            rendered = f'<span class="{classes}">{rendered}</span>'
        if enable_links and piece.link is not None:
            href = resolver.resolve(piece.link)
            extra = ' target="_blank" rel="noopener noreferrer"' if piece.link.uri else ""
            rendered = f'<a href="{escape(href)}"{extra}>{rendered}</a>'
        result.append(rendered)
    return "".join(result)


@dataclass
class Unit:
    refs: tuple[Ref, ...]
    text: str
    bold: str
    italic: str


class ContentAudit:
    """Record every rendered source unit and verify the assembled HTML."""

    def __init__(self, source: PdfSource):
        self.source = source
        self.consumed = Counter()
        self.units: dict[str, Unit] = {}
        self.editorial_corrections: list[dict[str, str]] = []
        self.figures: set[Ref] = set()
        self.table_count = 0
        self.rendered_tables = 0
        self.table_cells = 0
        self.rendered_cells = 0
        self.rendered_empty_cells = 0
        self.rendered_empty_cells_with_fill = 0
        self.empty_separator_cells = 0
        self.repeated_loot_header_cells = 0
        self.profiles = 0
        self.list_items = 0
        self.additional_bullet_items = 0
        self.table_fill_colors: set[Rgb] = set()

    def unit(self, refs: tuple[Ref, ...], content: RichText) -> str:
        self.consumed.update(refs)
        unit_id = f"s{len(self.units) + 1}"
        bold, italic = content.styles()
        self.units[unit_id] = Unit(refs, normalize(content.plain), bold, italic)
        page_refs = ",".join(str(page) for page in sorted({page for page, _ in refs}))
        refs_text = " ".join(f"{page}.{mcid}" for page, mcid in refs)
        return f' data-source-unit="{unit_id}" data-source-pages="{page_refs}" data-source-refs="{refs_text}"'

    def figure(self, node: Node) -> str:
        self.consumed.update(node.refs)
        self.figures.update(node.refs)
        return " ".join(f"{page}.{mcid}" for page, mcid in node.refs)

    def verify(self, document: str) -> None:
        expected = Counter(self.source.tree.refs)
        if self.consumed != expected:
            missing = list((expected - self.consumed).items())[:12]
            duplicate = list((self.consumed - expected).items())[:12]
            raise ValueError(f"Source coverage is incomplete. Missing {missing}; duplicated {duplicate}")
        parser = HtmlAuditParser()
        parser.feed(document)
        if set(parser.units) != set(self.units):
            raise ValueError("Rendered HTML source unit inventory differs from the extraction")
        for unit_id, unit in self.units.items():
            actual = parser.units[unit_id]
            if normalize(actual[0]) != unit.text or re.sub(r"\s", "", actual[1]) != unit.bold or re.sub(r"\s", "", actual[2]) != unit.italic:
                raise ValueError(f"Text or emphasis mismatch in {unit_id} ({unit.refs[:3]}): expected {unit.text[:160]!r}; got {normalize(actual[0])[:160]!r}")
        if parser.duplicate_ids:
            raise ValueError(f"Duplicate IDs: {parser.duplicate_ids[:10]}")
        broken = sorted(parser.internal_links - parser.ids)
        if broken:
            raise ValueError(f"Unresolved in-document links: {broken[:12]}")

    def report(self, resolver: LinkResolver, headings: list[Heading]) -> dict:
        source_tables = sum(node.tag == "Table" for node in self.source.walk(self.source.tree))
        if self.table_count != source_tables:
            raise ValueError(f"Only {self.table_count} of {source_tables} source tables were rendered")
        if self.table_cells != self.rendered_cells + self.empty_separator_cells + self.repeated_loot_header_cells:
            raise ValueError("Table cell accounting differs from the original table structure")
        source_lists = sum(node.tag == "LI" for node in self.source.walk(self.source.tree))
        if self.list_items != source_lists:
            raise ValueError("List item accounting differs from the original structure")
        source_figures = sum(node.tag == "Figure" for node in self.source.walk(self.source.tree))
        if self.profiles + len(self.figures) != source_figures:
            raise ValueError("Figure and stat block accounting differs from the original structure")
        source_links = sum(map(len, self.source.links.values()))
        if len(resolver.resolved) != source_links:
            raise ValueError(f"Only {len(resolver.resolved)} of {source_links} source links were rendered")
        return {
            "source": self.source.path.name,
            "sha256": self.source.sha256,
            "source_pages": len(self.source.pdf),
            "source_glyphs": sum(self.source.page_glyphs.values()),
            "source_structure_references": len(self.source.tree.refs),
            "rendered_structure_references": sum(self.consumed.values()),
            "text_bearing_references": len(self.source.runs),
            "text_units_verified": len(self.units),
            "source_tables": source_tables,
            "responsive_tables": self.rendered_tables,
            "source_table_cells": self.table_cells,
            "rendered_table_cells": self.rendered_cells,
            "rendered_empty_cells": self.rendered_empty_cells,
            "rendered_empty_cells_with_fill": self.rendered_empty_cells_with_fill,
            "empty_layout_cells": self.empty_separator_cells,
            "repeated_loot_header_cells": self.repeated_loot_header_cells,
            "stat_blocks": self.profiles,
            "source_illustrations": len(self.figures),
            "list_items": self.list_items,
            "additional_bullet_items": self.additional_bullet_items,
            "rendered_list_items": self.list_items + self.additional_bullet_items,
            "index_headings": len(list(LinkResolver.walk(headings))),
            "source_links": source_links,
            "source_links_rendered": len(resolver.resolved),
            "links_with_page_fallback": resolver.fallbacks,
            "source_table_fill_colors": ["#" + "".join(f"{channel:02x}" for channel in color) for color in sorted(self.table_fill_colors)],
            "glyph_normalizations": dict(self.source.corrections),
            "editorial_corrections": self.editorial_corrections,
            "running_footer_pages": len(self.source.artifacts),
            "page_glyphs": dict(sorted(self.source.page_glyphs.items())),
            "verified": ["original and MCID-marked glyph sequences identical", "each PDF structure reference accounted for once", "rendered HTML text and bold/italic characters match source units after recorded editorial corrections", "internal anchors resolve"],
        }


class HtmlAuditParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.units = {}
        self.unit_stack = []
        self.depth = 0
        self.tags = []
        self.ids = set()
        self.duplicate_ids = []
        self.internal_links = set()
        self.bold_depth = 0
        self.italic_depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            if attrs["id"] in self.ids:
                self.duplicate_ids.append(attrs["id"])
            self.ids.add(attrs["id"])
        if tag == "a" and attrs.get("href", "").startswith("#"):
            self.internal_links.add(attrs["href"][1:])
        if tag in {"meta", "link", "img", "br", "hr", "input", "area", "col", "source", "wbr"}:
            return
        self.tags.append(tag)
        self.depth += 1
        if tag == "strong":
            self.bold_depth += 1
        if tag == "em":
            self.italic_depth += 1
        if "data-source-unit" in attrs:
            unit = attrs["data-source-unit"]
            if unit in self.units:
                raise ValueError(f"Duplicate HTML source unit {unit}")
            self.units[unit] = ["", "", ""]
            self.unit_stack.append((self.depth, unit))

    def handle_endtag(self, tag):
        if self.unit_stack and self.unit_stack[-1][0] == self.depth:
            self.unit_stack.pop()
        if tag == "strong":
            self.bold_depth -= 1
        if tag == "em":
            self.italic_depth -= 1
        if self.tags:
            self.tags.pop()
            self.depth -= 1

    def handle_data(self, data):
        for _, name in self.unit_stack:
            unit = self.units[name]
            unit[0] += data
            if self.bold_depth:
                unit[1] += data
            if self.italic_depth:
                unit[2] += data


@dataclass
class TableCell:
    node: Node
    text: RichText
    fill: Rgb | None = None

    @property
    def header(self) -> bool:
        return self.node.tag == "TH" or (not self.text.empty and all(
            piece.style.bold or piece.style.font.startswith("Eveleth")
            for piece in self.text.pieces if piece.text.strip()
        ))


def table_widths(headers: list[str], columns: int) -> list[int] | None:
    keys = [label_key(header) for header in headers]
    if keys == ["name", "trait", "range", "damage", "burden", "feature"]:
        return [15, 11, 12, 14, 14, 34]
    if keys == ["name", "tier", "trait", "range", "damage", "burden", "feature"]:
        return [14, 7, 10, 10, 12, 12, 35]
    if keys == LOOT_HEADERS:
        return [9, 24, 67]
    if keys == ["name", "base thresholds", "base score", "feature"]:
        return [23, 16, 13, 48]
    if columns == 2:
        return [33, 67] if headers else [72, 28]
    if keys and keys[0] == "roll":
        if columns == 3:
            return [15, 30, 55]
        if columns == 4:
            return [12, 29, 29, 30]
    return None


def table_min_em(columns: int) -> float:
    return {2: 20, 3: 27, 4: 37, 5: 43, 6: 48, 7: 55}.get(columns, max(58, columns * 5.2))


def grouped_lines(lines: list[Line], starts_new) -> list[RichText]:
    groups = []
    current = []
    previous = None
    for line in lines:
        if current and starts_new(line, previous):
            groups.append(reflow(current))
            current = []
        current.extend(line.runs)
        previous = line
    if current:
        groups.append(reflow(current))
    return groups


class Renderer:
    def __init__(self, source: PdfSource, blocks: list[Block], headings: list[Heading]):
        self.source = source
        self.blocks = blocks
        self.headings = headings
        self.links = LinkResolver(source, headings)
        self.audit = ContentAudit(source)
        self.page_anchors = set()
        self.table_serial = 0

    def text_for(self, node: Node) -> RichText:
        return reflow(self.source.runs_for(node.refs))

    def anchors(self, refs: tuple[Ref, ...]) -> str:
        result = []
        for page in sorted({page for page, _ in refs}):
            if page not in self.page_anchors:
                self.page_anchors.add(page)
                result.append(f'<span id="page-{page}" class="page-anchor" aria-hidden="true"></span>')
        return "".join(result)

    def annotate(self, node: Node, text: RichText, reordered: bool = False,
                 displayed: RichText | None = None) -> tuple[str, str]:
        # The reflow operation may normalize whitespace. Every other character
        # and its emphasis must still be accounted for from the original spans.
        original = self.source.runs_for(node.refs)
        original_text = re.sub(r"\s", "", "".join(run.text for run in original))
        actual_text = re.sub(r"\s", "", text.plain)
        source_styles = (
            re.sub(r"\s", "", "".join(run.text for run in original if run.style.bold)),
            re.sub(r"\s", "", "".join(run.text for run in original if run.style.italic)),
        )
        actual_styles = text.styles()
        compare = Counter if reordered else lambda value: value
        if compare(original_text) != compare(actual_text) or any(compare(expected) != compare(actual) for expected, actual in zip(source_styles, actual_styles)):
            raise ValueError(f"Reflow changed source characters or emphasis on page {node.first_page}: {original_text[:120]!r} vs {actual_text[:120]!r}")
        return self.audit.unit(node.refs, text if displayed is None else displayed), self.anchors(node.refs)

    def correct_double_period(self, node: Node, text: RichText) -> RichText:
        # Match both the PDF reference and the original wording so these
        # reviewed punctuation edits stay local to the intended passages.
        phrase = DOUBLE_PERIOD_FIXES.get(node.refs[0]) if node.refs else None
        if phrase is None:
            return text
        plain = text.plain
        start = plain.find(phrase)
        if start == -1:
            return text
        extra_period = start + len(phrase) - 1
        page, mcid = node.refs[0]
        self.audit.editorial_corrections.append({
            "source_ref": f"{page}.{mcid}",
            "before": phrase,
            "after": phrase[:-1],
        })
        return compact(text.slice(0, extra_period).pieces + text.slice(extra_period + 1, len(plain)).pieces)

    def text_block(self, block: Block) -> str:
        node, text, tag = block.node, block.text, block.tag
        displayed = self.correct_double_period(node, text)
        attrs, anchors = self.annotate(node, text, displayed=displayed)
        if text.empty:
            return f'{anchors}<span hidden{attrs}></span>'
        content = inline(displayed, self.links)
        if block.icon is not None:
            image = base64.b64encode(self.source.figure_png(block.icon)).decode("ascii")
            reference = self.audit.figure(block.icon)
            content += f'<img class="domain-icon" alt="" data-figure-ref="{reference}" src="data:image/png;base64,{image}">'
        if block.page == 1:
            return f'<p{attrs}>{anchors}{content}</p>'
        classes = []
        element = "p"
        heading_attr = ""
        if block.heading:
            heading = block.heading
            element = f"h{min(heading.level, 6)}"
            heading_attr = f' id="{heading.id}" data-index-heading'
            if node.first_page == 2:
                classes.append("contents-title")
            elif tag == "H1":
                classes.append("chapter-heading")
            elif tag == "H2":
                classes.append("section-heading")
            elif tag in {"H3_Shaded_Black", "H3_Shaded_Background_on_Dark_", "H3_Arcana_Header"}:
                classes.append("band-dark")
            elif tag == "H3_Shaded_Grey":
                classes.append("band-gray")
            elif tag.startswith("H4.") and tag not in {"H4.Two-Line", "H4.5_Black"}:
                classes.append("card-heading")
            elif tag in {"H4", "H4.Two-Line"}:
                classes.append("square-heading")
            elif tag == "H4_underline":
                classes.append("underlined-heading")
            elif tag == "Callout_1_header":
                classes.append("callout-heading")
            else:
                classes.append("minor-heading")
        elif tag == "Body_Lead_paragraph":
            classes.append("lead")
        elif tag.startswith("Callout_2") or tag.startswith("Callout_3") or tag == "Paragraph_Style_1":
            classes.append("tip")
        elif tag.startswith("Callout_1"):
            classes.append("callout-text")
        elif tag == "H4.5":
            classes.append("fact-line")
        elif tag in {"H5.indent", "Body_Indent_4mm"}:
            classes.append("indented")
        elif tag.startswith("Body.Domain."):
            classes.append("card-body" if tag.endswith("Ability") else "card-meta")
        elif tag == "Body_Foundation":
            classes.append("indented")
        if classes:
            class_attr = f' class="{" ".join(classes)}"'
        else:
            class_attr = ""
        return f'<{element}{class_attr}{heading_attr}{attrs}>{anchors}{content}</{element}>'

    def toc(self, block: Block) -> str:
        entries = []
        for item in block.node.nodes:
            runs = sorted(self.source.runs_for(item.refs), key=lambda run: run.x_start)
            text = reflow(runs)
            match = re.match(r"^(.*?)(\s*\.{2,}\s*)(\d+)\s*$", text.plain)
            if match is None:
                raise ValueError(f"Could not parse contents entry: {text.plain!r}")
            label = text.slice(0, match.end(1))
            attrs, anchors = self.annotate(item, text, reordered=True, displayed=label)
            number = match[3]
            row_links = list(dict.fromkeys(run.link for run in runs if run.link is not None))
            heading = self.links.find_heading(label.plain, int(number))
            href = f"#{heading.id}" if heading else f"#page-{number}"
            for link in row_links:
                self.links.resolved[link] = href
            entry_class = "toc-entry toc-major" if any(piece.style.bold for piece in label.pieces) else "toc-entry"
            entries.append(
                f'<li class="{entry_class}"{attrs}>{anchors}<a class="toc-label" href="{href}">'
                f'{inline(label.without_links(), self.links)}</a></li>'
            )
        return '<ol class="source-toc">\n' + "\n".join(entries) + "\n</ol>"

    def list_block(self, block: Block) -> str:
        return self.render_list(block.node)

    def list_item(self, marker: RichText, body: RichText, attrs: str = "", anchors: str = "", children: str = "") -> str:
        marker_html = inline(marker, self.links, enable_links=False)
        return (
            f'<li><div class="list-row"{attrs}><span class="list-marker" aria-hidden="true">{marker_html}</span> '
            f'<div class="list-content">{anchors}{inline(body, self.links)}</div></div>{children}</li>'
        )

    @staticmethod
    def list_container(rows: list[str], markers: list[str], extra_class: str = "") -> str:
        ordered = bool(markers) and all(re.fullmatch(r"\d+\.", marker) for marker in markers)
        nested = bool(markers) and all(marker == "◦" for marker in markers)
        tag = "ol" if ordered else "ul"
        classes = ["srd-list"]
        if nested:
            classes.append("nested-list")
        if extra_class:
            classes.append(extra_class)
        return f'<{tag} class="{" ".join(classes)}" role="list">\n' + "\n".join(rows) + f"\n</{tag}>"

    def render_list(self, node: Node) -> str:
        rows = []
        markers = []
        for item in node.nodes:
            marker_node = next(node for node in item.nodes if node.tag == "Lbl")
            body_node = next(node for node in item.nodes if node.tag == "LBody")
            marker = self.text_for(marker_node)
            body = self.text_for(body_node)
            markers.append(marker.plain)
            content = combine_text([marker, body])
            displayed_body = self.correct_double_period(body_node, body)
            displayed = combine_text([marker, displayed_body]) if displayed_body is not body else None
            item_text = Node("LI", [marker_node, body_node], item.page)
            attrs, anchors = self.annotate(item_text, content, displayed=displayed)
            self.audit.list_items += 1
            child_lists = "".join(self.render_list(child) for child in item.nodes if child.tag == "L")
            rows.append(self.list_item(marker, displayed_body, attrs, anchors, child_lists))
        return self.list_container(rows, markers)

    @staticmethod
    def is_bullet_paragraph(block: Block) -> bool:
        # Some printed bullets are tagged as ordinary PDF paragraphs. Preserve
        # them as list items while leaving heading symbols and prose intact.
        return block.heading is None and block.tag not in {"L", "Table", "TOC", "Figure"} and split_bullet(block.text) is not None

    def bullet_paragraphs(self, blocks: list[Block]) -> str:
        rows = []
        markers = []
        for block in blocks:
            marker, body = split_bullet(block.text)
            attrs, anchors = self.annotate(block.node, block.text)
            rows.append(self.list_item(marker, body, attrs, anchors))
            markers.append(marker.plain)
            self.audit.additional_bullet_items += 1
        return self.list_container(rows, markers)

    def sphere_examples(self, blocks: list[Block]) -> str:
        entries = []
        for block in blocks:
            attrs, anchors = self.annotate(block.node, block.text)
            entries.append(f'<span{attrs}>{anchors}{inline(block.text, self.links)}</span>')
        # Commas are reader presentation separators. Each original example
        # remains independently audited, including its italic emphasis.
        return '<p class="sphere-examples">' + ", ".join(entries) + "</p>"

    def loot_table_continues(self, previous: Block, following: Block) -> bool:
        if following.tag != "Table":
            return False
        for block in (previous, following):
            rows = block.node.nodes
            if len(rows) < 2 or [label_key(self.text_for(cell).plain) for cell in rows[0].nodes] != LOOT_HEADERS:
                return False
        last_roll = self.text_for(previous.node.nodes[-1].nodes[0]).plain
        first_roll = self.text_for(following.node.nodes[1].nodes[0]).plain
        return last_roll.isdecimal() and first_roll.isdecimal() and int(first_roll) == int(last_roll) + 1

    def table(self, block: Block, continuations: list[Block] | None = None) -> str:
        blocks = [block, *(continuations or [])]
        self.audit.table_count += len(blocks)
        rows = [
            [TableCell(cell, self.text_for(cell), self.source.cell_fill(cell)) for cell in row.nodes]
            for part in blocks for row in part.node.nodes
        ]
        self.audit.table_cells += sum(len(row) for row in rows)
        if not any(cell.node.rowspan > 1 for row in rows for cell in row):
            grid = self.table_grid(rows)
            # Keep column IDs stable for tables after any joined continuations.
            self.table_serial += len(blocks) - 1
            return grid
        # The difficulty benchmark table groups each trait under a rotated,
        # seven-row label. A caption and its own four-column table preserve that
        # relationship on narrow screens without duplicating any source data.
        groups = []
        index = 0
        while index < len(rows):
            row = rows[index]
            if all(cell.text.empty for cell in row):
                for cell in row:
                    if cell.node.refs:
                        raise ValueError("An empty separator table cell unexpectedly contains text references")
                self.audit.empty_separator_cells += len(row)
                index += 1
                continue
            caption = row[0]
            length = caption.node.rowspan
            if length <= 1:
                raise ValueError(f"Unhandled PDF table rowspan on page {caption.node.first_page}")
            grouped = [row[1:]] + rows[index + 1:index + length]
            groups.append(self.table_grid(grouped, caption))
            index += length
        return "\n".join(groups)

    def table_grid(self, rows: list[list[TableCell]], caption: TableCell | None = None) -> str:
        if not rows:
            raise ValueError("The source contains an empty table that needs review")
        self.audit.rendered_tables += 1
        self.table_serial += 1
        serial = self.table_serial
        columns = max(sum(cell.node.colspan for cell in row) for row in rows)
        first_row_texts = [cell.text.plain for cell in rows[0]]
        # The PDF tags both column labels in the random objectives table as data cells.
        objectives_table = first_row_texts == ["1d12", "Objective"]
        has_header = objectives_table or all(cell.header for cell in rows[0])
        header_texts = first_row_texts if has_header else []
        header_keys = [label_key(text) for text in header_texts]
        # Expand column-spanning heading labels to the columns they name.
        expanded_headers = [cell.text.plain for cell in rows[0] for _ in range(cell.node.colspan)] if has_header else []
        inverse_header = has_header and any(piece.style.color == (255, 255, 255) for cell in rows[0] for piece in cell.text.pieces if piece.text.strip())
        table_classes = "rules-table" + (" with-head" if has_header else " no-head") + (" inverse-head" if inverse_header else "")
        if objectives_table:
            table_classes += " fit-first-column"
        result = [f'<div class="table-wrap" data-min-em="{table_min_em(columns)}"><table class="{table_classes}">']
        if caption:
            attrs, anchors = self.annotate(caption.node, caption.text)
            self.audit.rendered_cells += 1
            fill = self.fill_class(caption.fill)
            result.append(f'<caption class="trait-caption{fill}"{attrs}>{anchors}{inline(caption.text, self.links)}</caption>')
        widths = None if objectives_table else table_widths(header_texts, columns)
        if widths:
            result.append("<colgroup>" + "".join(f'<col style="width:{width}%">' for width in widths) + "</colgroup>")
        start = 0
        if has_header:
            result.append("<thead>")
            result.append(self.table_row(rows[0], serial, expanded_headers, header=True))
            result.append("</thead>")
            start = 1
        result.append("<tbody>")
        pending_headers = []
        for row in rows[start:]:
            repeated = has_header and [label_key(cell.text.plain) for cell in row] == header_keys
            if repeated and header_keys == LOOT_HEADERS:
                # Keep the source text auditable and the PDF page anchor at
                # the continuation row, without adding another table header.
                for cell in row:
                    attrs, anchors = self.annotate(cell.node, cell.text)
                    pending_headers.append(f'{anchors}<span hidden{attrs}>{inline(cell.text, self.links)}</span>')
                self.audit.repeated_loot_header_cells += len(row)
                continue
            result.append(self.table_row(row, serial, expanded_headers, repeated=repeated, leading="".join(pending_headers)))
            pending_headers.clear()
        if pending_headers:
            raise ValueError("A repeated loot header has no following row")
        result.extend(["</tbody></table></div>"])
        return "\n".join(result)

    def table_row(self, row: list[TableCell], serial: int, labels: list[str], *, header: bool = False,
                  repeated: bool = False, leading: str = "") -> str:
        # An empty PDF cell has no glyph position from which to sample a fill.
        # Use the known cells to establish a uniform row's background, keeping
        # explicit individual fills when the source uses mixed backgrounds.
        known_fills = {cell.fill for cell in row if not cell.text.empty or cell.fill is not None}
        uniform_fill = len(known_fills) == 1
        row_fill = self.fill_class(next(iter(known_fills))) if uniform_fill else ""
        row_class = ("repeat-header" if repeated else "") + row_fill
        result = [f'<tr class="{row_class.strip()}">' if row_class.strip() else "<tr>"]
        column = 0
        for cell in row:
            displayed = self.correct_armor_feature_emphasis(cell)
            attrs, anchors = self.annotate(cell.node, cell.text, displayed=displayed)
            self.audit.rendered_cells += 1
            if cell.text.empty:
                self.audit.rendered_empty_cells += 1
                if row_fill or cell.fill is not None:
                    self.audit.rendered_empty_cells_with_fill += 1
            colspan = cell.node.colspan
            span = f' colspan="{colspan}"' if colspan > 1 else ""
            label_parts = list(dict.fromkeys(labels[column:column + colspan]))
            if len(label_parts) > 1 and all(part.isdigit() for part in label_parts):
                label = f"{label_parts[0]}–{label_parts[-1]}"
            else:
                label = " / ".join(label_parts)
            label_attr = f' data-label="{escape(label)}"' if label else ""
            fill = self.fill_class(cell.fill) if not uniform_fill else ""
            class_attr = f' class="{fill.strip()}"' if fill else ""
            if header or repeated:
                tag = "th"
                scope = ' scope="col"'
                cell_id = f' id="table-{serial}-col-{column + 1}"' if header else ""
            else:
                tag = "td"
                scope = f' headers="{" ".join(f"table-{serial}-col-{i + 1}" for i in range(column, column + colspan))}"' if labels else ""
                cell_id = ""
            # Values that have distinct tier lines in the original stay distinct
            # when the row is displayed as a responsive entry.
            tier_starts = [match.start() for match in re.finditer(r"\bTier [1-4]:", cell.text.plain)]
            if len(tier_starts) > 1 and tier_starts[0] == 0:
                indices = tier_starts + [len(cell.text.plain)]
                value = "\n".join(f'<span class="tier-value">{inline(cell.text.slice(a, b), self.links)}</span>' for a, b in zip(indices, indices[1:]))
            else:
                value = inline(displayed, self.links)
            cell_attrs = f'{span}{scope}{cell_id}{label_attr}{class_attr}'
            if column == 0 and leading:
                result.append(f'<{tag}{cell_attrs}>{leading}{anchors}<div class="cell-value"{attrs}>{value}</div></{tag}>')
            else:
                result.append(f'<{tag}{cell_attrs}{attrs}>{anchors}<div class="cell-value">{value}</div></{tag}>')
            column += colspan
        result.append("</tr>")
        return "".join(result)

    def correct_armor_feature_emphasis(self, cell: TableCell) -> RichText:
        refs = cell.node.refs
        label = ARMOR_FEATURE_EMPHASIS.get(refs[0]) if refs else None
        plain = cell.text.plain
        if label is None or not plain.startswith(label + " "):
            return cell.text
        page, mcid = refs[0]
        self.audit.editorial_corrections.append({
            "source_ref": f"{page}.{mcid}",
            "text": label,
            "before": "regular",
            "after": "bold italic",
        })
        prefix = cell.text.slice(0, len(label))
        emphasized = [replace(piece, style=replace(piece.style, font="QuestaSans-BoldItalic")) for piece in prefix.pieces]
        return RichText(emphasized + cell.text.slice(len(label), len(plain)).pieces)

    def fill_class(self, color: Rgb | None) -> str:
        if color is None:
            return ""
        self.audit.table_fill_colors.add(color)
        return " source-fill-" + "".join(f"{channel:02x}" for channel in color)

    def source_fill_css(self) -> str:
        rules = []
        for color in sorted(self.audit.table_fill_colors):
            code = "".join(f"{channel:02x}" for channel in color)
            selector = f"#srd-document .source-fill-{code}"
            luminance = sum(color) / 3
            # Keep exact sampled RGB values in light mode. Adapt neutral shades
            # for dark contrast and preserve the source hue of colored fills.
            dark_level = 65 if luminance < 135 else max(30, min(64, round(30 + (255 - luminance) * 0.7)))
            if max(color) - min(color) > 8 and luminance < 135:
                dark = "#" + "".join(f"{min(channel + 23, 255):02x}" for channel in color)
            else:
                dark = f"#{dark_level:02x}{dark_level:02x}{min(dark_level + 2,255):02x}"
            rules.append(f"{selector} {{ background-color: #{code}; }}")
            rules.append(f':root[data-theme="dark"] {selector} {{ background-color: {dark}; }}')
        return "\n".join(rules)

    def stat_block(self, block: Block) -> str:
        self.audit.profiles += 1
        lines = lines_for(self.source.runs_for(block.node.refs))
        title = figure_title(self.source, block)
        title_count = 1
        while title_count < len(lines) and all(run.style.font.startswith("Eveleth") for run in lines[title_count].runs if run.text.strip()):
            title_count += 1
        title_lines = lines[:title_count]
        rest = lines[title_count:]
        feature_index = next((index for index, line in enumerate(rest) if line.text.plain == "FEATURES"), None)
        if feature_index is None:
            raise ValueError(f"Page {block.page}: missing FEATURES heading for {title.plain}")
        pre, feature_label, feature_lines = rest[:feature_index], rest[feature_index].text, rest[feature_index + 1:]
        if not pre:
            raise ValueError(f"Page {block.page}: stat block {title.plain} lacks details")
        tier = pre[0].text
        metadata_start = next((i for i, line in enumerate(pre) if line.text.plain.startswith("Difficulty:")), len(pre))
        intro_lines = pre[1:metadata_start]
        metrics_lines = pre[metadata_start:]
        intro = grouped_lines(intro_lines, lambda line, prev: line.text.plain.startswith(("Motives & Tactics:", "Impulses:")))
        metrics = grouped_lines(metrics_lines, lambda line, prev: line.text.plain.startswith(("Difficulty:", "ATK:", "Experience:", "Potential Adversaries:")))
        base_x = title_lines[0].left

        def question_line(line: Line) -> bool:
            return all(run.style.italic for run in line.runs if run.text.strip())

        def starts_feature(line: Line, previous: Line) -> bool:
            content = line.text.plain
            if content.startswith(("•", "◦")):
                return True
            if question_line(line) and not question_line(previous):
                return True
            if line.left <= base_x + 2.0:
                return True
            return line.baseline - previous.baseline > max(12.5, line.size * 1.65)

        features = grouped_lines(feature_lines, starts_feature)
        expected = combine_text([title, tier, *intro, *metrics, feature_label, *features])
        attrs, anchors = self.annotate(block.node, expected)
        heading = block.heading
        section_id = heading.id if heading else f"stat-{block.page}-{self.audit.profiles}"
        environment = bool(re.search(r"\b(Exploration|Social|Traversal|Event)\b", tier.plain))
        css = "stat-block environment" if environment else "stat-block adversary"
        result = [f'<section class="{css}"{attrs}>{anchors}<h4 class="stat-name" id="{section_id}" data-index-heading>{inline(title, self.links)}</h4>',
                  f'<p class="stat-tier">{inline(tier, self.links)}</p>']
        for paragraph in intro:
            css = "stat-description" if all(piece.style.italic for piece in paragraph.pieces if piece.text.strip()) else "stat-intro"
            result.append(f'<p class="{css}">{inline(paragraph, self.links)}</p>')
        if metrics:
            result.append('<div class="stat-metrics">')
            for paragraph in metrics:
                result.append(f'<p>{inline(paragraph, self.links)}</p>')
            result.append("</div>")
        result.append(f'<h5 class="stat-features">{inline(feature_label, self.links)}</h5>')
        bullet_rows = []
        bullet_markers = []
        for feature in features:
            bullet = split_bullet(feature)
            if bullet is not None:
                marker, body = bullet
                bullet_rows.append(self.list_item(marker, body))
                bullet_markers.append(marker.plain)
                self.audit.additional_bullet_items += 1
                continue
            if bullet_rows:
                result.append(self.list_container(bullet_rows, bullet_markers, "stat-list"))
                bullet_rows = []
                bullet_markers = []
            css = "stat-question" if all(piece.style.italic for piece in feature.pieces if piece.text.strip()) else "stat-feature"
            result.append(f'<p class="{css}">{inline(feature, self.links)}</p>')
        if bullet_rows:
            result.append(self.list_container(bullet_rows, bullet_markers, "stat-list"))
        result.append("</section>")
        return "\n".join(result)

    def render_block(self, block: Block) -> str:
        if block.tag == "TOC":
            return self.toc(block)
        if block.tag == "L":
            return self.list_block(block)
        if block.tag == "Table":
            return self.table(block)
        if block.tag == "Figure":
            return self.stat_block(block)
        return self.text_block(block)

    def render_document(self) -> tuple[str, str]:
        result = []
        source_front_matter = []
        index = 0
        sphere_columns = {"Callout_3_-_3Column_Left", "Callout_3_-_3Column_Right"}
        while index < len(self.blocks):
            block = self.blocks[index]
            if block.page == 1:
                end = index
                while end < len(self.blocks) and self.blocks[end].page == 1:
                    end += 1
                source_front_matter.extend(self.render_block(item) for item in self.blocks[index:end])
                index = end
                continue
            if block.tag in sphere_columns and index >= 2 and self.blocks[index - 2].text.plain == "SPHERE OF INFLUENCE EXAMPLES":
                end = index + 1
                while end < len(self.blocks) and self.blocks[end].tag in sphere_columns:
                    end += 1
                result.append(self.sphere_examples(self.blocks[index:end]))
                index = end
                continue
            if self.is_bullet_paragraph(block):
                end = index + 1
                while end < len(self.blocks) and self.is_bullet_paragraph(self.blocks[end]):
                    end += 1
                result.append(self.bullet_paragraphs(self.blocks[index:end]))
                index = end
                continue
            if block.tag.startswith("Callout_1"):
                end = index + 1
                while end < len(self.blocks) and (self.blocks[end].tag.startswith("Callout_1") or self.blocks[end].tag == "L"):
                    end += 1
                result.append('<aside class="callout">')
                result.extend(self.render_block(item) for item in self.blocks[index:end])
                result.append("</aside>")
                index = end
                continue
            if block.tag == "Table":
                end = index + 1
                while end < len(self.blocks) and self.loot_table_continues(self.blocks[end - 1], self.blocks[end]):
                    end += 1
                result.append(self.table(block, self.blocks[index + 1:end]))
                index = end
                continue
            result.append(self.render_block(block))
            index += 1
        expected_pages = set(range(1, len(self.source.pdf) + 1))
        if self.page_anchors != expected_pages:
            raise ValueError(f"Missing source page anchors: {sorted(expected_pages - self.page_anchors)}")
        return "\n".join(result), "\n".join(source_front_matter)

    def render_index(self, cover_title: str) -> str:
        def render(heading: Heading, siblings: list[Heading]) -> str:
            title = heading.title
            if heading.page == 1:
                title = cover_title
            elif label_key(title) == "grimdark campaigns":
                title = title.upper()
            if sum(sibling.title == title for sibling in siblings) > 1 and heading.children and label_key(heading.children[0].title) in {"physical weapons", "magic weapons"}:
                title += " · " + heading.children[0].title
            label = escape(title)
            link = f'<a href="#{heading.id}" data-section="{heading.id}">{label}</a>'
            if heading.children:
                children = "\n".join(render(child, heading.children) for child in heading.children)
                return f'<li><details><summary>{link}</summary><ul>{children}</ul></details></li>'
            return f'<li class="index-leaf">{link}</li>'
        return '<ul class="index-tree">\n' + "\n".join(render(heading, self.headings) for heading in self.headings) + "\n</ul>"


def generate(pdf: Path, version: str) -> tuple[str, dict]:
    source = PdfSource(pdf)
    blocks = extract_blocks(source)
    headings = assign_headings(source, blocks)
    renderer = Renderer(source, blocks, headings)
    cover_heading = next(heading for heading in headings if heading.page == 1)
    cover_anchor = renderer.anchors(blocks[0].node.refs)
    content, source_front_matter = renderer.render_document()
    reader_title = f"Online SRD {version} (Unofficial)"
    index = renderer.render_index(reader_title)
    template = (ROOT / "reader" / "template.html").read_text(encoding="utf-8")
    css = (ROOT / "reader" / "reader.css").read_text(encoding="utf-8")
    source_colors = {run.style.color for runs in source.runs.values() for run in runs}
    for color in source_colors - {(35, 31, 32)}:
        selector = ".c-" + "".join(f"{channel:02x}" for channel in color)
        if selector not in css:
            raise ValueError(f"Source text color {color} needs a reader theme mapping")
    replacements = {
        "@@VERSION@@": escape(version),
        "@@READER_TITLE@@": escape(reader_title),
        "@@COVER_ID@@": escape(cover_heading.id),
        "@@COVER_ANCHOR@@": cover_anchor,
        "@@SOURCE_FRONT_MATTER@@": source_front_matter,
        "@@SOURCE_NAME@@": escape(pdf.name),
        "@@SOURCE_SHA256@@": source.sha256,
        "@@SOURCE_PAGES@@": str(len(source.pdf)),
        "@@CSS@@": css + "\n" + renderer.source_fill_css(),
        "@@JS@@": (ROOT / "reader" / "reader.js").read_text(encoding="utf-8"),
        "@@INDEX@@": index,
        "@@CONTENT@@": content,
    }
    # Substitute only template markers. PDF text is escaped and cannot become
    # HTML, CSS, JavaScript, or a further template substitution.
    pattern = re.compile("|".join(re.escape(key) for key in replacements))
    result = pattern.sub(lambda match: replacements[match.group()], template)
    renderer.audit.verify(result)
    report = renderer.audit.report(renderer.links, headings)
    report["version"] = version
    report["html_sha256"] = hashlib.sha256(result.encode("utf-8")).hexdigest()
    return result, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF)
    parser.add_argument("--version", default="2.0")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--check", action="store_true", help="Regenerate in memory and verify the saved HTML and audit are current")
    args = parser.parse_args()
    output = args.output or ROOT / f"daggerheart-srd-{args.version}.html"
    audit = args.audit or ROOT / f"audit-{args.version}.json"
    document, report = generate(args.pdf.resolve(), args.version)
    report_text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if not output.exists() or output.read_text(encoding="utf-8") != document:
            print(f"Generated reader differs from {output}", file=sys.stderr)
            return 1
        if not audit.exists() or audit.read_text(encoding="utf-8") != report_text:
            print(f"Generated audit differs from {audit}", file=sys.stderr)
            return 1
        print(f"Verified {output.name} and {audit.name}")
    else:
        output.write_text(document, encoding="utf-8")
        audit.write_text(report_text, encoding="utf-8")
        print(f"Wrote {output} ({output.stat().st_size:,} bytes)")
        print(f"Wrote {audit}")
    print(f"{report['source_pages']} pages, {report['rendered_structure_references']:,} source references, {report['source_tables']} source tables, {report['stat_blocks']} stat blocks, {report['source_illustrations']} illustrations")
    print(f"Verified text and emphasis in {report['text_units_verified']:,} HTML units")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
