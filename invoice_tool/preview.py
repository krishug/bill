"""Interactive receipt preview with page-specific highlights in source coordinates."""

from __future__ import annotations
import re
from pathlib import Path
from PIL import Image, ImageOps, ImageTk
from .models import parse_decimal
from .parser import MONEY_RE


def hit_lines(record, page, field):
    """Pick a matching label/value on this page. Never highlight a different numeric value."""
    lines = [x for x in record.raw_ocr if x.get("box") and x.get("page_number", page) == page]
    value = (
        record.page_values.get(page, {}).get(field)
        if field in record.conflicts
        else getattr(record, field, None)
    )
    if value is None:
        return []
    money = field in ("amount", "tax", "total")
    candidates = []

    def center(b):
        return sum(p[1] for p in b["box"]) / len(b["box"])

    for item in lines:
        txt = re.sub(r"\s+", "", str(item["text"]))
        if money:
            if not any(
                parse_decimal(m.group(1).replace(" ", "").replace("，", ",")) == parse_decimal(value)
                for m in MONEY_RE.finditer(item["text"].replace("，", ","))
            ):
                continue
            targets = [
                center(t)
                for t in lines
                if "合计" in t["text"].replace(" ", "")
                and (field == "total") == ("价税" in t["text"].replace(" ", ""))
            ]
            diff = min([abs(center(item) - y) for y in targets], default=0)
            candidates.append((diff, item))
        elif str(value).replace(" ", "") in txt:
            candidates.append((0, item))
    if not candidates:
        return []
    return [min(candidates, key=lambda x: x[0])[1]]


class Preview:
    def __init__(self, canvas):
        self.c = canvas
        self.img = self.photo = self.record = None
        self.page = 1
        self.factor = 1
        self.turn = 0
        self.active = None
        self.job = None
        self.matrix = None
        canvas.bind("<Configure>", self.resize)
        canvas.bind("<ButtonPress-1>", lambda e: canvas.scan_mark(e.x, e.y))
        canvas.bind("<B1-Motion>", lambda e: canvas.scan_dragto(e.x, e.y, gain=1))
        canvas.bind("<MouseWheel>", lambda e: self.zoom(1.2 if e.delta > 0 else 1 / 1.2))
        self.tip = "选择一条记录，查看对应票面"

    def resize(self, event):
        if self.job:
            self.c.after_cancel(self.job)
        self.job = self.c.after(90, self.draw)

    def load(self, r, page=1):
        self.img = self.photo = self.matrix = None
        self.record = r
        self.page = page
        self.turn = 0
        self.factor = 1
        self.active = None
        self.tip = "选择一条记录，查看对应票面"
        if r:
            try:
                if Path(r.file_path).suffix.lower() == ".pdf":
                    import pymupdf

                    with pymupdf.open(r.file_path) as doc:
                        p = doc.load_page(page - 1)
                        self.scale = min(2, 3200 / max(p.rect.width, p.rect.height))
                        self.matrix = p.rotation_matrix
                        pix = p.get_pixmap(matrix=pymupdf.Matrix(self.scale, self.scale), alpha=False)
                        self.img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                else:
                    with Image.open(r.file_path) as im:
                        self.img = ImageOps.exif_transpose(im).convert("RGB")
            except Exception:
                self.tip = "无法预览，请检查文件是否可读或已加密"
        self.draw()

    def zoom(self, ratio):
        self.factor = 1 if not ratio else min(8, max(0.6, self.factor * ratio))
        self.draw()

    def rotate(self):
        self.turn = (self.turn + 1) % 4
        self.draw()

    def focus(self, field):
        self.active = field
        self.draw()

    def draw(self):
        self.job = None
        c = self.c
        w, h = max(2, c.winfo_width()), max(2, c.winfo_height())
        c.delete("all")
        c.xview_moveto(0)
        c.yview_moveto(0)
        c.configure(scrollregion=(0, 0, w, h))
        if self.img is None:
            c.create_text(w / 2, h / 2, text=self.tip, fill="#6d7e90", font=("Microsoft YaHei UI", 10))
            return
        ow, oh = self.img.size
        iw, ih = (oh, ow) if self.turn % 2 else (ow, oh)
        scale = max(0.005, min((w - 26) / iw, (h - 22) / ih) * self.factor)
        scale = min(scale, 4800 / max(iw, ih))
        ww, hh = max(1, round(iw * scale)), max(1, round(ih * scale))
        cw, ch = max(w, ww + 20), max(h, hh + 20)
        x, y = (cw - ww) / 2, (ch - hh) / 2
        c.configure(scrollregion=(0, 0, cw, ch))
        im = self.img.resize((hh, ww) if self.turn % 2 else (ww, hh), Image.Resampling.LANCZOS)
        if self.turn:
            im = im.rotate(-90 * self.turn, expand=True)
        self.photo = ImageTk.PhotoImage(im)
        c.create_rectangle(x + 2, y + 2, x + ww + 2, y + hh + 2, width=0, fill="#c5d0db")
        c.create_image(x, y, anchor="nw", image=self.photo)
        cx, cy = cw / 2, ch / 2
        if self.active:
            hits = hit_lines(self.record, self.page, self.active)
            for item in hits:
                pts = []
                for px, py in item["box"]:
                    if self.matrix is not None:
                        if item.get("coordinate_unit") == "pdf-point":
                            import pymupdf

                            px, py = pymupdf.Point(px, py) * self.matrix
                            px, py = px * self.scale, py * self.scale
                        else:
                            px, py = px * self.scale / 2, py * self.scale / 2
                    a, b = ow, oh
                    for _ in range(self.turn):
                        px, py = b - py, px
                        a, b = b, a
                    pts.append((x + px * scale, y + py * scale))
                xs, ys = zip(*pts)
                cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
                c.create_rectangle(
                    min(xs) - 3, min(ys) - 3, max(xs) + 3, max(ys) + 3, outline="#ec7412", width=2
                )
            if not hits:
                c.create_rectangle(5, 5, 209, 31, fill="#fff5de", outline="")
                c.create_text(12, 18, text="本页未找到可定位的原始值", anchor="w", fill="#90510d")
        c.xview_moveto(max(0, (cx - w / 2) / cw))
        c.yview_moveto(max(0, (cy - h / 2) / ch))
