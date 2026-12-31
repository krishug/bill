"""Exercise the production processing stack offline on a known synthetic batch."""

import sys
from pathlib import Path
from time import perf_counter

source = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(source))
from invoice_tool.batch import BatchProcessor
from invoice_tool.excel_export import export_excel, example_template, totals
from invoice_tool.history import History
from openpyxl import load_workbook
from PIL import Image, ImageDraw
from tempfile import TemporaryDirectory


def icon():
    im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((5, 5, 250, 250), radius=53, fill="#00776e")
    d.polygon([(60, 44), (195, 44), (195, 211), (162, 193), (128, 215), (94, 193), (60, 211)], fill="#ffffff")
    for y, n in [(79, 85), (116, 55), (153, 85)]:
        d.rounded_rectangle((85, y, 85 + n, y + 12), radius=5, fill="#00776e")
    im.save(
        source / "invoice_tool/bill.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


if __name__ == "__main__":
    folder, out = map(Path, sys.argv[1:3])
    if not (source / "invoice_tool/bill.ico").exists():
        icon()
    template = out / "Bill_费用台账模板.xlsx"
    report = out / "Bill_2.0_模拟票据实测.xlsx"
    if template.exists() or report.exists():
        raise FileExistsError("请选择空白输出目录。")
    out.mkdir(parents=True, exist_ok=True)
    example_template(template)
    start = perf_counter()
    results = BatchProcessor().process_folder(folder)
    print("seconds", round(perf_counter() - start, 2), flush=True)
    for r in results:
        print(r.index, r.status, r.invoice_number, r.seller_name, r.total, r.validation_result)
    assert len(results) == 12
    assert [r.index for r in results if r.status == "待复核"] == [6, 7, 8, 10]
    assert [r.index for r in results if r.status == "失败"] == [12]
    assert results[9].total is None and results[10].seller_name == "星河模拟设备有限公司"
    assert totals(results) == (400, 52, 452)
    export_excel(results, report, template=template, overwrite=True)
    wb = load_workbook(report)
    assert wb["费用台账"]["C4"].value == "00001234567890123456"
    assert wb["费用台账"]["G13"].value is None
    assert wb["费用台账"]["D14"].value == "星河模拟设备有限公司"
    assert wb["处理统计"]["B11"].value == 452
    assert wb["异常复核"].max_row == 6
    print(wb.sheetnames, wb["费用台账"].auto_filter.ref)
    wb.close()
    with TemporaryDirectory() as tmp:
        history = History(Path(tmp) / "ledger.db")
        history.update("test", results)
        history.update("test2", results)
        assert not any(x.status == "成功" for x in results)
        print("History", len(history.search()), "entries, repeated batch flagged.")
    print("PASS")
