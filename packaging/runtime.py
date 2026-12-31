"""Build the offline x64 runtime from the dedicated bill venv, never from the project tree."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import sys

base = Path(sys.base_prefix)
packages = Path(sys.prefix) / "Lib" / "site-packages"
model = Path.home() / ".paddleocr"
out = Path(sys.argv[1])
assert sys.prefix != sys.base_prefix and sys.version_info[:2] == (3, 12)
assert (packages / "tkinterdnd2").is_dir()
skip = {"__pycache__", ".git", "idlelib", "ensurepip", "venv", "pip", "pytest", "_pytest", "pywin32_system32"}
with ZipFile(out, "w", compression=ZIP_DEFLATED, compresslevel=3) as z:

    def tree(path, root, inside="", is_python=False):
        for f in sorted(path.iterdir()):
            if f.name in skip or f.name.startswith(("pip-", "pytest-")) or f.is_symlink():
                continue
            if is_python and f.name in {"site-packages", "test", "tests"}:
                continue
            if f.is_dir():
                tree(f, root, inside, is_python)
            elif f.suffix.lower() not in (".pyc", ".pyo", ".pdb", ".log") and f.name not in (
                ".env",
                "direct_url.json",
            ):
                z.write(f, inside + f.relative_to(root).as_posix())

    for n in [
        "LICENSE.txt",
        "python.exe",
        "python3.dll",
        "python312.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
    ]:
        z.write(base / n, n)
    for d in ["Lib", "DLLs", "tcl"]:
        tree(base / d, base, is_python=True)
    tree(packages, packages, "Lib/site-packages/")
    for folder in [
        "rec/ch/ch_PP-OCRv4_rec_infer",
        "det/ch/ch_PP-OCRv4_det_infer",
        "cls/ch_ppocr_mobile_v2.0_cls_infer",
    ]:
        for name in ["inference.pdmodel", "inference.pdiparams", "inference.pdiparams.info"]:
            f = model / "whl" / folder / name
            assert f.stat().st_size > 0
            z.write(f, "models/" + f.relative_to(model).as_posix())
    print(len(z.filelist), "files", sum(x.file_size for x in z.filelist), "bytes unpacked")
print(out.stat().st_size, "packed")
