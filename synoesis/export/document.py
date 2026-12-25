"""One neutral document, written as DOCX or PDF with the same sober layout."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from synoesis.processing.arabic import has_arabic

FONTS = Path(__file__).with_name("fonts")
INK, MUTED, RULE, ACCENT = (28, 32, 38), (98, 104, 114), (205, 209, 216), (20, 75, 95)
_CONTROL = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
Format = Literal["docx", "pdf"]
MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}


def clean(text: Any) -> str:
    """External text: no control or direction-override character reaches a file."""
    return _CONTROL.sub("", "" if text is None else str(text)).strip()


@dataclass
class Block:
    kind: Literal["heading", "text", "muted", "bullet", "claim", "table"]
    text: str = ""
    note: str = ""  # second line of a claim: verdict, grades, confidence
    refs: list[int] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    widths: list[int] = field(default_factory=list)


@dataclass
class Reference:
    title: str
    source: str
    url: str | None
    published: datetime | None
    grade: str | None


@dataclass
class Report:
    title: str
    kind: str
    generated_at: datetime
    subtitle: str = ""
    blocks: list[Block] = field(default_factory=list)
    references: list[Reference] = field(default_factory=list)
    method: list[str] = field(default_factory=list)

    def add(self, kind: Any, text: str = "", **values: Any) -> None:
        self.blocks.append(Block(kind=kind, text=clean(text), **values))

    def cite(self, reference: Reference) -> int:
        """Number of the reference, the same one for the same page."""
        key = (reference.url or reference.title, reference.source)
        for number, known in enumerate(self.references, 1):
            if (known.url or known.title, known.source) == key:
                return number
        self.references.append(reference)
        return len(self.references)

    def stamp(self) -> str:
        return f"{self.kind} · établi le {self.generated_at:%d/%m/%Y à %H:%M} UTC"


def marks(refs: list[int]) -> str:
    return "".join(f" [{n}]" for n in refs)


def reference_line(reference: Reference) -> str:
    parts = [clean(reference.title) or "sans titre", clean(reference.source)]
    if reference.published:
        parts.append(f"{reference.published:%d/%m/%Y}")
    else:
        parts.append("date inconnue")
    if reference.grade:
        parts.append(f"fiabilité {reference.grade}")
    return ", ".join(p for p in parts if p)


def render(report: Report, fmt: Format) -> bytes:
    return to_docx(report) if fmt == "docx" else to_pdf(report)


# --- DOCX -----------------------------------------------------------------------------------


def to_docx(report: Report) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.2)
    section.top_margin = section.bottom_margin = Cm(2)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(10.5)
    normal.font.color.rgb = RGBColor(*INK)
    normal.paragraph_format.space_after = Pt(5)
    for name, size in (("Title", 20), ("Heading 1", 13), ("Heading 2", 11)):
        style = doc.styles[name]
        style.font.name, style.font.size, style.font.bold = "Calibri", Pt(size), True
        style.font.color.rgb = RGBColor(*(INK if name == "Title" else ACCENT))
        fonts = style.element.get_or_add_rPr().find(qn("w:rFonts"))
        if fonts is not None:  # the default theme font would win over the name set above
            for key in list(fonts.attrib):
                if key.endswith("Theme"):
                    del fonts.attrib[key]

    def write(paragraph: Any, text: str, muted: bool = False) -> None:
        run = paragraph.add_run(text)
        if muted:
            run.font.size, run.font.color.rgb = Pt(9), RGBColor(*MUTED)
        if mostly_arabic(text):
            paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            paragraph._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
            run._r.get_or_add_rPr().append(OxmlElement("w:rtl"))

    doc.core_properties.title = clean(report.title)[:250]
    doc.core_properties.author = "SYNOESIS"
    write(doc.add_paragraph(style="Title"), clean(report.title))
    write(doc.add_paragraph(), report.stamp(), muted=True)
    if report.subtitle:
        write(doc.add_paragraph(), clean(report.subtitle), muted=True)
    for block in report.blocks:
        if block.kind == "heading":
            doc.add_heading(block.text, level=1)
        elif block.kind == "bullet":
            write(doc.add_paragraph(style="List Bullet"), block.text + marks(block.refs))
        elif block.kind == "claim":
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.keep_with_next = True
            paragraph.paragraph_format.space_after = Pt(0)
            write(paragraph, block.text + marks(block.refs))
            write(doc.add_paragraph(), clean(block.note), muted=True)
        elif block.kind == "table":
            table = doc.add_table(rows=1, cols=len(block.headers), style="Table Grid")
            for cell, head in zip(table.rows[0].cells, block.headers, strict=True):
                cell.paragraphs[0].add_run(clean(head)).bold = True
            for row in block.rows:
                for cell, value in zip(table.add_row().cells, row, strict=True):
                    write(cell.paragraphs[0], clean(value))
            if block.widths:
                total = sum(block.widths)
                for row_cells in table.rows:
                    for cell, width in zip(row_cells.cells, block.widths, strict=True):
                        cell.width = Cm(16.6 * width / total)
            doc.add_paragraph()
        else:
            write(doc.add_paragraph(), block.text + marks(block.refs), block.kind == "muted")
    doc.add_heading("Sources", level=1)
    for number, reference in enumerate(report.references, 1):
        write(doc.add_paragraph(), f"[{number}] {reference_line(reference)}")
        if reference.url:
            write(doc.add_paragraph(), clean(reference.url), muted=True)
    if not report.references:
        write(doc.add_paragraph(), "Aucune source citée.")
    doc.add_heading("Méthode", level=1)
    for line in report.method:
        write(doc.add_paragraph(style="List Bullet"), clean(line))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def mostly_arabic(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(has_arabic(c) for c in letters) * 2 > len(letters)


# --- PDF ------------------------------------------------------------------------------------


_EAST_ASIAN = re.compile(r"[\u3000-\u30ff\u3130-\u318f\u3400-\u9fff\uac00-\ud7a3\uff00-\uffef]")


def _all_text(report: Report) -> str:
    parts = [report.title, *report.method]
    for block in report.blocks:
        parts += [block.text, block.note, *block.headers, *(v for r in block.rows for v in r)]
    return " ".join([*parts, *(reference_line(r) for r in report.references)])


def to_pdf(report: Report) -> bytes:
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos
    from fpdf.fonts import FontFace

    class Page(FPDF):
        def footer(self) -> None:
            self.set_y(-14)
            self.set_font("dejavu", size=7.5)
            self.set_text_color(*MUTED)
            self.cell(0, 6, f"SYNOESIS · page {self.page_no()}/{{nb}}", align="C")

    pdf = Page(format="A4")
    pdf.add_font("dejavu", "", str(FONTS / "DejaVuSans.ttf"))
    pdf.add_font("dejavu", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
    pdf.set_text_shaping(True)
    # Chinese, Japanese and Korean fonts are heavy: loaded only when the text needs them.
    if _EAST_ASIAN.search(_all_text(report)):
        for name in ("NotoSansSC", "NotoSansKR"):
            pdf.add_font(name.lower(), "", str(FONTS / f"{name}-Regular.ttf"))
        pdf.set_fallback_fonts(["notosanssc", "notosanskr"], exact_match=False)
    pdf.set_margins(20, 18, 20)
    pdf.set_auto_page_break(True, 20)
    pdf.set_title(clean(report.title)[:250])
    pdf.set_author("SYNOESIS")
    pdf.add_page()
    known: set[int] = set()
    for font in pdf.fonts.values():
        known.update(getattr(font, "cmap", {}))

    def shown(text: str) -> str:
        """Characters no font has (emoji) are named as missing, not boxed."""
        out = "".join(c if c in "\n " or ord(c) in known else "\0" for c in clean(text))
        return re.sub(r"\0[\0\s]*", "[…] ", out).strip()

    def write(
        text: str, size: float = 9.5, bold: bool = False, color: Any = INK, indent: float = 0
    ) -> None:
        pdf.set_font("dejavu", "B" if bold else "", size)
        pdf.set_text_color(*color)
        pdf.set_x(pdf.l_margin + indent)
        pdf.multi_cell(
            0,
            size * 0.52,
            shown(text),
            align="R" if mostly_arabic(text) else "L",
            new_x=XPos.LMARGIN,
            new_y=YPos.NEXT,
        )

    def heading(text: str) -> None:
        if pdf.get_y() > pdf.h - 50:
            pdf.add_page()
        pdf.ln(4)
        write(text, 12, True, ACCENT)
        pdf.set_draw_color(*RULE)
        pdf.line(pdf.l_margin, pdf.get_y() + 1, pdf.w - pdf.r_margin, pdf.get_y() + 1)
        pdf.ln(3)

    write(report.title, 17, True)
    pdf.ln(1)
    write(report.stamp(), 8.5, color=MUTED)
    if report.subtitle:
        write(report.subtitle, 8.5, color=MUTED)
    for block in report.blocks:
        text = block.text + marks(block.refs)
        if block.kind == "heading":
            heading(block.text)
        elif block.kind == "bullet":
            write(f"• {text}", indent=3)
            pdf.ln(1)
        elif block.kind == "claim":
            with pdf.unbreakable() if len(text) < 900 else _nothing():
                write(text)
                write(block.note, 7.8, color=MUTED)
            pdf.ln(2)
        elif block.kind == "table":
            pdf.set_font("dejavu", "", 8)
            pdf.set_text_color(*INK)
            pdf.set_draw_color(*RULE)
            head = FontFace(emphasis="BOLD", color=INK, fill_color=(240, 242, 245))
            with pdf.table(
                headings_style=head,
                col_widths=tuple(block.widths) or None,
                line_height=4.4,
                padding=1.2,
                text_align="LEFT",
            ) as table:
                for values in [block.headers, *block.rows]:
                    row = table.row()
                    for value in values:
                        row.cell(shown(value) or " ")
            pdf.ln(2)
        else:
            write(
                text,
                8.5 if block.kind == "muted" else 9.5,
                color=MUTED if block.kind == "muted" else INK,
            )
            pdf.ln(1.5)
    heading("Sources")
    for number, reference in enumerate(report.references, 1):
        write(f"[{number}] {reference_line(reference)}", 8.5)
        if reference.url:
            pdf.set_font("dejavu", "", 7.5)
            pdf.set_text_color(*ACCENT)
            link = reference.url if reference.url.startswith(("https://", "http://")) else ""
            pdf.multi_cell(
                0, 4, shown(reference.url), link=link, new_x=XPos.LMARGIN, new_y=YPos.NEXT
            )
        pdf.ln(1)
    if not report.references:
        write("Aucune source citée.")
    heading("Méthode")
    for line in report.method:
        write(f"• {line}", 8.5, indent=3)
        pdf.ln(0.8)
    return bytes(pdf.output())


class _nothing:
    def __enter__(self) -> None: ...
    def __exit__(self, *_: object) -> None: ...
