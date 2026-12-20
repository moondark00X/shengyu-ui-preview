"""本地 UI 预览。首次启动在项目目录建立独立虚拟环境。"""
import os
from pathlib import Path
import subprocess
import sys
import venv

os.chdir(Path(__file__).resolve().parent)
if sys.version_info < (3, 11):
    raise SystemExit("请使用 Python 3.11 或 3.12 启动")
exe = Path(".venv") / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if not exe.is_file():
    venv.create(".venv", with_pip=True)
stamp = Path(".venv/installed.txt")
required = Path("requirements.txt").read_bytes()
if not stamp.exists() or stamp.read_bytes() != required:
    subprocess.run([str(exe), "-m", "pip", "install", "-r", "requirements.txt"], check=True)
    stamp.write_bytes(required)
if "--check" in sys.argv:
    args = ["-m", "unittest", "discover", "-s", "tests", "-q"]
else:
    args = ["-m", "music_app", "--mode", "preview", *sys.argv[1:]]
raise SystemExit(subprocess.call([str(exe), "-X", "utf8", *args]))
