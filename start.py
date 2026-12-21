"""启动独立本地实例，自动创建 Python 环境。"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import venv


def main():
    parser = argparse.ArgumentParser(description="启动声屿本地实例")
    parser.add_argument("--mode", choices=("preview", "demo"), default="preview")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--check", action="store_true", help="运行自动化测试")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    os.chdir(root)
    if sys.version_info[:2] not in ((3, 11), (3, 12)):
        parser.error("请使用 Python 3.11 或 3.12")
    if not 1024 <= args.port <= 65535:
        parser.error("端口须在 1024–65535")
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        venv.create(root / ".venv", with_pip=True)

    # 本地预览始终使用独立数据库和会话密钥。
    env = {
        name: value for name, value in os.environ.items()
        if not name.startswith(("MUSIC_", "RAILWAY_")) and name not in ("PYTHONPATH", "PYTHONHOME")
    }
    env["MUSIC_APP_MODE"] = args.mode
    env["PYTHONUTF8"] = "1"
    requirements = root / "requirements.txt"
    stamp = root / ".venv" / "installed.txt"
    if not stamp.exists() or stamp.read_bytes() != requirements.read_bytes():
        subprocess.run([str(python), "-m", "pip", "install", "--only-binary=:all:",
                        "-r", str(requirements)], env=env, check=True)
        stamp.write_bytes(requirements.read_bytes())
    if args.check:
        command = ["-m", "unittest", "discover", "-s", "tests", "-q"]
    else:
        command = ["-m", "music_app", "--mode", args.mode, "--port", str(args.port)]
    return subprocess.call([str(python), "-X", "utf8", *command], env=env)


if __name__ == "__main__":
    raise SystemExit(main())