#!/usr/bin/env python3
"""
Photo Retouch v2.0 — 実写写真を「実写＋2Dキャラ系アート背景」へレタッチするツール

研究資料（docs/04_photo_retouch_research.md）に基づき、スマホ生写真の
「生活感・雑多な色・硬いデジタル白飛び・パンフォーカス」を数式処理で
シネマティック／サブカルアート背景へ変換する（高速・無料・100%再現可能）。

搭載処理:
  - 色相圧縮（雑多な生活カラーを抑え、赤・緑LED等のキー色だけ保護）
  - CineStill 800T 風ハレーション（明部への赤オレンジ滲み Screen加算）
  - Pro-Mist 風ハイライトブルーム
  - スプリットトーン（シャドウ青緑／ハイライト微暖）＋ S字コントラスト ＋ マット黒リフト
  - 選択的レンズボケ（手前中央をシャープに保ちつつ奥・外周を緩やかにボカす）

使い方:
  python tools/photo_retouch.py --input raw.jpg --output retouched.png --preset cinestill_night --aspect 4:5
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps

RETOUCH_PRESETS: dict[str, dict] = {
    "none": {
        "label": "レタッチなし（明るいフィルム写真そのまま・比率クロップのみ）",
        "desaturate": 0.0,
        "accent_protect": 0.0,
        "exposure": 1.0,
        "contrast": 1.0,
        "black_lift": 0.0,
        "shadow_tint": [0.0, 0.0, 0.0],
        "highlight_tint": [0.0, 0.0, 0.0],
        "halation_thresh": 1.0,
        "halation_strength": 0.0,
        "bloom_thresh": 1.0,
        "bloom_strength": 0.0,
        "dof_blur": 0.0,
        "vignette": 0.0,
        "grain": 0.0,
    },
    "cinestill_night": {
        "label": "★ CineStill夜フィルム（ハレーション＋色相圧縮）",
        "desaturate": 0.55,
        "accent_protect": 0.72,
        "exposure": 0.90,
        "contrast": 1.12,
        "black_lift": 0.035,
        "shadow_tint": [-0.045, 0.025, 0.045],
        "highlight_tint": [0.015, 0.008, -0.012],
        "halation_thresh": 0.70,
        "halation_strength": 0.48,
        "bloom_thresh": 0.66,
        "bloom_strength": 0.24,
        "dof_blur": 0.0,
        "vignette": 0.30,
        "grain": 0.018,
    },
    "slate_accent": {
        "label": "青灰グラフィック（生活カラー圧縮＋キー色残し）",
        "desaturate": 0.80,
        "accent_protect": 0.85,
        "exposure": 0.92,
        "contrast": 1.16,
        "black_lift": 0.03,
        "shadow_tint": [-0.025, 0.005, 0.030],
        "highlight_tint": [0.0, 0.0, 0.008],
        "halation_thresh": 0.76,
        "halation_strength": 0.22,
        "bloom_thresh": 0.68,
        "bloom_strength": 0.26,
        "dof_blur": 0.0,
        "vignette": 0.34,
        "grain": 0.015,
    },
    "cinematic_dof": {
        "label": "一眼レンズボケ＋CineStill（奥ボケ・手前シャープ）",
        "desaturate": 0.52,
        "accent_protect": 0.70,
        "exposure": 0.91,
        "contrast": 1.10,
        "black_lift": 0.04,
        "shadow_tint": [-0.04, 0.025, 0.04],
        "highlight_tint": [0.015, 0.01, -0.01],
        "halation_thresh": 0.68,
        "halation_strength": 0.45,
        "bloom_thresh": 0.64,
        "bloom_strength": 0.28,
        "dof_blur": 3.5,
        "vignette": 0.32,
        "grain": 0.018,
    },
    "overcast_liminal": {
        "label": "曇天・廃社リミナル（青灰ミスト＋マット黒）",
        "desaturate": 0.58,
        "accent_protect": 0.55,
        "exposure": 0.94,
        "contrast": 0.98,
        "black_lift": 0.065,
        "shadow_tint": [-0.03, 0.02, 0.04],
        "highlight_tint": [-0.01, 0.0, 0.02],
        "halation_thresh": 0.80,
        "halation_strength": 0.15,
        "bloom_thresh": 0.65,
        "bloom_strength": 0.28,
        "dof_blur": 0.0,
        "vignette": 0.24,
        "grain": 0.022,
    },
}

ASPECT_SIZES: dict[str, tuple[int, int]] = {
    "4:5": (960, 1200),
    "16:9": (1376, 768),
    "9:16": (768, 1365),
    "1:1": (1080, 1080),
}


def crop_to_aspect(img: Image.Image, aspect: str) -> Image.Image:
    """EXIF回転を補正した上で指定アスペクト比へ中央カバークロップする。"""
    im = ImageOps.exif_transpose(img).convert("RGB")
    if aspect == "original" or aspect not in ASPECT_SIZES:
        return im
    tw, th = ASPECT_SIZES[aspect]
    bw, bh = im.size
    ratio = max(tw / bw, th / bh)
    im = im.resize((int(bw * ratio + 0.5), int(bh * ratio + 0.5)), Image.LANCZOS)
    left = (im.width - tw) // 2
    top = (im.height - th) // 2
    return im.crop((left, top, left + tw, top + th))


def _screen_blend(base: np.ndarray, top: np.ndarray) -> np.ndarray:
    return np.clip(1.0 - (1.0 - base) * (1.0 - top), 0.0, 1.0)


def retouch_photo(img: Image.Image, preset_name: str = "cinestill_night", aspect: str = "4:5", seed: int = 42) -> Image.Image:
    """スマホ生写真を実写＋2Dキャラ合成向けのアートスタイルへレタッチする（v2.0）。"""
    if preset_name not in RETOUCH_PRESETS:
        preset_name = "cinestill_night"
    p = RETOUCH_PRESETS[preset_name]
    im = crop_to_aspect(img, aspect)
    rgb = np.asarray(im, dtype=np.float32) / 255.0
    h, w, _ = rgb.shape

    # 1. 選択的レンズボケ（奥＝上部・外周を緩やかにボカし、キャラ配置予定の手前中央はシャープに保つ）
    dof = float(p.get("dof_blur", 0.0))
    if dof > 0:
        blurred = np.asarray(im.filter(ImageFilter.GaussianBlur(radius=dof)), dtype=np.float32) / 255.0
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        # フォーカス中心：やや下寄り中央 (0.50, 0.65)
        fx = (xx - w * 0.50) / (w * 0.55)
        fy = (yy - h * 0.66) / (h * 0.45)
        blur_mask = np.clip((fx * fx + fy * fy - 0.35) * 0.85, 0.0, 1.0)[..., None]
        rgb = rgb * (1.0 - blur_mask) + blurred * blur_mask

    # 2. 露出 & S字寄りのコントラスト
    rgb = np.clip(rgb * float(p["exposure"]), 0.0, 1.0)
    rgb = np.clip((rgb - 0.5) * float(p["contrast"]) + 0.5, 0.0, 1.0)

    # 3. 色相圧縮（赤アクセント・緑/シアンLED光だけ保護し、生活感のある雑多な色を無彩色へ寄せる）
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    luma = (0.299 * r + 0.587 * g + 0.114 * b)[..., None]
    green_cyan_accent = np.clip((g - np.maximum(r, b * 0.85)) * 2.8, 0.0, 1.0)
    red_accent = np.clip((r - np.maximum(g, b)) * 2.4, 0.0, 1.0)
    accent_mask = np.clip(np.maximum(green_cyan_accent, red_accent), 0.0, 1.0)[..., None]

    desat = float(p["desaturate"])
    protect = float(p.get("accent_protect", 0.70))
    eff_desat = desat * (1.0 - protect * accent_mask)
    rgb = rgb * (1.0 - eff_desat) + luma * eff_desat

    # 4. スプリットトーン（シャドウ青緑 / ハイライト微暖）
    sh_mask = np.clip(1.0 - luma * 1.45, 0.0, 1.0)
    hi_mask = np.clip((luma - 0.52) * 1.8, 0.0, 1.0)
    sh_tint = np.array(p["shadow_tint"], dtype=np.float32)[None, None, :]
    hi_tint = np.array(p["highlight_tint"], dtype=np.float32)[None, None, :]
    rgb = np.clip(rgb + sh_mask * sh_tint + hi_mask * hi_tint, 0.0, 1.0)

    # 5. CineStill 800T ハレーション（明部のみ抽出し赤オレンジで大きくぼかしてScreen加算）
    hal_str = float(p.get("halation_strength", 0.0))
    if hal_str > 0:
        hal_th = float(p.get("halation_thresh", 0.70))
        cur_luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
        mask = np.clip((cur_luma - hal_th) / max(1.0 - hal_th, 0.05), 0.0, 1.0)
        rad = max(8.0, min(h, w) * 0.024)
        glow_pil = Image.fromarray((mask * 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(radius=rad))
        glow = (np.asarray(glow_pil, dtype=np.float32) / 255.0)[..., None]
        red_orange = np.array([1.0, 0.25, 0.07], dtype=np.float32)[None, None, :]
        rgb = _screen_blend(rgb, glow * red_orange * hal_str)

    # 6. Pro-Mist 風ソフトブルーム（発光体の柔らかい滲み）
    blm_str = float(p.get("bloom_strength", 0.0))
    if blm_str > 0:
        blm_th = float(p.get("bloom_thresh", 0.65))
        cur_luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
        mask = np.clip((cur_luma - blm_th) / max(1.0 - blm_th, 0.05), 0.0, 1.0)[..., None]
        rad = max(6.0, min(h, w) * 0.016)
        hi_pil = Image.fromarray((rgb * mask * 255).astype(np.uint8), "RGB").filter(ImageFilter.GaussianBlur(radius=rad))
        bloom = np.asarray(hi_pil, dtype=np.float32) / 255.0
        rgb = _screen_blend(rgb, bloom * blm_str)

    # 7. マット黒リフト
    lift = float(p["black_lift"])
    rgb = rgb * (1.0 - lift) + lift

    # 8. 周辺減光（ビネット）
    vig = float(p["vignette"])
    if vig > 0:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        nx = (xx - w * 0.5) / max(w * 0.5, 1.0)
        ny = (yy - h * 0.5) / max(h * 0.5, 1.0)
        v = 1.0 - vig * np.clip((nx * nx + ny * ny) * 0.65, 0.0, 1.0)
        rgb = np.clip(rgb * v[..., None], 0.0, 1.0)

    # 9. 極微細フィルム粒子（本粒子は合成後に全体へ乗せるため背景段階は控えめ）
    grain = float(p.get("grain", 0.0))
    if grain > 0:
        rng = np.random.default_rng(seed)
        noise = rng.normal(0.0, grain * 0.5, size=(h, w, 1)).astype(np.float32)
        rgb = np.clip(rgb + noise, 0.0, 1.0)

    return Image.fromarray(np.clip(rgb * 255.0 + 0.5, 0, 255).astype(np.uint8), "RGB")


def main():
    parser = argparse.ArgumentParser(description="Photo Retouch v2.0 — 実写＋2Dキャラ向け背景レタッチ")
    parser.add_argument("--input", required=True, help="元写真パス")
    parser.add_argument("--output", required=True, help="レタッチ済み出力パス")
    parser.add_argument("--preset", choices=list(RETOUCH_PRESETS.keys()), default="cinestill_night")
    parser.add_argument("--aspect", choices=["original", *ASPECT_SIZES.keys()], default="4:5")
    args = parser.parse_args()

    im = Image.open(args.input)
    out = retouch_photo(im, preset_name=args.preset, aspect=args.aspect)
    out_p = Path(args.output)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_p)
    print(f"Saved retouched [{args.preset}, {args.aspect}]: {out_p}")


if __name__ == "__main__":
    main()
