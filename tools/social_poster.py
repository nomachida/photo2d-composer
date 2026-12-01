#!/usr/bin/env python3
"""
Social Poster — Upload-Post API クライアント（X ＆ Instagram 自動投稿 / Phase C）

原則（Human-in-the-loop）:
  - manifest.json の status == "approved" でない限り絶対に投稿しない。
  - --dry-run 指定時はAPIへ送信せずリクエスト内容だけ検証出力する。

使い方:
  python tools/social_poster.py --job-dir jobs/20261201_141744 --dry-run
  python tools/social_poster.py --job-dir jobs/20261201_141744
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

UPLOAD_POST_PHOTOS_URL = "https://api.upload-post.com/api/upload_photos"


def load_dotenv_simple(repo_root: Path):
    """python-dotenv 不要の軽量 .env ローダー（.env の最新値を反映）。"""
    env_file = repo_root / ".env"
    if not env_file.is_file():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v:
            os.environ[k] = v


def _encode_multipart(fields: list[tuple[str, str]], files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = f"----VilBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")
    for field_name, filename, content, content_type in files:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
        chunks.append(content)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def post_job(job_dir: Path, platforms: list[str] | None = None, dry_run: bool = False) -> dict:
    """承認済みジョブを Upload-Post API 経由で X / Instagram へ投稿する。"""
    repo_root = Path(__file__).resolve().parent.parent
    load_dotenv_simple(repo_root)

    mf_path = job_dir / "manifest.json"
    if not mf_path.is_file():
        raise FileNotFoundError(f"manifest.json not found: {mf_path}")
    manifest = json.loads(mf_path.read_text(encoding="utf-8"))

    if manifest.get("status") != "approved" and not dry_run:
        raise RuntimeError(
            f"安全ガード: status が 'approved' ではありません（現在: {manifest.get('status')}）。"
            "1分検品UIで承認してから投稿してください。"
        )

    final_name = manifest.get("final_file")
    if not final_name or not (job_dir / final_name).is_file():
        raise FileNotFoundError("投稿対象の画像（composed.png / finished.png）が未登録です。")
    img_path = job_dir / final_name

    post_info = manifest.get("post", {})
    target_platforms = platforms or post_info.get("platforms") or ["x", "instagram"]
    x_text = (post_info.get("x_text") or "").strip()
    ig_text = (post_info.get("ig_text") or "").strip()
    title = x_text or ig_text or "New artwork"

    api_key = os.environ.get("UPLOAD_POST_API_KEY", "").strip()
    user_profile = os.environ.get("UPLOAD_POST_USER", "modern_subcul_ko").strip()

    fields: list[tuple[str, str]] = [
        ("user", user_profile),
        ("title", title),
    ]
    if x_text:
        fields.append(("x_title", x_text))
    if ig_text:
        fields.append(("instagram_title", ig_text))
    for p in target_platforms:
        fields.append(("platform[]", p))

    if dry_run:
        return {
            "dry_run": True,
            "endpoint": UPLOAD_POST_PHOTOS_URL,
            "image": str(img_path),
            "fields": fields,
            "api_key_configured": bool(api_key),
        }

    if not api_key:
        raise RuntimeError("UPLOAD_POST_API_KEY が未設定です。.env に設定してください。")

    ctype = mimetypes.guess_type(str(img_path))[0] or "image/png"
    body, content_type = _encode_multipart(fields, [("photos[]", img_path.name, img_path.read_bytes(), ctype)])
    req = urllib.request.Request(
        UPLOAD_POST_PHOTOS_URL,
        data=body,
        headers={
            "Authorization": f"Apikey {api_key}",
            "Content-Type": content_type,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Upload-Post API Error ({e.code}): {err_body}") from e

    manifest["status"] = "posted"
    manifest["posted_at"] = datetime.now().isoformat(timespec="seconds")
    manifest["post_response"] = resp_data
    mf_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return resp_data


def main():
    parser = argparse.ArgumentParser(description="Social Poster — X & Instagram 自動投稿 (Upload-Post API)")
    parser.add_argument("--job-dir", required=True, help="ジョブディレクトリパス (例: jobs/20261201_141744)")
    parser.add_argument("--dry-run", action="store_true", help="実際には投稿せずリクエスト内容を確認")
    args = parser.parse_args()
    res = post_job(Path(args.job_dir), dry_run=args.dry_run)
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
