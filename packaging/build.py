"""Run with bill's Python on 64-bit Windows. An existing runtime.zip can be reused."""

import hashlib, sys, subprocess, os
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

here = Path(__file__).resolve().parent
src = here.parent
out = Path(sys.argv[1]).resolve()
build = Path(sys.argv[2]).resolve()
build.mkdir(parents=True, exist_ok=True)
out.parent.mkdir(parents=True, exist_ok=True)
runtime = build / "runtime.zip"
if not runtime.exists():
    subprocess.run([sys.executable, "-I", here / "runtime.py", runtime], check=True)
with runtime.open("rb") as f:
    tag = hashlib.file_digest(f, "sha256").hexdigest()[:16]
print("Runtime:", tag, flush=True)
with ZipFile(build / "app.zip", "w", compression=ZIP_DEFLATED) as z:
    for path in [*(src / "invoice_tool").glob("*.py"), *(src / "invoice_tool").glob("*.ico")]:
        z.write(path, path.relative_to(src))
    z.writestr(
        "run_bill.py",
        "import os, sys\nsys.path.insert(0,os.path.dirname(__file__))\nfrom invoice_tool.gui import launch\nlaunch()\n",
    )
cs = build / "BillLauncher.cs"
cs.write_text(
    (here / "Launcher.cs").read_text(encoding="utf8").replace("RUNTIME_ID", tag), encoding="utf-8-sig"
)
compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
cmd = [
    compiler,
    "/nologo",
    "/target:winexe",
    "/platform:x64",
    "/optimize+",
    "/out:" + str(out),
    "/reference:System.IO.Compression.dll",
    "/reference:System.IO.Compression.FileSystem.dll",
    "/resource:runtime.zip,engine",
    "/resource:app.zip,application",
]
if (src / "invoice_tool/bill.ico").exists():
    cmd.append("/win32icon:" + str(src / "invoice_tool/bill.ico"))
subprocess.run(cmd + [cs], cwd=build, check=True)
print(out, out.stat().st_size, flush=True)
if "--prepare" in sys.argv:
    subprocess.run([out, "--prepare"], check=True)
