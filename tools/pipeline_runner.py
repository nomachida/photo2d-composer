#!/usr/bin/env python3
"""
Pipeline Runner — Phase C 自動実行エンジン（Gemini 構図解析＆グリーンバック生成 ＋ GPT 実写合成）

外部SDK不要（Python標準ライブラリ + Pillow + numpy のみで REST API を直接呼び出し）。
.env に GEMINI_API_KEY / OPENAI_API_KEY を設定すると、UIボタンまたはCLIから
以下を自動実行できる:
  1. analyze_and_generate_character(job_dir)
     - retouched.png + pose_memo を Gemini に解析させ、カメラ角度・接点・光源・X/IGキャプション案を生成
     - 原液PixAI + 三面図の2枚同時参照でグリーンバック(#00FF00)キャラを自動生成
     - chromakey_cutout.py で自動透過（char_cutout.png）
  2. composite_with_gpt(job_dir)
     - retouched.png + char_cutout.png + 構図/接点/ライティング指示を OpenAI Images Edit API へ渡し
       実写合成画像（composed.png）を生成
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chromakey_cutout import chromakey_cutout
from social_poster import _encode_multipart, load_dotenv_simple
from subcul_finish import PRESETS as FINISH_PRESETS, apply_subcul_finish

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROFILE_PATH = REPO_ROOT / "illustrators" / "sample-character" / "profile.json"


def load_character_profile() -> dict:
    """CHARACTER_PROFILE 環境変数（またはデフォルト profile.json）からキャラ設定を読み込む。"""
    load_dotenv_simple(REPO_ROOT)
    rel = os.environ.get("CHARACTER_PROFILE", "").strip()
    prof_path = (REPO_ROOT / rel) if rel else DEFAULT_PROFILE_PATH
    if not prof_path.is_file():
        raise FileNotFoundError(
            f"キャラクター設定ファイルが見つかりません: {prof_path}\n"
            "illustrators/sample-character/profile.json を参考に作成してください。"
        )
    data = json.loads(prof_path.read_text(encoding="utf-8"))
    data["_style_ref_path"] = REPO_ROOT / data["style_ref"]
    data["_sheet_ref_path"] = REPO_ROOT / data["sheet_ref"]
    return data


def get_api_status() -> dict[str, bool]:
    load_dotenv_simple(REPO_ROOT)
    return {
        "gemini": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        "openai": bool(os.environ.get("OPENAI_API_KEY", "").strip()),
        "upload_post": bool(os.environ.get("UPLOAD_POST_API_KEY", "").strip()),
    }


def _img_to_b64(path: Path, max_side: int = 1280) -> tuple[str, str]:
    im = Image.open(path).convert("RGB")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii"), "image/png"


def _parse_json_lenient(raw_text: str) -> dict:
    """コードフェンスや末尾カンマが混ざったLLM JSON出力を安全にパースする。"""
    s = raw_text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end != -1 and end > start:
        s = s[start:end + 1]
    s = re.sub(r",\s*([}\]])", r"\1", s)
    return json.loads(s)


def _gemini_post(model: str, payload: dict, api_key: str, fallbacks: list[str] | None = None, timeout: int = 60) -> dict:
    """503時のみ自動リトライ＆フォールバック切替。Free Tier limit:0 (429) は即座にエラー返却。"""
    candidates = [model] + [m for m in (fallbacks or []) if m != model]
    last_err = None
    for cand in candidates:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{cand}:generateContent?key={api_key}"
        data = json.dumps(payload).encode("utf-8")
        for attempt in range(2):
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                err = e.read().decode("utf-8", errors="replace")
                if e.code == 429 and "limit: 0" in err:
                    raise RuntimeError(
                        f"[{cand}] Google AI Studio API の画像生成枠が Free Tier (limit: 0) です。\n"
                        "Google AI Pro サブスクとは別枠のため、AI Studio のプロジェクトに Google Cloud 請求先アカウント (Billing) を紐づけると利用可能になります。"
                    ) from e
                last_err = RuntimeError(f"Gemini API Error [{cand}] ({e.code}): {err}")
                if e.code in (500, 503):
                    time.sleep(2.0 * (attempt + 1))
                    continue
                raise last_err from e
            except Exception as e:
                last_err = RuntimeError(f"Gemini API Timeout/Error [{cand}]: {e}")
                break
    raise last_err or RuntimeError("Gemini API 呼び出しに失敗しました。")


def analyze_and_generate_character(job_dir: Path, shot_mode: str | None = None) -> dict:
    """Step 3: 写真構図解析 → グリーンバックキャラ生成 → クロマキー自動透過。"""
    load_dotenv_simple(REPO_ROOT)
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY が未設定です。.env に設定してください。")

    text_model = os.environ.get("GEMINI_TEXT_MODEL", "gemini-3.8-flash").strip()
    img_model = os.environ.get("GEMINI_IMAGE_MODEL", "gemini-nano-banana-2.1").strip()

    mf_path = job_dir / "manifest.json"
    manifest = json.loads(mf_path.read_text(encoding="utf-8"))
    if shot_mode in ("scene", "selfie"):
        manifest["shot_mode"] = shot_mode
    mode = manifest.get("shot_mode") or "scene"
    bg_path = job_dir / "retouched.png"
    pose_memo = manifest.get("pose_memo", "").strip() or (
        "カメラを至近距離で覗き込む自撮り顔アップ" if mode == "selfie" else "この写真の空間に自然に馴染むリラックスしたポーズ"
    )

    # 3-1. 写真の構図・接点・光源を解析し、ポーズ指示＆SNSキャプション案を作成
    bg_b64, bg_mime = _img_to_b64(bg_path, max_side=1024)
    mode_hint = (
        "SHOT MODE: SELFIE (smartphone front-camera close-up portrait). "
        "Force framing to 'close-up' (head, face, and shoulders ONLY, face large in frame, peering close into the camera lens). "
        "Ignore ground/bench seating; focus on natural selfie camera distance and ambient light from the photo.\n"
        if mode == "selfie"
        else "SHOT MODE: SCENE (third-person view placed naturally inside the environment). "
        "Analyze perspective, eye-level, and exact contact surfaces (ground, bench, railing, chair, wall).\n"
    )
    profile = load_character_profile()
    analysis_prompt = (
        f"You are an art director for {profile.get('project_context', 'an indie-game illustration project')}.\n"
        + mode_hint
        + f"Analyze the attached photo and the user's pose request: '{pose_memo}'.\n"
        "Return ONLY valid JSON with these keys:\n"
        "{\n"
        '  "framing": "one of: close-up, bust-up, knee-up, full-body (MUST follow the user pose request strictly! If user asks for face close-up / shoulders-up / 顔アップ / 肩上アップ, choose close-up or bust-up)",\n'
        '  "camera_angle": "exact camera angle, framing, and eye-level matching the photo and user request",\n'
        '  "contact_surface": "where the character sits/stands/leans in the photo (used later for compositing)",\n'
        '  "lighting_notes": "direction and color of ambient and key lights in the photo",\n'
        '  "pose_prompt_en": "detailed English description of ONLY the character body posture, limb positions, gaze, and framing (e.g., sitting posture on an invisible seat, leaning posture against an invisible railing). NEVER include any chair, bench, railing, fence, desk, wall, or background object in pose_prompt_en!",\n'
        '  "x_text_ja": "short moody Japanese X post under 80 chars, NO URLs, natural indie-game character vibe",\n'
        '  "ig_text_ja": "short Japanese Instagram caption with 4-5 relevant hashtags"\n'
        "}"
    )
    analysis_resp = _gemini_post(
        text_model,
        {
            "contents": [{
                "parts": [
                    {"text": analysis_prompt},
                    {"inline_data": {"mime_type": bg_mime, "data": bg_b64}},
                ]
            }],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": {
                    "type": "OBJECT",
                    "properties": {
                        "framing": {"type": "STRING"},
                        "camera_angle": {"type": "STRING"},
                        "contact_surface": {"type": "STRING"},
                        "lighting_notes": {"type": "STRING"},
                        "pose_prompt_en": {"type": "STRING"},
                        "x_text_ja": {"type": "STRING"},
                        "ig_text_ja": {"type": "STRING"},
                    },
                    "required": [
                        "framing",
                        "camera_angle",
                        "contact_surface",
                        "lighting_notes",
                        "pose_prompt_en",
                        "x_text_ja",
                        "ig_text_ja",
                    ],
                },
            },
        },
        api_key,
        fallbacks=["gemini-3.7-flash", "gemini-3.5-flash"],
    )
    raw_json_text = analysis_resp["candidates"][0]["content"]["parts"][0]["text"]
    scene_plan = _parse_json_lenient(raw_json_text)

    # 3-2. 原液 + 三面図の2枚同時参照でグリーンバック(#00FF00)キャラを生成
    style_ref_path = profile["_style_ref_path"]
    sheet_ref_path = profile["_sheet_ref_path"]
    if not style_ref_path.is_file() or not sheet_ref_path.is_file():
        raise FileNotFoundError(
            f"参照画像が見つかりません。\n"
            f"  style_ref: {style_ref_path}\n"
            f"  sheet_ref: {sheet_ref_path}\n"
            "profile.json に指定された2枚の参照画像を配置してください。"
        )
    style_b64, style_mime = _img_to_b64(style_ref_path, max_side=1024)
    sheet_b64, sheet_mime = _img_to_b64(sheet_ref_path, max_side=1280)

    # ユーザー指示または shot_mode からフレーミングを判定し、全身ハードコードの矛盾を防ぐ
    framing = "close-up" if mode == "selfie" else (scene_plan.get("framing") or "full-body").strip().lower()
    if mode != "selfie" and any(k in pose_memo for k in ("顔アップ", "肩上", "バストアップ", "胸上", "アップ", "自撮り", "close-up", "bust-up")):
        if framing not in ("close-up", "bust-up"):
            framing = "close-up" if any(k in pose_memo for k in ("顔アップ", "肩上", "close-up")) else "bust-up"

    style_dna = profile.get("style_dna", "exact sketchy ink linework and flat muted cel wash")
    if framing in ("close-up", "bust-up"):
        framing_header = (
            "Generate a 2:3 vertical TIGHT CLOSE-UP / BUST-UP portrait (HEAD, FACE, AND SHOULDERS ONLY, "
            "face large and prominent in the center of the frame; DO NOT zoom out to full body, DO NOT draw waist, skirt, legs, socks, or shoes!) "
            "on a FLAT PURE SOLID BRIGHT CHROMA-KEY GREEN BACKGROUND (#00FF00).\n"
        )
        outfit_desc = f"and Reference Image 2 for upper-body design consistency ({profile.get('outfit_upper', 'upper-body outfit from reference')}).\n"
    elif framing == "knee-up":
        framing_header = (
            "Generate a 2:3 vertical KNEE-UP / THIGH-UP single-character illustration (cropped around mid-thigh/knees; DO NOT draw shoes) "
            "on a FLAT PURE SOLID BRIGHT CHROMA-KEY GREEN BACKGROUND (#00FF00).\n"
        )
        outfit_desc = f"and Reference Image 2 for outfit consistency ({profile.get('outfit_knee', 'knee-up outfit from reference')}).\n"
    else:
        framing_header = (
            "Generate a 2:3 vertical single-character full-body illustration on a FLAT PURE SOLID BRIGHT CHROMA-KEY GREEN BACKGROUND (#00FF00).\n"
        )
        outfit_desc = f"and Reference Image 2 for full-body outfit consistency ({profile.get('outfit_full', 'full-body outfit from reference')}).\n"

    gen_prompt = (
        framing_header
        + f"Use Reference Image 1 as the PRIMARY style & lineart master ({style_dna}) "
        + outfit_desc
        + "CRITICAL CHROMA-KEY ISOLATION: 100% uniform pure #00FF00 green backdrop, ZERO green light spill on the character.\n"
        "STRICTLY FORBIDDEN OBJECTS: ZERO chairs, ZERO benches, ZERO railings, ZERO fences, ZERO desks, ZERO walls, ZERO floor, ZERO shadows, ZERO scenery. "
        "If the character is sitting or leaning, render ONLY her body in that sitting/leaning posture floating cleanly on the pure #00FF00 green screen as if the seat/railing is completely invisible (only small handheld props like a smartphone or tumbler are allowed if requested).\n"
        f"CAMERA ANGLE & FRAMING ({framing}): {scene_plan['camera_angle']}\n"
        f"CHARACTER POSTURE ONLY: {scene_plan['pose_prompt_en']}\n"
    )
    img_resp = _gemini_post(
        img_model,
        {
            "contents": [{
                "parts": [
                    {"text": gen_prompt},
                    {"inline_data": {"mime_type": style_mime, "data": style_b64}},
                    {"inline_data": {"mime_type": sheet_mime, "data": sheet_b64}},
                ]
            }],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        },
        api_key,
        fallbacks=["gemini-3.1-flash-image", "gemini-3-pro-image"],
    )

    img_bytes = None
    for part in img_resp["candidates"][0]["content"]["parts"]:
        inline = part.get("inlineData") or part.get("inline_data")
        if inline and inline.get("data"):
            img_bytes = base64.b64decode(inline["data"])
            break
    if not img_bytes:
        raise RuntimeError("Gemini画像生成レスポンスに画像が含まれていませんでした。")

    green_im = Image.open(io.BytesIO(img_bytes))
    green_im.save(job_dir / "char_green.png")

    # 3-3. クロマキー透過＋デスピル
    cutout = chromakey_cutout(green_im, key="green", low_thresh=0.08, high_thresh=0.34, despill=1.0)
    cutout.save(job_dir / "char_cutout.png")

    # 3-4. 今後の素材資産として output/poses へ自動アーカイブ（再生成しても消えない）
    poses_dir = REPO_ROOT / "output" / "poses"
    poses_dir.mkdir(parents=True, exist_ok=True)
    pose_ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    pose_archive_name = f"{job_dir.name}_{pose_ts}_cutout.png"
    cutout.save(poses_dir / pose_archive_name)

    # manifest 更新（キャプションが空なら自動案をセット）
    manifest["scene_plan"] = scene_plan
    manifest["char_file"] = "char_cutout.png"
    manifest["status"] = "char_generated"
    post = manifest.setdefault("post", {})
    if not post.get("x_text"):
        post["x_text"] = scene_plan.get("x_text_ja", "")
    if not post.get("ig_text"):
        post["ig_text"] = scene_plan.get("ig_text_ja", "")
    manifest["updated_at"] = datetime.now().isoformat(timespec="seconds")
    mf_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def generate_finish_variants(job_dir: Path) -> dict[str, str]:
    """composed.png から nofilter + 3種フィルターの全4バリエーションを一括生成する。"""
    comp_path = job_dir / "composed.png"
    if not comp_path.is_file():
        raise FileNotFoundError("合成済み画像（composed.png）がまだありません。")
    src_im = Image.open(comp_path)
    variants: dict[str, str] = {"nofilter": "finish_nofilter.png"}
    shutil.copy2(comp_path, job_dir / "finish_nofilter.png")
    for key in ("tachie_clean", "subtle_analog", "seed_lofi"):
        fname = f"finish_{key}.png"
        apply_subcul_finish(src_im, FINISH_PRESETS[key]).save(job_dir / fname)
        variants[key] = fname
    return variants


def composite_with_gpt(job_dir: Path) -> dict:
    """Step 4: 登録済み Hosted Skill (photo_composite_api.py / gpt-6.2-astra) で実写背景＋キャラを合成。"""
    load_dotenv_simple(REPO_ROOT)
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY が未設定です。.env に設定してください。")

    script_path = REPO_ROOT / "tools" / "photo_composite_api.py"
    config_path = REPO_ROOT / "output" / "photo-composite-api.json"
    if not script_path.is_file() or not config_path.is_file():
        raise FileNotFoundError(
            "photo_composite_api.py または output/photo-composite-api.json が見つかりません。"
        )

    mf_path = job_dir / "manifest.json"
    manifest = json.loads(mf_path.read_text(encoding="utf-8"))

    bg_path = job_dir / "retouched.png"
    char_name = manifest.get("char_file") or "char_cutout.png"
    char_path = job_dir / char_name
    if not char_path.is_file():
        raise FileNotFoundError("透過キャラ画像（char_cutout.png）がまだ生成されていません。先にStep 2を実行してください。")

    plan = manifest.get("scene_plan", {})
    pose_memo = manifest.get("pose_memo", "").strip()
    mode = manifest.get("shot_mode") or "scene"
    if mode == "selfie":
        brief_parts = [
            "【自撮り（スマホインカメ）構図】原画の絵柄・細い手描き線を100%保ち、画面下端から肩・顔が大きく前景に収まるスマホ自撮りとして合成してください。",
            "床やベンチへの接地・足元の落ち影は不要です。背景をわずかに浅い被写界深度で馴染ませ、背景の環境光・太陽光・リムライトだけを髪と肩の縁に自然に乗せてください。",
        ]
    else:
        brief_parts = ["原画の絵柄・細い手描き線を保ち、背景の光と接地（接触影＋落ち影・前後遮蔽）に合わせて自然に合成してください。"]
    if pose_memo:
        brief_parts.append(f"配置・ポーズ意図: {pose_memo}")
    if mode != "selfie" and plan.get("contact_surface"):
        brief_parts.append(f"接地面: {plan['contact_surface']}")
    if plan.get("lighting_notes"):
        brief_parts.append(f"光源・環境光: {plan['lighting_notes']}")
    brief = " / ".join(brief_parts)

    effort = os.environ.get("OPENAI_COMPOSITE_EFFORT", "high").strip() or "high"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_name = f"composed_{ts}.png"
    out_path = job_dir / out_name
    log_path = job_dir / "composite.log"

    env = os.environ.copy()
    env["OPENAI_API_KEY"] = api_key
    env["PYTHONUNBUFFERED"] = "1"

    manifest["status"] = "compositing"
    manifest["composite_error"] = ""
    manifest["composite_effort"] = effort
    manifest["updated_at"] = datetime.now().isoformat(timespec="seconds")
    mf_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    cmd = [
        sys.executable,
        "-u",
        str(script_path),
        "render",
        "--plate", str(bg_path),
        "--character", str(char_path),
        "--brief", brief,
        "--effort", effort,
        "--out", str(out_path),
    ]
    with log_path.open("w", encoding="utf-8") as logf:
        logf.write(f"[{datetime.now().isoformat(timespec='seconds')}] Start effort={effort}\n")
        logf.flush()
        proc = subprocess.run(cmd, env=env, stdout=logf, stderr=subprocess.STDOUT, timeout=1200)

    if proc.returncode != 0 or not out_path.is_file():
        err_detail = log_path.read_text(encoding="utf-8", errors="replace").strip()[-1200:]
        manifest["status"] = "composite_failed"
        manifest["composite_error"] = f"exit={proc.returncode}\n{err_detail}"
        manifest["updated_at"] = datetime.now().isoformat(timespec="seconds")
        mf_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        raise RuntimeError(f"photo_composite_api.py 実行エラー (code={proc.returncode}):\n{err_detail}")

    shutil.copy2(out_path, job_dir / "composed.png")
    variants = generate_finish_variants(job_dir)

    manifest["final_file"] = variants["nofilter"]
    manifest["selected_finish"] = "nofilter"
    manifest["finish_variants"] = variants
    manifest["status"] = "ready_for_review"
    manifest["composite_error"] = ""
    manifest["updated_at"] = datetime.now().isoformat(timespec="seconds")
    mf_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest
