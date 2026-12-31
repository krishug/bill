"""Bill 2.0 desktop workbench. All Tk calls stay on the main thread."""

from __future__ import annotations
import os
import json
import queue
import threading
import uuid
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk, filedialog, messagebox
from urllib.parse import urlsplit

from .batch import BatchProcessor, discover_input_files, SUPPORTED_SUFFIXES
from .cloud import VisionConfig, apply_cloud_result, cloud_fallback_needed, extract_with_vision
from .excel_export import export_excel, totals
from .history import History
from .models import parse_decimal, validate_invoice_number
from .preview import Preview
from .validation import validate_record, mark_duplicates

BG = "#eff3f6"
PAPER = "#ffffff"
INK = "#182d40"
MUTED = "#597086"
LINE = "#d8e2e9"
TEAL = "#00776e"
NAVY = "#18334b"
MINT = "#dbf3ed"
FONT = "Microsoft YaHei UI"
STATES = {
    "全部": (NAVY, "#e3ebf4"),
    "成功": ("#046c59", "#e3f6ef"),
    "待复核": ("#94500b", "#fff3da"),
    "失败": ("#b03737", "#ffebea"),
}
FIELDS = [
    ("invoice_number", "发票号码"),
    ("seller_name", "销售方名称"),
    ("amount", "金额"),
    ("tax", "税额"),
    ("total", "价税合计"),
]
HOME = Path(os.environ.get("BILL_DATA", Path(os.environ.get("LOCALAPPDATA", Path.home())) / "BillDesk"))


def money(v):
    return "" if v is None else f"{v:,.2f}"


def resolve_paths(items):
    result = {}
    for path in map(Path, items):
        for f in discover_input_files(path) if path.is_dir() else [path]:
            if f.is_file() and f.suffix.lower() in SUPPORTED_SUFFIXES:
                result.setdefault(str(f.resolve()).casefold(), f.resolve())
    return list(result.values())


def label(parent, text="", color=INK, size=10, bold=False, **kw):
    return tk.Label(
        parent,
        text=text,
        bg=kw.pop("bg", parent.cget("bg")),
        fg=color,
        font=(FONT, size, "bold" if bold else "normal"),
        bd=0,
        **kw,
    )


def btn(parent, text, cmd, variant="soft", small=False):
    bg, fg, hover = {
        "soft": ("#eaf0f5", NAVY, "#dce6ee"),
        "main": (TEAL, "white", "#00635b"),
        "sub": (MINT, TEAL, "#bfe8de"),
        "red": ("#ffebea", "#b03737", "#fbdada"),
        "plain": (PAPER, MUTED, "#e8eff6"),
    }[variant]
    b = tk.Button(
        parent,
        text=text,
        command=cmd,
        font=(FONT, 9 if small else 10, "bold"),
        relief="flat",
        bd=0,
        bg=bg,
        fg=fg,
        activebackground=hover,
        activeforeground=fg,
        disabledforeground="#91a5b1",
        padx=9 if small else 14,
        pady=4 if small else 7,
        cursor="hand2",
        highlightthickness=0,
        takefocus=True,
    )
    b.bind("<Enter>", lambda _e: b.config(bg=hover) if b["state"] == "normal" else None)
    b.bind("<Leave>", lambda _e: b.config(bg=bg))
    return b


def box(parent, **kw):
    return tk.Frame(parent, bg=kw.pop("bg", PAPER), bd=0, **kw)


def subwindow(root, title, width, height):
    d = tk.Toplevel(root, bg=PAPER)
    d.title(title)
    d.transient(root)
    d.geometry(
        f"{width}x{height}+{max(0, root.winfo_rootx() + (root.winfo_width() - width) // 2)}+{max(0, root.winfo_rooty() + (root.winfo_height() - height) // 2)}"
    )
    d.grab_set()
    d.bind("<Escape>", lambda e: d.destroy())
    return d


class InvoiceApp:
    def __init__(self, root):
        self.root = root
        root.title("Bill  ·  发票工作台")
        icon = Path(__file__).with_name("bill.ico")
        if icon.exists():
            root.iconbitmap(default=str(icon))
        root.configure(bg=BG)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(1520, sw - 52), min(950, sh - 105)
        root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        root.minsize(min(1060, sw - 30), min(680, sh - 65))
        self.records = []
        self.paths = []
        self.active = None
        self.page = 0
        self.filter = "全部"
        self.template = None
        self.batch_id = None
        self.q = queue.Queue()
        self.stop = threading.Event()
        self.busy = None
        self.processor = BatchProcessor()
        self.history = None
        self.pref = HOME / "preferences.json"
        try:
            prefs = json.loads(self.pref.read_text(encoding="utf8"))
        except (OSError, ValueError):
            prefs = {}
        self.remember = tk.BooleanVar(value=bool(prefs.get("history", True)))
        self.last_folder = Path(prefs.get("output", str(Path.home() / "Documents")))
        self.search = tk.StringVar()
        self.vars = {k: tk.StringVar() for k, _ in FIELDS}
        self._styles()
        self._layout()
        self._show(None)
        self._refresh()
        self.search.trace_add("write", lambda *_: self._filter(self.filter))
        root.bind("<F8>", lambda e: self.next_issue())
        root.bind("<Control-o>", lambda e: self.files())
        root.bind("<Control-s>", lambda e: self.export())
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self.unsaved = False
        self.dnd = False
        if hasattr(root, "drop_target_register"):
            from tkinterdnd2 import DND_FILES

            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", self.drop)
            self.dnd = True
        else:
            self.drop_text.config(text="请选择发票图片、PDF 或文件夹")
            self.empty_title.config(text="导入第一批发票")
        root.after(110, self.events)

    def _styles(self):
        s = ttk.Style(self.root)
        s.theme_use("clam")
        s.configure(".", font=(FONT, 10))
        s.configure(
            "Treeview",
            background=PAPER,
            fieldbackground=PAPER,
            foreground=INK,
            rowheight=32,
            borderwidth=0,
            relief="flat",
            font=(FONT, 10),
        )
        s.configure(
            "Treeview.Heading",
            background="#f2f6f9",
            foreground=MUTED,
            font=(FONT, 9, "bold"),
            relief="flat",
            borderwidth=0,
            padding=(6, 7),
        )
        s.map("Treeview", background=[("selected", "#bfebe4")], foreground=[("selected", "#064f49")])
        s.map("Treeview.Heading", background=[("active", "#e7eff5")])
        s.configure(
            "TEntry",
            padding=(7, 5),
            fieldbackground=PAPER,
            foreground=INK,
            bordercolor=LINE,
            lightcolor=PAPER,
            darkcolor=PAPER,
        )
        s.map("TEntry", bordercolor=[("focus", TEAL)])
        s.configure(
            "Horizontal.TProgressbar",
            background=TEAL,
            troughcolor="#dde8ee",
            borderwidth=0,
            lightcolor=TEAL,
            darkcolor=TEAL,
        )
        s.configure("TScrollbar", arrowsize=13, background="#c9d6de", troughcolor="#f4f7fa", borderwidth=0)

    def _layout(self):
        self.top = top = box(self.root, padx=21, pady=11)
        top.pack(fill="x")
        mark = tk.Canvas(top, width=38, height=38, bg=TEAL, highlightthickness=0)
        mark.pack(side="left", padx=(0, 10))
        mark.create_polygon(10, 7, 28, 7, 28, 31, 24, 28, 19, 32, 14, 28, 10, 31, fill=PAPER)
        for y, width in [(13, 11), (18, 7), (23, 11)]:
            mark.create_line(13, y, 13 + width, y, fill=TEAL, width=2)
        label(top, "Bill", NAVY, 18, True).pack(side="left")
        label(top, "发票工作台", INK, 13, True).pack(side="left", padx=(9, 17))
        label(top, "●  本地识别", TEAL, 9, True, bg=MINT, padx=10, pady=4).pack(side="left")
        self.export_btn = btn(top, "导出 Excel", self.export, "main")
        self.export_btn.pack(side="right", padx=(10, 0))
        self.tpl_btn = btn(top, "Excel 模板", self.templates)
        self.tpl_btn.pack(side="right")
        btn(top, "识别历史", self.ledger).pack(side="right", padx=10)
        self.status = label(
            self.root, "就绪    ·    仅在你逐张确认后才会调用 AI 服务", MUTED, 9, bg=BG, anchor="w"
        )
        self.status.pack(side="bottom", fill="x", padx=21, pady=5)
        body = box(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=17, pady=(12, 0))
        bar = box(body, padx=14, pady=10)
        bar.pack(fill="x")
        btn(bar, "＋  选择文件", self.files, "sub").pack(side="left")
        btn(bar, "选择文件夹", self.folder).pack(side="left", padx=(8, 0))
        self.run_btn = btn(bar, "开始识别", self.start, "main")
        self.run_btn.pack(side="right")
        self.keep = tk.Checkbutton(
            bar,
            text="记录历史并查重",
            variable=self.remember,
            command=self.save_prefs,
            bg=PAPER,
            activebackground=PAPER,
            fg=MUTED,
            font=(FONT, 9),
            highlightthickness=0,
        )
        self.keep.pack(side="right", padx=14)
        self.drop_text = label(bar, "拖入文件或文件夹    ·    支持 PDF、JPG 和 PNG", MUTED, 10, anchor="w")
        self.drop_text.pack(side="left", padx=15, fill="x", expand=True)
        rail = box(body, height=5)
        rail.pack(fill="x")
        rail.pack_propagate(False)
        self.progress = ttk.Progressbar(rail, mode="determinate", maximum=1)
        self.progress.pack(fill="both", expand=True)
        summary = box(body, padx=14, pady=10)
        summary.pack(fill="x", pady=(10, 0))
        self.tabs = {}
        for name in STATES:
            chip = tk.Button(
                summary,
                relief="flat",
                bd=0,
                padx=11,
                pady=5,
                cursor="hand2",
                font=(FONT, 10, "bold"),
                command=lambda n=name: self._filter(n),
            )
            chip.pack(side="left", padx=(0, 6))
            self.tabs[name] = chip
        self.amounts = []
        for title in ["价税合计", "税额", "金额"]:
            f = box(summary)
            f.pack(side="right", padx=(11, 2))
            label(f, title, MUTED, 9).pack(side="left", padx=(0, 6))
            value = label(f, "0.00", TEAL if title == "价税合计" else NAVY, 11, True)
            value.pack(side="left")
            self.amounts.insert(0, value)
        label(summary, "仅统计成功记录  /  元", MUTED, 9).pack(side="right")
        self.split = split = tk.PanedWindow(
            body,
            orient="vertical",
            bg=BG,
            bd=0,
            relief="flat",
            sashwidth=9,
            sashrelief="flat",
            showhandle=False,
        )
        split.pack(fill="both", expand=True)
        table = box(split, padx=12, pady=5)
        split.add(table, minsize=143, stretch="always")
        tools = box(table)
        tools.pack(fill="x", pady=(0, 7))
        label(tools, "识别明细", NAVY, 11, True).pack(side="left", padx=(3, 15))
        self.count = label(tools, "", MUTED, 9)
        self.count.pack(side="left")
        btn(tools, "下一条异常  F8", self.next_issue, "sub", True).pack(side="right", padx=(10, 0))
        self.find = ttk.Entry(tools, textvariable=self.search, width=24, font=(FONT, 9))
        self.find.pack(side="right")
        label(tools, "搜索票号 / 销售方 / 文件  ", MUTED, 9).pack(side="right")
        block = box(table)
        block.pack(fill="both", expand=True)
        cols = [
            "序号",
            "状态",
            "发票号码",
            "销售方名称",
            "金额",
            "税额",
            "价税合计",
            "源文件",
            "页码",
            "校验结果",
        ]
        self.tree = t = ttk.Treeview(block, columns=cols, show="headings", selectmode="browse", height=6)
        for i, (c, size) in enumerate(zip(cols, [50, 74, 183, 205, 98, 90, 109, 171, 68, 280])):
            t.heading(c, text=c, anchor="e" if i in (4, 5, 6) else "w")
            t.column(
                c, width=size, minwidth=42, stretch=i in (3, 7, 9), anchor="e" if i in (4, 5, 6) else "w"
            )
        for k, (color, bg) in STATES.items():
            t.tag_configure(k, foreground=color, background=PAPER if k == "成功" else bg)
        for orient in ("vertical", "horizontal"):
            vertical = orient == "vertical"
            scroll = ttk.Scrollbar(block, orient=orient, command=t.yview if vertical else t.xview)
            scroll.grid(
                row=0 if vertical else 1, column=1 if vertical else 0, sticky="ns" if vertical else "ew"
            )
            t.configure(**{("yscrollcommand" if vertical else "xscrollcommand"): scroll.set})
        t.grid(row=0, column=0, sticky="nsew")
        block.columnconfigure(0, weight=1)
        block.rowconfigure(0, weight=1)
        t.bind("<<TreeviewSelect>>", self.selected)
        t.bind("<Double-1>", lambda e: self.entries["invoice_number"].focus_set())
        self.empty = empty = box(block, bg="#f6fafb", highlightbackground="#cde3e3", highlightthickness=1)
        inner = box(empty, bg="#f6fafb")
        inner.place(relx=0.5, rely=0.50, anchor="center")
        self.empty_title = label(inner, "将发票拖到这里", NAVY, 15, True)
        self.empty_title.pack(pady=(0, 7))
        self.empty_hint = label(inner, "支持多文件、多页 PDF 和子文件夹，原件保留在本机", MUTED, 10)
        self.empty_hint.pack()
        bottom = box(split)
        split.add(
            bottom, minsize=252, stretch="never", height=310 if self.root.winfo_screenheight() >= 960 else 270
        )
        self._review(bottom)

        def size_on_map(event):
            if event.widget is split:
                split.unbind("<Map>")
                self.root.after(
                    350,
                    lambda: split.sash_place(
                        0,
                        0,
                        max(145, split.winfo_height() - min(340, max(262, int(split.winfo_height() * 0.46)))),
                    ),
                )

        split.bind("<Map>", size_on_map)

    def _review(self, bottom):
        bottom.columnconfigure(0, weight=11, uniform="halves")
        bottom.columnconfigure(1, weight=10, uniform="halves")
        bottom.rowconfigure(0, weight=1)
        left = box(bottom, padx=12, pady=10)
        left.grid(row=0, column=0, sticky="nsew")
        bar = box(left)
        bar.pack(fill="x", pady=(0, 7))
        label(bar, "票面预览", NAVY, 11, True).pack(side="left", padx=(0, 8))
        self.prev_btn = btn(bar, "‹", lambda: self.page_by(-1), "soft", True)
        self.prev_btn.pack(side="left")
        self.page_num = label(bar, "—", MUTED, 9)
        self.page_num.pack(side="left", padx=6)
        self.next_btn = btn(bar, "›", lambda: self.page_by(1), "soft", True)
        self.next_btn.pack(side="left")
        canvas = tk.Canvas(
            left, bg="#e8eef3", bd=0, highlightthickness=0, cursor="fleur", height=120, width=250
        )
        canvas.pack(fill="both", expand=True)
        self.preview = Preview(canvas)
        for text, action in (
            ("旋转", self.preview.rotate),
            ("适应", lambda: self.preview.zoom(0)),
            ("＋", lambda: self.preview.zoom(1.3)),
            ("－", lambda: self.preview.zoom(1 / 1.3)),
        ):
            btn(bar, text, action, "soft", True).pack(side="right", padx=(5, 0))
        right = box(bottom, padx=16, pady=10)
        right.grid(row=0, column=1, sticky="nsew")
        head = box(right)
        head.pack(fill="x")
        label(head, "字段复核", NAVY, 11, True).pack(side="left")
        self.badge = label(head, "", TEAL, 9, True, padx=9, pady=3)
        self.badge.pack(side="left", padx=10)
        self.raw_btn = btn(head, "查看原文", self.raw, "soft", True)
        self.raw_btn.pack(side="right")
        self.issue = label(right, "", MUTED, 9, anchor="w", justify="left")
        self.issue.pack(fill="x", pady=(6, 3))
        self.issue.bind("<Button-1>", lambda e: self.raw())
        fields = box(right)
        fields.pack(fill="x", pady=(0, 7))
        self.entries = {}
        for i in range(6):
            fields.columnconfigure(i, weight=1, uniform="f")
        for i, (key, title) in enumerate(FIELDS):
            f = box(fields)
            f.grid(
                row=0 if i < 2 else 1,
                column=i * 3 if i < 2 else (i - 2) * 2,
                columnspan=3 if i < 2 else 2,
                sticky="ew",
                padx=(0, 6),
                pady=3,
            )
            lbl = label(f, title, MUTED, 9, anchor="w")
            lbl.pack(fill="x", pady=(0, 2))
            ent = ttk.Entry(f, textvariable=self.vars[key], font=(FONT, 10), width=8)
            ent.pack(fill="x")
            ent.bind("<FocusIn>", lambda e, k=key: self.preview.focus(k))
            ent.bind(
                "<ButtonRelease-1>",
                lambda e, k=key: self.preview.focus(k) if self.preview.active != k else None,
            )
            lbl.bind("<Button-1>", lambda e, t=ent: t.focus_set())
            self.entries[key] = ent
        actions = box(right)
        actions.pack(fill="x", pady=1)
        self.save_btn = btn(actions, "保存修正", self.save, "main", True)
        self.save_btn.pack(side="right")
        self.restore_btn = btn(actions, "撤销输入", self.fill, "soft", True)
        self.restore_btn.pack(side="right", padx=7)
        self.cloud_btn = btn(actions, "AI 辅助复核", self.cloud, "sub", True)
        self.cloud_btn.pack(side="left")
        self.hint = label(actions, "点击字段定位原文", MUTED, 9)
        self.hint.pack(side="left", padx=8)

    def file_status(self, text):
        self.status.config(text=text)

    def confirm(self):
        if self.busy:
            self.file_status("请先等待当前任务完成。")
            return False
        if self.dirty() and not messagebox.askyesno(
            "未保存的输入", "放弃当前尚未保存的字段修改？", parent=self.root
        ):
            return False
        return True

    def files(self):
        if self.busy:
            return
        p = filedialog.askopenfilenames(
            parent=self.root, title="选择发票", filetypes=[("发票文件", "*.pdf *.jpg *.jpeg *.png")]
        )
        if p:
            self.pick(p)

    def folder(self):
        if self.busy:
            return
        p = filedialog.askdirectory(parent=self.root, title="选择发票文件夹")
        if p:
            self.pick([p])

    def drop(self, e):
        if not self.busy:
            self.pick(self.root.tk.splitlist(e.data))
        return "copy"

    def pick(self, items):
        paths = resolve_paths(items)
        if not paths:
            return messagebox.showinfo("没有可识别文件", "请选择 PDF、JPG 或 PNG 文件。", parent=self.root)
        self.paths = paths
        self.drop_text.config(
            text=f"已选 {len(paths)} 个文件   ·   {paths[0].name}" + (" 等" if len(paths) > 1 else ""),
            fg=NAVY,
        )
        self.file_status(
            "点击“开始识别”处理新选择。已显示的结果仍属于上一批。"
            if self.records
            else "已准备好，请点击“开始识别”。"
        )

    def start(self):
        if self.busy == "local":
            self.stop.set()
            self.run_btn.config(state="disabled")
            self.file_status("正在等待当前页完成，已完成的记录将保留。")
            return
        if not self.paths:
            return self.files()
        if not self.confirm():
            return
        if (
            self.records
            and self.unsaved
            and not messagebox.askyesno(
                "更换批次", "当前结果尚未导出，确认替换为新批次吗？", parent=self.root
            )
        ):
            return
        self.stop.clear()
        self.batch_id = uuid.uuid4().hex
        self.records = []
        self.active = None
        self.filter = "全部"
        self.search.set("")
        self.busy = "local"
        self.run_btn.config(text="取消识别")
        self.keep.config(state="disabled")
        self.progress.config(value=0, maximum=len(self.paths))
        self._refresh()
        self.file_status("准备本地识别，首次加载模型可能需要一些时间…")

        def work():
            return self.processor.process_paths(
                self.paths,
                cancel_event=self.stop,
                progress=lambda n, m, r: self.q.put(("progress", (n, m, r.original_filename))),
            )

        self.worker("local", work)

    def worker(self, tag, job):
        def run():
            try:
                self.q.put((tag, job()))
            except Exception as exc:
                self.q.put(("error", str(exc)))

        threading.Thread(target=run, daemon=True).start()

    def events(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "progress":
                    n, m, name = val
                    self.progress.config(value=n, maximum=m)
                    self.file_status(f"本地识别    {n} / {m}   ·   {name}")
                    continue
                self.busy = None
                self.keep.config(state="normal")
                self.run_btn.config(text="开始识别", state="normal")
                if kind == "error":
                    self._refresh(self.active)
                    self.file_status("任务未完成，请检查错误信息。")
                    messagebox.showerror("操作未完成", val, parent=self.root)
                elif kind == "local":
                    self.records = val
                    self.unsaved = bool(val)
                    self.file_status(
                        ("已停止" if self.stop.is_set() else "本地处理完成")
                        + f"   ·   {len(val)} 条记录    ·    统计已排除待复核和失败记录"
                    )
                    self.recheck()
                elif kind == "cloud":
                    r, fields = val
                    if r in self.records:
                        names = [*FIELDS, ("invoice_code", "发票代码"), ("invoice_date", "开票日期")]
                        summary = "\n".join(
                            f"{title}    {getattr(r, k) if getattr(r, k) is not None else '未识别'}   →   {str(fields.get(k))[:64] if fields.get(k) is not None else '未返回'}"
                            for k, title in names
                        )
                        if not messagebox.askyesno(
                            "对比 AI 建议",
                            summary + "\n\n是否采用本次建议？空值不覆盖原值，冲突标为待复核。",
                            parent=self.root,
                            default="no",
                        ):
                            r.cloud_used = True
                            self.unsaved = True
                            self.file_status("未采用 AI 建议，保留当前结果。")
                            self._refresh(r)
                            continue
                        apply_cloud_result(r, fields)
                        self.unsaved = True
                        self.file_status("AI 返回已校验，冲突字段需人工核对。")
                        self.recheck(r)
                elif kind == "export":
                    self.unsaved = False
                    self.file_status(f"已保存至  {val}")
                    self._refresh(self.active)
                    messagebox.showinfo(
                        "导出完成", f"共 {len(self.records)} 条记录，已保存至\n{val}", parent=self.root
                    )
        except queue.Empty:
            pass
        finally:
            self.root.after(110, self.events)

    def history_store(self):
        if self.history is None:
            self.history = History(HOME / "history.sqlite3")
        return self.history

    def recheck(self, r=None):
        mark_duplicates(self.records)
        if self.remember.get() and self.records:
            try:
                self.history_store().update(self.batch_id, self.records)
            except Exception as exc:
                for item in self.records:
                    if item.status == "成功":
                        item.status = "待复核"
                        item.validation_result = ["历史查重未完成"]
                messagebox.showwarning("历史不可用", f"跨批次查重未完成。\n{exc}", parent=self.root)
        self._refresh(r)

    def _filter(self, name):
        if self.busy:
            return
        if self.dirty():
            self.file_status("请先保存修正或撤销输入，再切换筛选。")
            return
        self.filter = name
        self._refresh(self.active)

    def _refresh(self, prefer=None):
        self.active = None
        for n, b in self.tabs.items():
            color, base = STATES[n]
            on = n == self.filter
            count = len(self.records) if n == "全部" else sum(r.status == n for r in self.records)
            b.config(
                text=f"{n}  {count}",
                fg="white" if on else color,
                bg=color if on else base,
                activebackground=color,
                activeforeground=PAPER,
            )
        for lab, num in zip(self.amounts, totals(self.records)):
            lab.config(text=money(num))
        self.tree.delete(*self.tree.get_children())
        q = self.search.get().strip().casefold()
        self.visible = {}
        for r in self.records:
            if self.filter not in ("全部", r.status):
                continue
            if (
                q
                and q
                not in " ".join([r.invoice_number or "", r.seller_name or "", r.original_filename]).casefold()
            ):
                continue
            self.visible[str(r.index)] = r
            self.tree.insert(
                "",
                "end",
                iid=str(r.index),
                tags=(r.status,),
                values=(
                    f" {r.index}",
                    "● " + r.status,
                    r.invoice_number or "—",
                    r.seller_name or "—",
                    money(r.amount),
                    money(r.tax),
                    money(r.total),
                    r.original_filename,
                    ",".join(map(str, r.source_pages)) or "—",
                    self.issue_text(r),
                ),
            )
        self.count.config(text=f"{len(self.visible)} / {len(self.records)} 条")
        if self.visible:
            self.empty.place_forget()
            chosen = self.visible.get(str(prefer.index)) if prefer else None
            chosen = chosen or next(iter(self.visible.values()))
            self.tree.selection_set(str(chosen.index))
            self.tree.see(str(chosen.index))
            self._show(chosen)
        else:
            self._show(None)
            self.empty_title.config(
                text=(
                    "没有匹配的记录"
                    if self.records
                    else "正在本地处理…"
                    if self.busy
                    else "将发票拖到这里"
                    if getattr(self, "dnd", True)
                    else "导入第一批发票"
                )
            )
            self.empty_hint.config(
                text="切换状态或清空搜索条件"
                if self.records
                else "支持多文件、多页 PDF 和子文件夹，原件保留在本机"
            )
            self.empty.place(x=0, y=0, relwidth=1, relheight=1)
        self.export_btn.config(state="normal" if self.records and not self.busy else "disabled")
        self.run_btn.config(state="disabled" if self.busy and self.busy != "local" else "normal")

    def next_issue(self):
        if not self.confirm():
            return
        self.fill()
        order = [r for r in self.records if r.status != "成功"]
        if not order:
            self.file_status("没有待复核或失败记录。")
            return
        index = self.active.index if self.active else 0
        target = next((r for r in order if r.index > index), order[0])
        self.filter = "全部"
        self.search.set("")
        self._refresh(target)

    def selected(self, _e):
        ids = self.tree.selection()
        if not ids:
            return
        r = self.visible.get(ids[0])
        if r is None or self.active is r:
            return
        if self.busy in ("cloud", "export") or self.dirty() and not self.confirm():
            if self.active:
                self.tree.selection_set(str(self.active.index))
            return
        self._show(r)

    def _show(self, r):
        self.active = r
        self.page = 0
        self.pages = (r.source_pages or [r.source_page or 1]) if r else [1]
        self.fill()
        self.page_by(0)
        self.badge.config(
            text=r.status if r else "尚未选择",
            fg=STATES[r.status][0] if r else MUTED,
            bg=STATES[r.status][1] if r else BG,
        )
        self.controls()

    @staticmethod
    def issue_text(r):
        if r.conflicts and not r.edited:
            return "多页金额冲突，请逐页复核"
        if "FileDataError" in r.error or "Failed to open file" in r.error:
            return "PDF 损坏或无法打开，请检查原文件"
        return "；".join(r.validation_result)

    def controls(self):
        ok = self.active is not None and self.busy is None
        for b in (self.save_btn, self.restore_btn, *self.entries.values()):
            b.config(state="normal" if ok else "disabled")
        self.raw_btn.config(state="normal" if self.active else "disabled")
        self.cloud_btn.config(
            state="normal"
            if ok and cloud_fallback_needed(self.active) and not self.active.conflicts
            else "disabled"
        )

    def page_by(self, step):
        self.page = max(0, min(len(self.pages) - 1, self.page + step))
        num = self.pages[self.page]
        r = self.active
        self.page_num.config(text=f"第 {num} 页" if r and r.source_pages else "图片" if r else "—")
        self.prev_btn.config(state="normal" if self.page else "disabled")
        self.next_btn.config(state="normal" if self.page < len(self.pages) - 1 else "disabled")
        self.preview.load(r, num)
        text = "点击列表查看票面，点击字段定位原文"
        if r:
            text = self.issue_text(r)
            if r.conflicts and not r.edited:
                v = r.page_values.get(num, {})
                text = f"多页冲突   第 {num} 页   金额 {v.get('amount')}   税额 {v.get('tax')}   合计 {v.get('total')}"
            elif r.edited and r.status == "成功":
                text = "人工已修正  ·  原始识别值已保留"
        self.issue.config(text=text, fg=STATES[r.status][0] if r else MUTED, cursor="hand2" if r else "")

    def fill(self):
        for key, var in self.vars.items():
            v = getattr(self.active, key, None)
            var.set(money(v) if key in ("amount", "tax", "total") else v or "")
        self.before = {k: v.get() for k, v in self.vars.items()}

    def dirty(self):
        return bool(self.active and any(v.get() != self.before[k] for k, v in self.vars.items()))

    def save(self):
        r = self.active
        if not r or self.busy:
            return
        values = {k: v.get().strip() for k, v in self.vars.items()}
        number, issue = validate_invoice_number(values["invoice_number"])
        if issue:
            return messagebox.showerror("号码格式", issue, parent=self.root)
        values["invoice_number"] = number
        for k, title in FIELDS[2:]:
            amount = parse_decimal(values[k])
            if values[k] and amount is None:
                return messagebox.showerror(
                    "格式错误", f"{title}需要有效数字，最多两位小数。", parent=self.root
                )
            values[k] = amount
        if not self.dirty() and not r.cloud_used:
            return
        if r.error and not all(v is not None and v != "" for v in values.values()):
            return messagebox.showwarning(
                "字段待补充", "失败记录需补全五项字段后才能改为人工录入。", parent=self.root
            )
        if r.conflicts and not r.edited:
            if not all(values.get(k) is not None for k in r.conflicts):
                return messagebox.showwarning(
                    "多页冲突", "请核对各页，并填写所有冲突金额后再保存。", parent=self.root
                )
            if not messagebox.askyesno(
                "确认多页金额", "已逐页核对所有冲突值，确定采用当前填写的金额？", parent=self.root
            ):
                return
        for k, v in values.items():
            setattr(r, k, v)
        r.invoice_number_issue = ""
        r.edited = True
        r.error = ""
        r.recognition_source = "manual edit"
        validate_record(r)
        self.unsaved = True
        self.file_status("修正已保存，本批次已重新查重。请重新导出 Excel。")
        self.recheck(r)

    def raw(self):
        r = self.active
        if not r:
            return
        d = subwindow(self.root, "票面原文与修正记录", 770, 565)
        from tkinter.scrolledtext import ScrolledText

        t = ScrolledText(d, wrap="word", relief="flat", font=(FONT, 10), fg=INK, padx=16, pady=12)
        t.pack(fill="both", expand=True)
        t.insert("end", r.original_filename + "\n" + "；".join(r.validation_result) + "\n\n")
        for title, obj in [
            ("本地初次识别", r.original_extracted_fields),
            ("逐页记录", r.page_values),
            ("AI 返回", r.cloud_fields),
            ("当前字段", r.as_cloud_fields()),
        ]:
            if obj:
                t.insert("end", title + "\n" + json.dumps(obj, ensure_ascii=False, indent=2) + "\n\n")
        t.insert("end", "票面原文\n" + (r.raw_text or r.error))
        t.config(state="disabled")

    def cloud(self):
        r = self.active
        if self.busy or not r or r.conflicts or not cloud_fallback_needed(r):
            return
        if self.dirty():
            return messagebox.showinfo("尚未保存", "请先保存或撤销输入。", parent=self.root)
        cfg = VisionConfig.from_environment()
        if not cfg:
            return messagebox.showinfo(
                "AI 辅助复核",
                "尚未配置视觉服务。请在程序同目录的 .env 中配置 INVOICE_VISION_API_KEY、INVOICE_VISION_BASE_URL 和 INVOICE_VISION_MODEL。也支持 OPENCODE_GO_API_KEY。\n\n未上传文件，本地识别不受影响。",
                parent=self.root,
            )
        url = urlsplit(cfg.base_url)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            return messagebox.showerror("服务地址", "请配置有效的 HTTPS 视觉服务地址。", parent=self.root)
        page = self.pages[self.page] if r.source_pages else None
        if Path(r.file_path).suffix.lower() == ".pdf" and not page:
            return messagebox.showinfo("无法读取", "请先修复或解密该 PDF。", parent=self.root)
        msg = f"仅发送以下票面到 {url.hostname}\n模型  {cfg.model}\n\n{r.original_filename}" + (
            f"  ·  第 {page} 页" if page else ""
        )
        if not messagebox.askyesno(
            "确认发送单张票面",
            msg + "\n\n票面可能包含敏感信息。确定发送并复核吗？",
            default="no",
            parent=self.root,
        ):
            return
        self.busy = "cloud"
        self.controls()
        self.run_btn.config(state="disabled")
        self.export_btn.config(state="disabled")
        self.file_status("正在复核已确认的单张票面…")
        self.worker("cloud", lambda: (r, extract_with_vision(r.file_path, cfg, self.batch_id, page)))

    def templates(self):
        if self.busy:
            return
        d = subwindow(self.root, "Excel 导出模板", 590, 305)
        frame = box(d, padx=23, pady=18)
        frame.pack(fill="both", expand=True)
        label(frame, "Excel 导出模板", NAVY, 14, True).pack(anchor="w")
        label(
            frame,
            "默认导出明细、异常复核、统计和原文。选择自定义模板后，程序还会按首张表的列名填入数据。请使用空白 .xlsx 模板，前 40 行内需有“发票号码”和至少一个其他字段。",
            MUTED,
            10,
            wraplength=530,
            justify="left",
        ).pack(anchor="w", pady=10)
        label(
            frame,
            "支持列名    序号、发票号码、销售方、开票日期、金额、税额、价税合计、文件名、状态等。请预留足够空白行。",
            MUTED,
            10,
            wraplength=530,
            justify="left",
        ).pack(anchor="w")
        label(frame, self.template.name if self.template else "当前使用标准格式", TEAL, 10, True).pack(
            anchor="w", pady=13
        )

        def set_tpl(path):
            self.template = path
            self.tpl_btn.config(text="模板已选" if path else "Excel 模板")
            self.file_status(f"模板文件  {path}" if path else "已恢复标准导出格式。")
            d.destroy()

        def choose():
            p = filedialog.askopenfilename(parent=d, filetypes=[("Excel 空白模板", "*.xlsx")])
            if p:
                set_tpl(Path(p))

        def example():
            from .excel_export import example_template

            dest = filedialog.asksaveasfilename(
                parent=d,
                filetypes=[("Excel", "*.xlsx")],
                initialfile="Bill_费用台账模板.xlsx",
                defaultextension=".xlsx",
            )
            if dest:
                try:
                    with open(dest, "xb") as f:
                        example_template(f)
                    set_tpl(Path(dest))
                except FileExistsError:
                    messagebox.showinfo("文件已存在", "示例模板请使用新的文件名保存。", parent=d)
                except Exception as exc:
                    messagebox.showerror("保存失败", str(exc), parent=d)

        btn(frame, "另存示例模板", example, "sub").pack(side="left")
        btn(frame, "选择自定义模板", choose, "main").pack(side="right")
        btn(frame, "恢复标准格式", lambda: set_tpl(None)).pack(side="right", padx=10)

    def export(self):
        if self.busy or not self.records:
            return
        if self.dirty():
            return messagebox.showinfo("存在未保存输入", "请先保存修正或撤销输入。", parent=self.root)
        path = filedialog.asksaveasfilename(
            parent=self.root,
            defaultextension=".xlsx",
            filetypes=[("Excel", "*.xlsx")],
            initialdir=str(self.last_folder if self.last_folder.is_dir() else Path.home()),
            initialfile="发票明细_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".xlsx",
            title=f"导出全部 {len(self.records)} 条记录",
            confirmoverwrite=False,
        )
        if not path:
            return
        dest = Path(path)
        if self.template and dest.resolve() == self.template.resolve():
            return messagebox.showerror("请另存", "不能覆盖原始模板。", parent=self.root)
        overwrite = dest.exists()
        if overwrite and not messagebox.askyesno(
            "文件已存在", f"确认覆盖以下文件吗？\n{dest}", default="no", parent=self.root
        ):
            return
        self.last_folder = dest.parent
        self.save_prefs()
        self.busy = "export"
        self.run_btn.config(state="disabled")
        self.export_btn.config(state="disabled")
        self.controls()
        self.file_status("正在写入工作簿，请稍候…")
        self.worker(
            "export", lambda: export_excel(self.records, dest, template=self.template, overwrite=overwrite)
        )

    def save_prefs(self):
        try:
            HOME.mkdir(parents=True, exist_ok=True)
            self.pref.write_text(
                json.dumps({"history": self.remember.get(), "output": str(self.last_folder)}), encoding="utf8"
            )
        except OSError:
            self.file_status("偏好设置无法写入，仅本次生效。")

    def ledger(self):
        if self.busy:
            return
        try:
            store = self.history_store()
        except Exception as exc:
            return messagebox.showerror("历史记录不可用", str(exc), parent=self.root)
        d = subwindow(self.root, "识别历史  ·  本机", min(1100, self.root.winfo_width()), 560)
        bar = box(d, padx=15, pady=14)
        bar.pack(fill="x")
        label(bar, "识别历史", NAVY, 14, True).pack(side="left")
        query = tk.StringVar()
        ttk.Entry(bar, textvariable=query, width=36).pack(side="right")
        label(bar, "搜索日期、票号、销售方或文件   ", MUTED, 9).pack(side="right")
        foot = box(d, padx=15, pady=12)
        foot.pack(side="bottom", fill="x")
        label(foot, "仅保存本机字段与文件名，不保存票面图片。", MUTED, 9).pack(side="left")
        container = box(d)
        container.pack(fill="both", expand=True, padx=15)
        cols = [
            "保存时间",
            "发票号码",
            "销售方",
            "金额",
            "税额",
            "合计",
            "状态",
            "文件",
            "页码",
            "开票日期",
            "发票代码",
        ]
        t = ttk.Treeview(container, columns=cols, show="headings")
        for k, n in zip(cols, [165, 185, 195, 95, 90, 105, 80, 190, 56, 105, 125]):
            t.heading(k, text=k)
            t.column(k, width=n, stretch=False)
        sx = ttk.Scrollbar(container, orient="horizontal", command=t.xview)
        sy = ttk.Scrollbar(container, command=t.yview)
        t.config(xscrollcommand=sx.set, yscrollcommand=sy.set)
        sx.pack(side="bottom", fill="x")
        sy.pack(side="right", fill="y")
        t.pack(fill="both", expand=True)
        offset = 0

        def refresh(delta=0):
            nonlocal offset
            offset = max(0, offset + delta) if delta else 0
            rows = store.search(query.get().strip(), offset)
            t.delete(*t.get_children())
            for row in rows[:200]:
                t.insert("", "end", values=tuple(x or "" for x in row))
            prev.config(state="normal" if offset else "disabled")
            nxt.config(state="normal" if len(rows) > 200 else "disabled")
            page.config(text=f"第 {offset // 200 + 1} 页")

        def clear():
            if messagebox.askyesno(
                "清除历史",
                "永久清空本机历史记录？此操作不会删除源文件或已导出的表格。",
                default="no",
                parent=d,
            ):
                store.clear()
                mark_duplicates(self.records)
                if not self.dirty():
                    self._refresh(self.active)
                refresh()

        btn(foot, "清除历史", clear, "red", True).pack(side="right", padx=14)
        nxt = btn(foot, "下一页", lambda: refresh(200), "soft", True)
        nxt.pack(side="right")
        page = label(foot, "", MUTED, 9)
        page.pack(side="right", padx=9)
        prev = btn(foot, "上一页", lambda: refresh(-200), "soft", True)
        prev.pack(side="right")
        query.trace_add("write", lambda *_: refresh())
        refresh()

    def quit(self):
        if self.busy == "export":
            self.file_status("正在导出，完成后即可关闭。")
            return
        if (self.busy or self.unsaved or self.dirty()) and not messagebox.askyesno(
            "退出工作台", "还有任务或未导出的结果，确认退出？", default="no", parent=self.root
        ):
            return
        self.stop.set()
        self.root.destroy()


def launch():
    try:
        from tkinterdnd2 import TkinterDnD

        root = TkinterDnD.Tk()
    except (ImportError, RuntimeError, tk.TclError):
        root = tk.Tk()
    root.bill_app = InvoiceApp(root)
    root.mainloop()
