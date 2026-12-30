"""Generate synthetic lease PDFs. Run python tests/pdf_fixtures.py OUTPUT_DIR.

Requires ReportLab, Pillow and a Chinese TrueType font. No input PDFs are read.
"""
from argparse import ArgumentParser
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfdoc, pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas


INK = HexColor("#163652")
X, WIDTH, HEIGHT = 154, 168, 23
TENANT, RENT = 678, 635


def page(pdf, number=1, count=1):
    pdf.setFillColor(INK)
    pdf.setFont("Chinese", 21)
    pdf.drawString(60, 765, "房屋租赁合同")
    pdf.setFont("Chinese", 11)
    pdf.drawRightString(532, 765, f"虚构测试样本    {number} / {count}")
    pdf.setStrokeColor(INK)
    pdf.line(60, 748, 532, 748)
    pdf.setFont("Chinese", 14)
    if number == 1:
        pdf.drawString(60, 718, "出租人与承租人共同确认下列房屋信息、租金及交付条件。")
        blank(pdf, "承租人", TENANT)
        blank(pdf, "每月租金", RENT, "元，每月五日前支付。")


def blank(pdf, label, y, suffix=""):
    pdf.drawString(60, y, label + "：")
    pdf.drawString(X, y - 4, "_" * 24)
    if suffix:
        pdf.drawString(X + WIDTH + 8, y, suffix)


def terms(pdf):
    pdf.drawString(60, 475, "第一条  房屋仅供日常居住，租赁期限为十二个月。")
    pdf.drawString(60, 440, "第二条  双方在交付时共同核对水电读数，并签署交接清单。")
    pdf.drawString(60, 405, "第三条  退租时，承租人清点家具，结清水电费，交还钥匙。")


def appearance(pdf, name, text):
    # Embed Chinese in the annotation itself, outside the page text stream.
    pdf.beginForm(name, 0, 0, WIDTH, HEIGHT)
    pdf.setFillColor(INK)
    pdf.setFont("Chinese", 15)
    pdf.drawString(4, 4, text)
    pdf.endForm()
    ref = pdfdoc.PDFObjectReference(pdfdoc.xObjectName(name))
    return pdfdoc.PDFDictionary({"N": ref})


def form(pdf):
    page(pdf)
    blank(pdf, "房屋地址", 592)
    blank(pdf, "备注", 549)
    blank(pdf, "查阅密码", 506)
    terms(pdf)
    for name, y, value, flags in (
        ("tenant", TENANT, "林知夏", {}),
        ("rent", RENT, "6380", {}),
        ("remarks", 549, "", {}),
        ("internal", 370, "HIDDEN-9731", {"annotationFlags": "hidden"}),
        ("password", 506, "PASS-4082", {"fieldFlags": "password"}),
    ):
        # ReportLab's built-in widget appearance supports Latin text only
        # and does not mask passwords. Keep /V and the visible /AP distinct.
        display = {"tenant": "", "password": "*" * len(value)}.get(name, value)
        pdf.acroForm.textfield(name=name, x=X, y=y - 4, width=WIDTH, height=HEIGHT,
                               value=display, fontSize=15, borderWidth=0,
                               fillColor=white, textColor=INK, **flags)
        field = pdf._doc.idToObject[pdf.acroForm.fields[-1].name].dict
        field["V"] = field["DV"] = pdfdoc.PDFString(value)
        if name == "tenant":
            field["AP"] = appearance(pdf, name, value)
    address = "云杉花园五号楼"
    pdf.freeTextAnnotation(address, pdfdoc.PDFString("/Helv 15 Tf 0 g"),
                           Rect=(X, 588, X + WIDTH, 588 + HEIGHT), F=4,
                           AP=appearance(pdf, "address", address))


def overlay(pdf):
    page(pdf, 1, 2)
    terms(pdf)
    # The page stream deliberately ends with values for earlier lines.
    pdf.drawString(60, 82, "补充约定：车位费用另计，每月三百元。")
    pdf.drawString(X + 4, RENT, "7820")
    pdf.drawString(X + 4, TENANT, "江明远")
    pdf.showPage()
    page(pdf, 2, 2)
    pdf.drawString(60, 704, "第四条  末页交接清单包括两把大门钥匙和一张门禁卡。")
    pdf.drawString(60, 668, "第五条  本合同一式两份，双方各执一份。")


def mixed(pdf, font_path):
    page(pdf)
    terms(pdf)
    # These two values must be absent from every searchable text layer.
    font = ImageFont.truetype(str(font_path), 72)
    for y, value in ((TENANT, "叶青禾"), (RENT, "9260")):
        image = Image.new("RGB", (360, 96), "white")
        ImageDraw.Draw(image).text((16, 48), value, font=font, fill="black", anchor="lm")
        pdf.drawImage(ImageReader(image), X, y - 2, width=90, height=24)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--font", type=Path, default=Path("/System/Library/Fonts/STHeiti Light.ttc"))
    args = parser.parse_args()
    pdfmetrics.registerFont(TTFont("Chinese", str(args.font)))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for kind in ("form", "overlay", "mixed"):
        path = args.output_dir / f"lease-{kind}.pdf"
        pdf = Canvas(str(path), pagesize=A4, invariant=1)
        pdf.setTitle("房屋租赁合同（虚构测试样本）")
        if kind == "form":
            form(pdf)
        elif kind == "overlay":
            overlay(pdf)
        else:
            mixed(pdf, args.font)
        pdf.save()
        print(path)


if __name__ == "__main__":
    main()
