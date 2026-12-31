"""Local disposable input fixtures for bill. Every page visibly marked as fictional."""

import io
import sys
from pathlib import Path
import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFont

base = Path(sys.argv[1]).resolve()
base.mkdir(parents=True, exist_ok=True)
if any((base / d).exists() for d in ("samples", "checks")):
    raise FileExistsError("请指定未包含 samples 和 checks 的测试目录。")
inputs = base / "samples"
inputs.mkdir(exist_ok=True)
edge = base / "checks"
edge.mkdir(exist_ok=True)
seller = "星河模拟设备有限公司"


def rows(no, amount="100.00", tax="13.00", total="113.00", method="normal"):
    result = [
        (35, 44, "模拟测试样张    无效凭证", 18),
        (35, 86, "发票号码：" + no, 15),
        (430, 86, "开票日期：2026年12月30日", 13),
        (35, 126, "购买方信息", 14),
        (35, 156, "名称：模拟采购有限公司", 14),
        (385, 126, "销售方信息", 14),
        (385, 156, "名称：" + seller, 14),
        (35, 218, "项目名称", 14),
        (255, 218, "数量", 14),
        (405, 218, "金额", 14),
        (535, 218, "税率", 14),
        (643, 218, "税额", 14),
        (35, 264, "模拟零部件", 14),
        (265, 264, "1", 14),
        (386, 264, amount, 14),
        (535, 264, "13%", 14),
        (626, 264, tax, 14),
        (35, 340, "合计", 16),
        (386, 340, amount, 16),
        (626, 340, tax, 16),
        (35, 398, "价税合计（小写）", 16),
        (557, 398, total, 16),
        (35, 455, "本页仅供软件功能测试，不得用于报销。", 12),
    ]
    if method == "inline":
        result[5:7] = [(385, 156, "销售方名称：" + seller, 14)]
    if method == "opposite":
        result[3:7] = [
            (35, 126, "销售方信息", 14),
            (35, 156, "名称：" + seller, 14),
            (385, 126, "购买方信息", 14),
            (385, 156, "名称：模拟采购有限公司", 14),
        ]
    return result


def image_bytes(data, turn=0):
    im = Image.new("RGB", (1440, 960), "white")
    d = ImageDraw.Draw(im)
    for y in (57, 104, 180, 288, 362, 422):
        d.line((55, y * 2, 1385, y * 2), fill="#929fb0", width=2)
    for x, y, t, size in data:
        f = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 2 * size)
        d.text((x * 2, y * 2), t, font=f, anchor="ls", fill="#182738")
    if turn:
        im = im.rotate(turn, expand=True)
    stream = io.BytesIO()
    im.save(stream, format="JPEG", quality=93)
    return stream.getvalue()


def pdf(dest, pages):
    with fitz.open() as doc:
        for data in pages:
            p = doc.new_page(width=720, height=480)
            if isinstance(data, bytes):
                p.insert_image(p.rect, stream=data)
                continue
            for y in (57, 104, 180, 288, 362, 422):
                p.draw_line((28, y), (692, y), color=(0.56, 0.63, 0.69), width=0.65)
            for x, y, t, size in data:
                p.insert_text((x, y), t, fontsize=size, fontname="china-s", color=(0.09, 0.15, 0.23))
        doc.save(dest, deflate=True)


pdf(inputs / "01_电子票.pdf", [rows("00001234567890123456")])
(inputs / "02_正向图片.jpg").write_bytes(image_bytes(rows("00010002")))
(inputs / "03_旋转图片.jpg").write_bytes(image_bytes(rows("00010003"), 90))
pdf(inputs / "04_扫描件.pdf", [image_bytes(rows("00010004"))])
pdf(inputs / "05_负数.pdf", [rows("00010005", "-200.00", "-26.00", "-226.00")])
pdf(inputs / "06_合计少一分.pdf", [rows("00010006", total="112.99")])
pdf(inputs / "07_重复甲.pdf", [rows("00010007")])
pdf(inputs / "08_重复乙.pdf", [rows("00010007")])
pdf(inputs / "09_同票两页.pdf", [rows("00010009")] * 2)
pdf(
    inputs / "10_三页金额冲突.pdf",
    [rows("00010010"), rows("00010010", "200.00", "26.00", "226.00"), rows("00010010")],
)
pdf(inputs / "11_同框销方.pdf", [rows("00010011", method="inline")])
(inputs / "12_损坏文件.pdf").write_bytes(b"synthetic fixture - expected failure")
pdf(edge / "01_合计多一分.pdf", [rows("00010013", total="113.01")])
pdf(edge / "02_同票两页冲突.pdf", [rows("00010014"), rows("00010014", "200.00", "26.00", "226.00")])
pdf(edge / "03_倒置字段.pdf", [rows("00010015", method="opposite")])
print("Synthetic fixtures:", inputs)
