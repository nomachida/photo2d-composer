#!/usr/bin/env python3
"""
Setup Composite Skill — skills/photo-character-composite/ をZIP化して
利用者自身の OpenAI アカウントへ Hosted Skill 登録するワンコマンドヘルパー。

使い方:
  1. .env に OPENAI_API_KEY を設定
  2. python tools/setup_composite_skill.py
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pipeline_runner import load_dotenv_simple

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / "skills" / "photo-character-composite"
ARCHIVE_PATH = REPO_ROOT / "output" / "photo-character-composite-skill.zip"


def build_zip():
    ARCHIVE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(ARCHIVE_PATH, "w", compression=ZIP_DEFLATED) as zf:
        for p in sorted(SKILL_DIR.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                rel = p.relative_to(SKILL_DIR.parent)
                zf.write(p, rel.as_posix())
    print(f"Built skill archive: {ARCHIVE_PATH}")


def main():
    load_dotenv_simple(REPO_ROOT)
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("Error: .env に OPENAI_API_KEY を設定してから実行してください。")

    build_zip()
    env = os.environ.copy()
    env["OPENAI_API_KEY"] = api_key
    cmd = [sys.executable, str(REPO_ROOT / "tools" / "photo_composite_api.py"), "register"]
    proc = subprocess.run(cmd, env=env)
    raise SystemExit(proc.returncode)


if __name__ == "__main__":
    main()
