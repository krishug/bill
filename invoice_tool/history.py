"""A per-user ledger of local recognition results. No images, OCR text or credentials."""

from __future__ import annotations
import sqlite3
from datetime import datetime
from pathlib import Path
from contextlib import contextmanager
from .validation import mark_duplicates


class History:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS results (
            batch TEXT, seq INTEGER, saved TEXT, number TEXT, code TEXT, issued TEXT,
            seller TEXT, amount TEXT, tax TEXT, total TEXT, status TEXT,
            filename TEXT, pages TEXT, digest TEXT, PRIMARY KEY (batch,seq));
            CREATE INDEX IF NOT EXISTS num ON results(number);
            CREATE INDEX IF NOT EXISTS image ON results(digest);
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=3)
        try:
            with db:
                yield db
        finally:
            db.close()

    def update(self, batch, records):
        mark_duplicates(records)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM results WHERE batch=?", (batch,))
            for r in records:
                if r.error or not (r.invoice_number or r.image_sha256):
                    continue
                previous = None
                for column, key in (("number", r.invoice_number), ("digest", r.image_sha256)):
                    if not key:
                        continue
                    previous = db.execute(
                        f"SELECT saved,filename,code,seller,issued FROM results WHERE {column}=? AND status!='失败' ORDER BY saved DESC LIMIT 1",
                        (key,),
                    ).fetchone()
                    if previous:
                        break
                if previous:
                    when, file, code, seller, date = previous
                    diff = any(
                        a and b and a != b
                        for a, b in [(code, r.invoice_code), (seller, r.seller_name), (date, r.invoice_date)]
                    )
                    reason = (
                        "相同图片" if column == "digest" else ("同号但辅助字段不同" if diff else "相同票号")
                    )
                    if r.validation_result == ["校验通过"]:
                        r.validation_result.clear()
                    r.validation_result.append(f"历史批次命中{reason} · {when} · {file}")
                    r.status = "待复核"
            db.executemany(
                "INSERT INTO results VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        batch,
                        r.index,
                        stamp,
                        r.invoice_number,
                        r.invoice_code,
                        r.invoice_date,
                        r.seller_name,
                        *[str(x) if x is not None else None for x in (r.amount, r.tax, r.total)],
                        r.status,
                        r.original_filename,
                        ",".join(map(str, r.source_pages)),
                        r.image_sha256,
                    )
                    for r in records
                ],
            )

    def search(self, text="", offset=0):
        with self.db() as db:
            return db.execute(
                """
              SELECT saved,number,seller,amount,tax,total,status,filename,pages,issued,code
              FROM results WHERE instr(coalesce(number,'')||' '||coalesce(seller,'')||' '||filename||' '||saved,?)>0
              ORDER BY saved DESC,batch,seq LIMIT 201 OFFSET ?""",
                (text, offset),
            ).fetchall()

    def clear(self):
        with self.db() as db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("DELETE FROM results")
