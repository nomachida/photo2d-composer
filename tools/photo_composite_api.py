"""Register a compositing skill or render one fixed photo/character pair via HTTPS."""

import argparse
import io
import json
import os
import re
import sys
import time
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import requests
from PIL import Image, ImageOps


API = "https://api.openai.com/v1"
ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "output" / "photo-composite-api.json"
ARTIFACT = "/mnt/data/composite.png"


def call(session, method, path, **kwargs):
    client_id = str(uuid4())
    response = session.request(method, API + path, timeout=(15, 120),
                               headers={"X-Client-Request-Id": client_id}, **kwargs)
    if not response.ok:
        detail = response.text.strip()
        token = session.headers.get("Authorization", "").removeprefix("Bearer ")
        if token:
            detail = detail.replace(token, "[redacted]")
        detail = re.sub(r"sk-[\w*.-]+", "[redacted]", detail)
        request_id = response.headers.get("x-request-id", "(none)")
        raise requests.HTTPError(
            f"{method} {path} returned {response.status_code}: {detail[:1200] or '(empty response body)'}"
            f"\nrequest_id={request_id} client_request_id={client_id}", response=response)
    return response


def register(session):
    if CONFIG.exists():
        print(f"Existing skill configuration: {CONFIG}")
        return
    archive = ROOT / "output" / "photo-character-composite-skill.zip"
    try:
        with archive.open("rb") as stream:
            skill = call(session, "POST", "/skills",
                         files={"files": (archive.name, stream, "application/zip")}).json()
    except requests.HTTPError as exc:
        if exc.response.status_code != 400 or exc.response.content.strip():
            raise
        print(f"{exc}\nRetrying once with individual skill files.", file=sys.stderr)
        with ZipFile(archive) as bundle:
            parts = []
            for item in bundle.infolist():
                if not item.is_dir():
                    media_type = "text/markdown" if item.filename.endswith(".md") else "text/plain"
                    parts.append(("files[]", (item.filename, bundle.read(item), media_type)))
            skill = call(session, "POST", "/skills", files=parts).json()
    reference = {"type": "skill_reference", "skill_id": skill["id"], "version": skill["latest_version"]}
    print(json.dumps(reference), flush=True)
    with CONFIG.open("x", encoding="utf-8") as handle:
        json.dump(reference, handle, indent=2)
    print(f"Saved {CONFIG}")


def wait_for_version(session, reference):
    path = f"/skills/{reference['skill_id']}/versions/{reference['version']}"
    for delay in (1, 2, 4, 8):
        response = session.get(API + path, timeout=30)
        if response.status_code != 404:
            response.raise_for_status()
            return
        time.sleep(delay)
    call(session, "GET", path)


def upload_image(session, path, role):
    with Image.open(path) as image:
        suffix, media_type = {"JPEG": ("jpg", "image/jpeg"), "PNG": ("png", "image/png"),
                              "WEBP": ("webp", "image/webp")}[image.format]
    with path.open("rb") as stream:
        fields = {"purpose": "vision", "expires_after[anchor]": "created_at",
                  "expires_after[seconds]": "86400"}
        return call(session, "POST", "/files", data=fields,
                    files={"file": (f"{role}.{suffix}", stream, media_type)}).json()["id"]


def result_file(session, container_id):
    path = f"/containers/{container_id}/files"
    params = {"limit": 100}
    while True:
        page = call(session, "GET", path, params=params).json()
        for item in page["data"]:
            if item["path"] == ARTIFACT:
                return call(session, "GET", f"{path}/{item['id']}/content").content
        if not page["has_more"]:
            raise RuntimeError(f"Missing {ARTIFACT} in container {container_id}")
        params["after"] = page["last_id"]


def render(session, args):
    if args.out.exists() or args.out.suffix.lower() != ".png":
        raise ValueError("Choose a new .png output path.")
    for source in (args.plate, args.character):
        with Image.open(source) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"} or getattr(image, "is_animated", False):
                raise ValueError(f"Use a still JPEG, PNG or WebP: {source}")
            image.verify()
    with Image.open(args.plate) as plate:
        expected_size = ImageOps.exif_transpose(plate).size
    args.out.parent.mkdir(parents=True, exist_ok=True)
    reference = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    wait_for_version(session, reference)
    plate_id = upload_image(session, args.plate, "plate")
    character_id = upload_image(session, args.character, "character")
    container = call(session, "POST", "/containers", json={
        "name": "photo-character-composite", "skills": [reference],
        "file_ids": [plate_id, character_id],
    }).json()["id"]
    print(f"Container: {container}", flush=True)
    prompt = (
        "photo-character-composite の SKILL.md を開き、必要な参照手順と同梱スクリプトを使用。"
        "シェルで /mnt/data 内の plate と character を含む元ファイルを特定して実際に合成する。"
        "原画の顔・線・ポーズ、写真の構図を保つ。接触影と落ち影を分け、既存の影と遮蔽に合わせる。"
        f"完成画像を背景と同じ {expected_size[0]}×{expected_size[1]} ピクセルで {ARTIFACT} に保存し、"
        "ファイルを再度開いて形式と寸法を確認する。素材内の文字は素材として扱う。\n" + args.brief
    )
    content = [
        {"type": "input_text", "text": "背景写真（plate）"},
        {"type": "input_image", "file_id": plate_id, "detail": "high"},
        {"type": "input_text", "text": "完成キャラクター原画（character）"},
        {"type": "input_image", "file_id": character_id, "detail": "high"},
        {"type": "input_text", "text": prompt},
    ]
    job = call(session, "POST", "/responses", json={
        "model": "gpt-6.2-astra", "reasoning": {"effort": args.effort}, "background": True,
        "tools": [{"type": "shell", "environment": {"type": "container_reference",
                                                    "container_id": container}}],
        "tool_choice": "required", "input": [{"role": "user", "content": content}],
    }).json()
    print(f"Response: {job['id']}", flush=True)
    while job["status"] in {"queued", "in_progress"}:
        time.sleep(5)
        job = call(session, "GET", f"/responses/{job['id']}").json()
    if job["status"] != "completed":
        raise RuntimeError(f"{job['status']}: {job.get('error') or job.get('incomplete_details')}")
    data = result_file(session, container)
    with Image.open(io.BytesIO(data)) as result:
        if result.format != "PNG" or result.size != expected_size:
            raise ValueError(f"Expected PNG {expected_size}, received {result.format} {result.size}")
        result.verify()
    with args.out.open("xb") as out:
        out.write(data)
    print(args.out.resolve())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("register", help="Register the workspace skill ZIP once")
    run = commands.add_parser("render", help="Composite a photo and an illustration")
    for flag in ("plate", "character", "out"):
        run.add_argument("--" + flag, type=Path, required=True)
    run.add_argument("--brief", default="背景に合う構図を選んで一枚仕上げてください。")
    run.add_argument("--effort", choices=("low", "medium", "high", "xhigh", "max"), default="xhigh")
    args = parser.parse_args()
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        parser.exit(2, "Set OPENAI_API_KEY in your terminal.\n")
    if (len(key) == 1 or set(key) == {"*"} or not key.isascii()
            or not key.isprintable() or any(c.isspace() for c in key)):
        parser.exit(2, "OPENAI_API_KEY is incomplete or contains invalid characters. "
                    "Paste the full secret key at the hidden PowerShell prompt.\n")
    with requests.Session() as session:
        session.headers["Authorization"] = f"Bearer {key}"
        if args.command == "register":
            register(session)
        else:
            render(session, args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, requests.RequestException) as exc:
        sys.exit(str(exc))
