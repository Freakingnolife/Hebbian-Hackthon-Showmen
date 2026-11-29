"""Makes docs/BOM.pdf and docs/BOM.md from docs/BOM.csv (the hardware bill of materials).

    uv run --with reportlab python docs/make_bom.py

BOM.csv is a copy of the BOM sheet's hardware rows (the sheet also tracks status and the
extras to bring). Part sizes and file names come from table.json and cad/stl.
"""

import csv
from datetime import date
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

HERE = Path(__file__).resolve().parent
FONT, BOLD = "Helvetica", "Helvetica-Bold"
for name, file in (("DejaVu", "DejaVuSans.ttf"), ("DejaVu-Bold", "DejaVuSans-Bold.ttf")):
    path = Path("/usr/share/fonts/truetype/dejavu") / file
    if path.exists():  # a font with every symbol in the sheet; Helvetica otherwise
        pdfmetrics.registerFont(TTFont(name, str(path)))
        FONT, BOLD = ("DejaVu", "DejaVu-Bold")
GROUP_FILL = {"Camera": "#e7f1fb", "Mat": "#f0efec", "Parts": "#e5f4e4", "Arm": "#f9eeda"}
WIDTHS_MM = (18, 40, 12, 22, 68, 16, 50, 51)  # fits A4 landscape inside 12 mm margins


def esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main() -> None:
    rows = list(csv.DictReader((HERE / "BOM.csv").open()))
    header = list(rows[0].keys())
    buy = sum(float(r["Est. cost (S$)"] or 0) for r in rows)
    to_print = sum(int(r["Qty"]) for r in rows if r["Get it"] == "3D print")
    to_buy = sum(1 for r in rows if r["Get it"] == "Buy")
    paper = sum(int(r["Qty"]) for r in rows if r["Get it"] == "Print (paper)")

    cell = ParagraphStyle("cell", fontName=FONT, fontSize=8.5, leading=10.5)
    head = ParagraphStyle("head", parent=cell, fontName=BOLD, textColor=colors.white)
    title = ParagraphStyle("title", fontName=BOLD, fontSize=16, leading=20)
    sub = ParagraphStyle("sub", fontName=FONT, fontSize=10, leading=13, textColor=colors.HexColor("#444444"))

    data = [[Paragraph(esc(h), head) for h in header]]
    for r in rows:
        data.append([Paragraph(esc(r[h]), cell) for h in header])
    table = Table(data, colWidths=[w * mm for w in WIDTHS_MM], repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2b2b2b")),
             ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#bbbbbb")),
             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    for i, r in enumerate(rows, start=1):
        style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor(GROUP_FILL.get(r["Group"], "#ffffff"))))
    table.setStyle(TableStyle(style))

    doc = SimpleDocTemplate(str(HERE / "BOM.pdf"), pagesize=landscape(A4), leftMargin=12 * mm,
                            rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                            title="Show me once: hardware BOM")
    summary = (f"Buy {to_buy} items, about S${buy:.0f} (estimated) &nbsp;·&nbsp; 3D print {to_print} parts "
               f"&nbsp;·&nbsp; print {paper} mats on paper &nbsp;·&nbsp; the organisers provide the SO-101 arm. "
               f"STL files in cad/stl; sizes from table.json. {date.today():%d %b %Y}.")
    doc.build([Paragraph("Show me once: hardware BOM", title), Paragraph(summary, sub), Spacer(1, 4 * mm), table])

    md = ["# Hardware BOM", "", summary.replace("&nbsp;", "").replace("·", "|"), "",
          "| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    md += ["| " + " | ".join(r[h].replace("|", "/") for h in header) + " |" for r in rows]
    md += ["", "PDF: [BOM.pdf](BOM.pdf). Made by [make_bom.py](make_bom.py) from [BOM.csv](BOM.csv)."]
    (HERE / "BOM.md").write_text("\n".join(md) + "\n")
    print(f"BOM.pdf and BOM.md: {len(rows)} rows, buy S${buy:.0f}, print {to_print} parts")


if __name__ == "__main__":
    main()
