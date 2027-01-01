"""Reports as PDF. The font is bundled because the built-in PDF fonts lack Ukrainian letters."""

import logging
from pathlib import Path

from django.utils.translation import get_language
from django.utils.translation import gettext as _
from fpdf import FPDF
from fpdf.enums import TableBordersLayout
from fpdf.fonts import FontFace

from .stats import show

FONTS = Path(__file__).parent / "fonts"
logging.getLogger("fontTools").setLevel(logging.WARNING)


class _Document(FPDF):
    def __init__(self, school, source):
        super().__init__(orientation="landscape", format="A4")
        self.school, self.source = school, source
        self.add_font("DejaVu", "", FONTS / "DejaVuSans.ttf")
        self.add_font("DejaVu", "B", FONTS / "DejaVuSans-Bold.ttf")
        self.set_margin(12)
        self.set_auto_page_break(True, 15)
        self.set_title(f"{_('Статистика розкладу')} · {school}")
        self.set_lang(get_language())

    def footer(self):
        self.set_y(-11)
        self.set_font("DejaVu", "", 7.5)
        self.set_text_color(82, 94, 117)
        page = f"{self.page_no()} / {{nb}}"
        self.cell(self.epw - 30, 5, self._fit(f"{self.school} · {self.source}", self.epw - 32))
        self.cell(30, 5, page, align="R")

    def _fit(self, text, width):
        while text and self.get_string_width(text) > width:
            text = text[:-2] + "…" if len(text) > 2 else ""
        return text


def render(reports, school: str, source: str) -> bytes:
    pdf = _Document(school, source)
    for report in reports:
        wide = max((len(table.columns) for table in report.tables), default=0) > 6
        pdf.add_page(orientation="landscape" if wide else "portrait")
        pdf.set_text_color(23, 33, 58)
        pdf.set_font("DejaVu", "B", 16)
        pdf.multi_cell(0, 8, str(report.title), new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("DejaVu", "", 9)
        if report.facts:
            facts = "  ·  ".join(
                f"{column.label}: {show(value, column.kind)}".replace(" ", "\u00a0") for column, value in report.facts)
            pdf.multi_cell(0, 5, facts, align="L", new_x="LMARGIN", new_y="NEXT")
        for table in report.tables:
            _table(pdf, table, alone=len(report.tables) == 1)
        if not report.tables:
            pdf.multi_cell(0, 8, _("Уроків немає."), new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def _table(pdf, table, alone):
    # A heading must not stay alone at the bottom of a page.
    if pdf.will_page_break(40):
        pdf.add_page()
    pdf.ln(4)
    if not alone:
        pdf.set_font("DejaVu", "B", 11)
        pdf.multi_cell(0, 6, str(table.title), new_x="LMARGIN", new_y="NEXT")
    if table.note:
        pdf.set_font("DejaVu", "", 7.5)
        pdf.set_text_color(82, 94, 117)
        pdf.multi_cell(0, 4, str(table.note), align="L", new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(23, 33, 58)
    pdf.ln(1)
    pdf.set_font("DejaVu", "", 8.5)
    pdf.set_draw_color(201, 207, 220)
    widths = [3 if i == 0 else 2 if c.kind == "text" else 1.5 for i, c in enumerate(table.columns)]
    with pdf.table(
        col_widths=widths, width=min(pdf.epw, 30 * sum(widths)), align="LEFT", line_height=4.6, padding=(0.5, 1.5),
        text_align=["LEFT" if c.kind == "text" else "RIGHT" for c in table.columns],
        borders_layout=TableBordersLayout.HORIZONTAL_LINES,
        headings_style=FontFace(emphasis="BOLD", fill_color=(238, 235, 255)),
    ) as grid:
        grid.row([str(c.label) for c in table.columns])
        for row in table.rows:
            grid.row([show(value, c.kind) for c, value in zip(table.columns, row)])
