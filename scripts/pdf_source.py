"""Read the PDF's structure and retain the font and color of every marked text run."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from functools import cached_property, lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import TypeAlias

import pikepdf
import pymupdf

Ref: TypeAlias = tuple[int, int]
Rgb: TypeAlias = tuple[int, int, int]
Box: TypeAlias = tuple[float, float, float, float]

# The source uses private-use code points for oldstyle digits and one Wingdings
# arrow. Their glyphs were checked against the rendered SRD 2.0 pages.
PRIVATE_GLYPHS = {0xE53F: "0", **{0xE540 + i: str(i) for i in range(1, 10)}, 0xF0E0: "→"}
LIGATURES = {0xFB00: "ff", 0xFB01: "fi", 0xFB02: "fl", 0xFB03: "ffi", 0xFB04: "ffl", 0xFB05: "st", 0xFB06: "st"}


@dataclass(frozen=True)
class Style:
    font: str
    size: float
    color: Rgb

    @property
    def bold(self) -> bool:
        return any(weight in self.font for weight in ("Bold", "Black", "Semibold"))

    @property
    def italic(self) -> bool:
        return "Italic" in self.font or "Oblique" in self.font


@dataclass(frozen=True)
class Link:
    page: int
    rect: Box
    uri: str | None = None
    destination: int | None = None
    target: tuple[float, float] | None = None


@dataclass(frozen=True)
class Run:
    text: str
    style: Style
    ref: Ref
    bbox: Box
    baseline: float
    x_start: float
    x_end: float
    rotated: bool = False
    link: Link | None = None


@dataclass(frozen=True)
class Glyph:
    text: str
    origin: tuple[float, float]
    bbox: Box


@dataclass
class Node:
    tag: str
    children: list[Node | Ref] = field(default_factory=list)
    page: int | None = None
    bbox: Box | None = None
    rowspan: int = 1
    colspan: int = 1

    @cached_property
    def refs(self) -> tuple[Ref, ...]:
        return tuple(ref for child in self.children for ref in (child.refs if isinstance(child, Node) else (child,)))

    @property
    def nodes(self) -> list[Node]:
        return [child for child in self.children if isinstance(child, Node)]

    @property
    def first_page(self) -> int:
        return min((page for page, _ in self.refs), default=self.page or 1)


@lru_cache(maxsize=None)
def marker_color(marker: int) -> tuple[Decimal, Decimal, Decimal]:
    """Use a reversible 24-bit RGB color to mark text for a page's MCID."""
    return tuple(Decimal(str(((marker >> shift) & 255) / 255)).quantize(Decimal("0.00000001")) for shift in (16, 8, 0))


def marker_number(color: tuple[float, ...]) -> int:
    red, green, blue = (round(value * 255) for value in color[:3])
    return (red << 16) | (green << 8) | blue


def tagged_copy(pdf: pikepdf.Pdf) -> bytes:
    """Make an in-memory copy with the MCID encoded in text color.

    MuPDF extracts glyphs with coordinates and styles but does not expose MCIDs
    in its text API. Marking each text-show operator on a temporary PDF lets us
    associate its glyphs with the actual structure tree. The original PDF is
    opened independently and never modified. The two glyph sequences must agree
    exactly before using the mapping.
    """
    for page in pdf.pages:
        instructions = []
        stack = []
        current = 0
        for instruction in pikepdf.parse_content_stream(page):
            operation = str(instruction.operator)
            if operation in ("BDC", "BMC"):
                stack.append(current)
                if len(instruction.operands) > 1 and isinstance(instruction.operands[1], pikepdf.Dictionary):
                    mcid = instruction.operands[1].get("/MCID")
                    if mcid is not None:
                        current = int(mcid) + 1
                if str(instruction.operands[0]) == "/Artifact":
                    current = 0
            elif operation == "EMC":
                current = stack.pop() if stack else 0
            elif operation in ("Tj", "TJ", "'", '"'):
                instructions.append(pikepdf.ContentStreamInstruction(marker_color(current), pikepdf.Operator("rg")))
            instructions.append(instruction)
        page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(instructions))
    buffer = BytesIO()
    pdf.save(buffer)
    return buffer.getvalue()


def read_tree(pdf: pikepdf.Pdf, heights: dict[int, float]) -> Node:
    page_numbers = {page.objgen: index for index, page in enumerate(pdf.pages, start=1)}

    def visit(value, page: int | None = None) -> list[Node | Ref]:
        if isinstance(value, int):
            if page is None:
                raise ValueError(f"MCID {value} lacks a source page")
            return [(page, value)]
        if isinstance(value, pikepdf.Array):
            return [child for entry in value for child in visit(entry, page)]
        if not isinstance(value, pikepdf.Dictionary):
            return []
        if value.get("/Pg") is not None:
            page = page_numbers[value.Pg.objgen]
        if value.get("/Type") == pikepdf.Name("/OBJR"):
            return []
        if value.get("/MCID") is not None:
            return visit(int(value.MCID), page)
        tag = str(value.get("/S", ""))[1:]
        if not tag:
            return []
        attrs = value.get("/A", pikepdf.Dictionary())
        attr_sets = [item for item in attrs if isinstance(item, pikepdf.Dictionary)] if isinstance(attrs, pikepdf.Array) else [attrs]
        bbox = None
        rowspan = colspan = 1
        for attr in attr_sets:
            if not isinstance(attr, pikepdf.Dictionary):
                continue
            if attr.get("/BBox") is not None and page is not None:
                x0, y0, x1, y1 = map(float, attr.BBox)
                bbox = (x0, heights[page] - y1, x1, heights[page] - y0)
            rowspan = int(attr.get("/RowSpan", rowspan))
            colspan = int(attr.get("/ColSpan", colspan))
        return [Node(tag, visit(value.get("/K"), page), page, bbox, rowspan, colspan)]

    if "/StructTreeRoot" not in pdf.Root:
        raise ValueError("The source PDF needs a structure tree for reliable reading order")
    return Node("Root", visit(pdf.Root.StructTreeRoot.K))


def read_links(page: pymupdf.Page) -> list[Link]:
    links = []
    for entry in page.get_links():
        if entry["kind"] == pymupdf.LINK_URI:
            links.append(Link(page.number + 1, tuple(entry["from"]), uri=entry["uri"]))
        elif entry["kind"] == pymupdf.LINK_GOTO:
            target = entry.get("to")
            links.append(Link(page.number + 1, tuple(entry["from"]), destination=entry["page"] + 1, target=tuple(target) if target is not None else None))
    return links


def union(boxes: list[Box]) -> Box:
    return (min(box[0] for box in boxes), min(box[1] for box in boxes), max(box[2] for box in boxes), max(box[3] for box in boxes))


def intersects_text(box: Box, rectangle: Box) -> bool:
    x0, y0, x1, y1 = box
    width = max(x1 - x0, 0.1)
    height = max(y1 - y0, 0.1)
    dx = max(0, min(x1, rectangle[2]) - max(x0, rectangle[0]))
    dy = max(0, min(y1, rectangle[3]) - max(y0, rectangle[1]))
    return dx >= width * 0.6 and dy >= height * 0.45


class PdfSource:
    def __init__(self, path: Path):
        self.path = path
        self.sha256 = sha256(path.read_bytes()).hexdigest()
        self.pdf = pymupdf.open(path)
        self.heights = {page.number + 1: page.rect.height for page in self.pdf}
        self.widths = {page.number + 1: page.rect.width for page in self.pdf}
        self.corrections: Counter[str] = Counter()
        self.page_glyphs: Counter[int] = Counter()
        self.artifacts: dict[int, list[str]] = defaultdict(list)
        self.links = {page.number + 1: read_links(page) for page in self.pdf}
        self.runs: dict[Ref, list[Run]] = defaultdict(list)
        with pikepdf.Pdf.open(path) as tagged:
            self.tree = read_tree(tagged, self.heights)
            marked = tagged_copy(tagged)
        with pymupdf.open(stream=marked, filetype="pdf") as colored:
            self._read_runs(colored)
        self._verify_structure_coverage()

    def _read_runs(self, colored: pymupdf.Document) -> None:
        for original_page, colored_page in zip(self.pdf, colored, strict=True):
            page = original_page.number + 1
            original = [
                (char, span) for span in original_page.get_texttrace() for char in span["chars"]
            ]
            marked = [
                (char, marker_number(span["color"]) - 1) for span in colored_page.get_texttrace() for char in span["chars"]
            ]
            if len(original) != len(marked):
                raise ValueError(f"Page {page}: marker encoding changed the number of source glyphs")
            self.page_glyphs[page] = len(original)

            # These references belong to the current page according to the actual
            # structure tree. Unmarked running page labels and Form XObject
            # footers are inventoried separately, and validated below.
            page_refs = {mcid for number, mcid in self.tree.refs if number == page}
            current_key = None
            current_chars = []
            current_span = None
            artifact_chars = []

            def flush() -> None:
                if not current_chars:
                    return
                ref = (page, current_key[0])
                self._add_run(ref, current_chars, current_span)

            for (char, span), (marked_char, mcid) in zip(original, marked, strict=True):
                if char[:3] != marked_char[:3]:
                    raise ValueError(f"Page {page}: marker encoding changed original glyph {char[:3]}")
                if mcid not in page_refs:
                    flush()
                    current_chars = []
                    current_key = None
                    artifact_chars.append(chr(char[0]))
                    continue
                if artifact_chars:
                    self.artifacts[page].append("".join(artifact_chars))
                    artifact_chars = []
                # Separate source spans and physical baselines. A rotated table
                # caption is one text run even though the glyph y values change.
                rotated = abs(span["dir"][0]) < 0.9
                baseline = round(char[2][1], 2) if not rotated else None
                key = (mcid, id(span), baseline)
                if key != current_key:
                    flush()
                    current_chars = []
                    current_span = span
                    current_key = key
                current_chars.append(char)
            flush()
            if artifact_chars:
                self.artifacts[page].append("".join(artifact_chars))

    def _add_run(self, ref: Ref, chars: list, span: dict) -> None:
        # Normalize complete physical glyphs before applying link geometry.
        # Unicode continuations of a ligature have zero-width bounding boxes,
        # so splitting individual characters first can break a linked word.
        glyphs = self._normalize_glyphs(chars)
        fragments = []
        current = []
        previous_link = None
        for glyph in glyphs:
            link = next((item for item in self.links[ref[0]] if intersects_text(glyph.bbox, item.rect)), None)
            if current and link != previous_link:
                fragments.append((current, previous_link))
                current = []
            current.append(glyph)
            previous_link = link
        if current:
            fragments.append((current, previous_link))
        style = Style(span["font"], round(span["size"], 2), tuple(round(value * 255) for value in span["color"][:3]))
        for fragment, link in fragments:
            text = "".join(glyph.text for glyph in fragment)
            box = union([glyph.bbox for glyph in fragment])
            x, y = fragment[0].origin
            self.runs[ref].append(Run(text, style, ref, box, y, x, box[2], abs(span["dir"][0]) < 0.9, link))

    def _normalize_glyphs(self, chars: list) -> list[Glyph]:
        result: list[Glyph] = []
        ligature_right = None
        for index, (codepoint, glyph, origin, bbox) in enumerate(chars):
            # InDesign adds apparent spaces *inside* the glyph bounds of some
            # ligatures. The glyph already represents the entire letter group;
            # removing those overlapped placeholders restores the visible word.
            if codepoint == 32 and ligature_right is not None and origin[0] < ligature_right - 0.25:
                self.corrections["overlapping_ligature_spaces"] += 1
                continue
            if glyph != -1:
                expanded = codepoint in LIGATURES or (index + 1 < len(chars) and chars[index + 1][1] == -1)
                ligature_right = bbox[2] if expanded else None
            if codepoint in PRIVATE_GLYPHS:
                text = PRIVATE_GLYPHS[codepoint]
                self.corrections["private_glyphs"] += 1
            elif codepoint in LIGATURES:
                text = LIGATURES[codepoint]
                self.corrections["ligature_codepoints"] += 1
            elif codepoint == 0x00AD:
                self.corrections["discretionary_hyphens"] += 1
                continue
            else:
                if 0xE000 <= codepoint <= 0xF8FF or codepoint == 0xFFFD:
                    raise ValueError(f"Unhandled PDF glyph U+{codepoint:04X}")
                text = chr(codepoint)
            if glyph == -1:
                if not result or result[-1].origin != tuple(origin):
                    raise ValueError(f"PDF ligature continuation has no matching glyph at {origin}")
                primary = result[-1]
                result[-1] = Glyph(primary.text + text, primary.origin, primary.bbox)
            else:
                result.append(Glyph(text, tuple(origin), tuple(bbox)))
        return result

    def _verify_structure_coverage(self) -> None:
        refs = Counter(self.tree.refs)
        duplicated = [ref for ref, count in refs.items() if count != 1]
        if duplicated:
            raise ValueError(f"Duplicate structure references: {duplicated[:10]}")
        figure_refs = {ref for node in self.walk(self.tree) if node.tag == "Figure" for ref in node.refs}
        missing = set(refs) - set(self.runs) - figure_refs
        if missing:
            raise ValueError(f"Text-bearing structure references could not be decoded: {sorted(missing)[:20]}")
        for page, chunks in self.artifacts.items():
            # These are the repeated running footer and printed page number.
            # They are represented by source-page metadata and anchors instead
            # of interrupting the flowing paragraphs.
            artifact = "".join(chunks).strip()
            valid = {f"{page}Daggerheart SRD", f"Daggerheart SRD{page}", str(page), ""}
            if artifact not in valid:
                raise ValueError(f"Page {page}: untagged text needs review: {artifact!r}")

    @staticmethod
    def walk(node: Node):
        yield node
        for child in node.nodes:
            yield from PdfSource.walk(child)

    def runs_for(self, refs: tuple[Ref, ...]) -> list[Run]:
        return [run for ref in refs for run in self.runs.get(ref, ())]

    def bounds(self, node: Node) -> Box:
        if node.bbox is not None:
            return node.bbox
        first_page = node.first_page
        boxes = [run.bbox for run in self.runs_for(node.refs) if run.ref[0] == first_page]
        return union(boxes) if boxes else (0, 0, 0, 0)

    @lru_cache(maxsize=None)
    def filled_rectangles(self, page: int) -> tuple[tuple[Box, Rgb], ...]:
        rectangles = []
        for drawing in self.pdf[page - 1].get_drawings():
            if drawing.get("fill") is None:
                continue
            color = tuple(round(component * 255) for component in drawing["fill"][:3])
            for item in drawing["items"]:
                if item[0] == "re" and item[1].width > 3 and item[1].height > 3:
                    rectangles.append((tuple(item[1]), color))
        return tuple(rectangles)

    def cell_fill(self, node: Node) -> Rgb | None:
        """Find the printed fill underneath a table cell's first visible run."""
        run = next((run for run in self.runs_for(node.refs) if run.text.strip()), None)
        if run is None:
            return None
        x = (run.bbox[0] + run.bbox[2]) / 2
        y = (run.bbox[1] + run.bbox[3]) / 2
        matches = [(box, color) for box, color in self.filled_rectangles(run.ref[0]) if box[0] <= x <= box[2] and box[1] <= y <= box[3]]
        if not matches:
            return None
        # A cell can be printed over a larger shaded region. Use the most
        # specific underlying filled rectangle.
        return min(matches, key=lambda match: (match[0][2] - match[0][0]) * (match[0][3] - match[0][1]))[1]

    def figure_png(self, figure: Node) -> bytes:
        page = self.pdf[figure.first_page - 1]
        if figure.bbox is None:
            raise ValueError(f"Missing bounds for figure on page {figure.first_page}")
        rect = pymupdf.Rect(figure.bbox)
        # Keep the original grayscale artwork, with transparent page background.
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(4, 4), clip=rect, alpha=True)
        return pixmap.tobytes("png")
