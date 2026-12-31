from decimal import Decimal as D
from itertools import permutations
import pytest

from invoice_tool.models import InvoiceRecord, OCRLine
from invoice_tool.parser import parse_invoice
from invoice_tool.pdf_support import merge_pdf_continuation_pages
from invoice_tool.validation import validate_record, mark_duplicates


def row(idx=1, amount=100, number="00012345"):
    return validate_record(
        InvoiceRecord(
            idx,
            "sample.pdf",
            "sample.pdf",
            invoice_number=number,
            seller_name="甲方设备有限公司",
            amount=D(amount),
            tax=D(amount) * D(".13"),
            total=D(amount) * D("1.13"),
            source_page=idx,
            source_pages=[idx],
        )
    )


def box(text, x, y, w=150):
    return OCRLine(text, ((x, y), (x + w, y), (x + w, y + 12), (x, y + 12)), 0.99)


def test_inline_seller_not_buyer():
    doc = [
        box("购买方信息", 20, 20),
        box("名称：采购公司", 20, 60),
        box("销售方名称：甲方设备有限公司", 360, 60, 260),
        box("项目名称：零件", 20, 90),
    ]
    assert parse_invoice(doc, (700, 400)).seller_name == "甲方设备有限公司"


def test_no_buyer_fallback_and_split_seller():
    doc = [
        box("购买方信息", 20, 20),
        box("名称：采购公司", 20, 60),
        box("销售方信息", 380, 20),
        box("项目名称：零件", 20, 90),
    ]
    assert parse_invoice(doc, (700, 400)).seller_name is None
    assert (
        parse_invoice(
            doc + [box("名称：", 380, 60, 54), box("乙方有限公司", 440, 60)], (700, 400)
        ).seller_name
        == "乙方有限公司"
    )


@pytest.mark.parametrize("values", sorted(set(permutations([100, 200, 100]))))
def test_every_order_requires_review(values):
    records = merge_pdf_continuation_pages([row(i, a) for i, a in enumerate(values, 1)])
    assert len(records) == 1
    r = records[0]
    assert not any((r.amount, r.tax, r.total)) and r.status == "待复核"
    assert r.source_pages == [1, 2, 3]
    assert any("冲突" in x for x in r.validation_result)


def test_duplicate_is_reversible_without_clearing_other_issues():
    a, b = row(), row(2)
    a.tax = None
    validate_record(a)
    mark_duplicates([a, b])
    b.invoice_number = "11112222"
    validate_record(b)
    mark_duplicates([a, b])
    assert b.status == "成功" and a.validation_result == ["缺少税额"]
    a.tax = D(13)
    validate_record(a)
    mark_duplicates([a, b])
    assert all(x.status == "成功" for x in [a, b])


def test_history_recheck_and_clear(tmp_path):
    from invoice_tool.history import History

    db = History(tmp_path / "test.db")
    a, b = row(), row()
    db.update("1", [a])
    db.update("1", [a])
    assert a.status == "成功"
    db.update("2", [b])
    assert b.status == "待复核" and any("历史批次" in x for x in b.validation_result)
    b.invoice_number = "00224466"
    db.update("2", [b])
    assert b.status == "成功" and len(db.search("00012345")) == 1
    assert len(db.search()) == 2
    db.clear()
    assert not db.search()


def test_template_and_overwrite_protection(tmp_path):
    from invoice_tool.excel_export import export_excel
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font

    template = tmp_path / "template.xlsx"
    out = tmp_path / "export.xlsx"
    wb = Workbook()
    tab = wb.active
    tab.title = "发票明细"
    tab.append(["自定义台账"])
    tab.append(["销售方", "票号", "税额", "金额", "价税合计", "单独备注"])
    tab["A3"].font = Font(bold=True)
    tab["F3"] = "保留"
    wb.save(template)
    orig = template.read_bytes()
    a, b = row(), row(2, number="88889999")
    b.seller_name = "=1+2"
    export_excel([a, b], out, template=template)
    result = load_workbook(out)
    assert result.active["A3"].value == a.seller_name and result.active["B3"].value == "00012345"
    assert result.active["C3"].value == 13 and result.active["F3"].value == "保留"
    assert result.active["A4"].font.bold and result.active["A4"].data_type == "s"
    assert result["处理统计"]["B11"].value == 226
    result.close()
    prior = out.read_bytes()
    with pytest.raises(FileExistsError):
        export_excel([a], out)
    with pytest.raises(ValueError):
        export_excel([a], template, template=template, overwrite=True)
    tab["A3"] = "不可覆盖"
    wb.save(tmp_path / "unsafe.xlsx")
    with pytest.raises(ValueError):
        export_excel([b], out, template=tmp_path / "unsafe.xlsx", overwrite=True)
    assert template.read_bytes() == orig and out.read_bytes() == prior


def test_atomic_save_failure_keeps_existing(tmp_path, monkeypatch):
    import openpyxl
    from invoice_tool.excel_export import export_excel

    out = tmp_path / "a.xlsx"
    export_excel([row()], out)
    previous = out.read_bytes()

    def fail(*a, **k):
        raise OSError("磁盘写入失败")

    monkeypatch.setattr(openpyxl.Workbook, "save", fail)
    with pytest.raises(OSError):
        export_excel([row()], out, overwrite=True)
    assert previous == out.read_bytes()


def test_totals_ignore_outstanding():
    from invoice_tool.excel_export import totals

    a, b, c = row(), row(), row()
    b.status = "待复核"
    c.status = "失败"
    assert totals([a, b, c]) == (100, 13, 113)


def test_drop_file_and_directory_once(tmp_path):
    from invoice_tool.gui import resolve_paths

    file = tmp_path / "模拟 样张.PDF"
    file.touch()
    (tmp_path / "note.txt").touch()
    assert resolve_paths([file, tmp_path]) == [file.resolve()]


def test_locate_field_on_selected_page():
    from invoice_tool.preview import hit_lines

    r = row()
    r.raw_ocr = [
        {"text": v, "page_number": p, "box": [(0, 0), (22, 0), (22, 30), (0, 30)]}
        for p, v in [(1, "113.00"), (2, "226.00")]
    ]
    assert hit_lines(r, 1, "total")[0]["text"] == "113.00"
    assert not hit_lines(r, 2, "total")
    r.conflicts = ["total"]
    r.page_values = {2: {"total": "226.00"}}
    assert hit_lines(r, 2, "total")[0]["text"] == "226.00"


def test_unconfigured_custom_key_never_defaults_to_different_provider(tmp_path, monkeypatch):
    from invoice_tool import cloud

    monkeypatch.setattr(cloud, "LOCAL_ENV_PATH", tmp_path / ".env")
    monkeypatch.setenv("INVOICE_VISION_API_KEY", "test-only")
    monkeypatch.delenv("INVOICE_VISION_BASE_URL", raising=False)
    monkeypatch.delenv("INVOICE_VISION_MODEL", raising=False)
    assert cloud.VisionConfig.from_environment() is None
    monkeypatch.delenv("INVOICE_VISION_API_KEY")
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "test-only")
    monkeypatch.setenv("INVOICE_VISION_BASE_URL", "https://example.invalid")
    assert cloud.VisionConfig.from_environment() is None
