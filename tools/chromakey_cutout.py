#!/usr/bin/env python3
"""
Chroma Key Cutout — G/B クロマキー高精度透過 ＆ デスピルツール（v1.0）

Nano Banana でグリーンバック (#00FF00) またはブルーバック (#0000FF) 出力した
キャラクター画像から、白衣装・淡い髪・極細の毛先や閉じたループ内部まで
1ピクセルも破綻させずに完全透過する。

仕組み（VFX標準の色差キー＋デスピル）:
  - Green key: green_excess = G - max(R, B)
    白・ペールピンク・グレー・暗赤では green_excess <= 0 のため物理的に穴が開かない。
  - 境界の半透明ピクセルに対してデスピル（G <= max(R, B) 補正）を掛け、
    暗い背景に乗せても緑/青の縁取りが出ない綺麗なRGBA PNGを出力する。

使い方:
  python tools/chromakey_cutout.py --input green_char.png --output cutout.png --key green
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter


def chromakey_cutout(
    img: Image.Image,
    key: str = "green",
    low_thresh: float = 0.08,
    high_thresh: float = 0.34,
    despill: float = 1.0,
    edge_soften: float = 0.35,
) -> Image.Image:
    """
    G/B クロマキー透過 + デスピル処理。
    - low_thresh : これ以下の色差は完全不透明（キャラ本体保護）
    - high_thresh: これ以上の色差は完全透明（背景）
    - despill    : 0.0〜1.0（エッジおよび全体に残るキー色の色かぶり除去強度）
    """
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]

    if key == "green":
        other_max = np.maximum(r, b)
        excess = g - other_max
    elif key == "blue":
        other_max = np.maximum(r, g)
        excess = b - other_max
    else:
        raise ValueError(f"Unsupported key color: {key} (use 'green' or 'blue')")

    # ソフトマット生成（0=透明, 1=不透明）
    span = max(high_thresh - low_thresh, 1e-4)
    alpha = 1.0 - np.clip((excess - low_thresh) / span, 0.0, 1.0)

    # 極小の孤立ノイズ（背景側のゴミ）を抑制しつつ毛先の細線は維持
    if edge_soften > 0:
        a_pil = Image.fromarray((alpha * 255.0 + 0.5).astype(np.uint8), "L")
        a_blur = np.asarray(a_pil.filter(ImageFilter.GaussianBlur(radius=edge_soften)), dtype=np.float32) / 255.0
        # 境界帯のみ微細に馴染ませる
        semi = (alpha > 0.01) & (alpha < 0.99)
        alpha = np.where(semi, 0.55 * alpha + 0.45 * a_blur, alpha)

    # デスピル（色かぶり除去）: キーチャンネルが他2チャンネルの最大値を超えた分を抑える
    out_r, out_g, out_b = r.copy(), g.copy(), b.copy()
    if despill > 0:
        if key == "green":
            # 背景色が混ざった毛先・縁の緑を除去し、自然な輝度バランスを保つ
            limit_g = np.minimum(g, other_max)
            spill = np.maximum(g - other_max, 0.0)
            out_g = g * (1.0 - despill) + limit_g * despill
            # 緑を抜いた分のわずかな輝度落ちをR/Bへ極少量戻す（暗くなりすぎ防止）
            out_r = np.clip(out_r + spill * 0.12 * despill * alpha, 0.0, 1.0)
            out_b = np.clip(out_b + spill * 0.12 * despill * alpha, 0.0, 1.0)
        else:
            limit_b = np.minimum(b, other_max)
            spill = np.maximum(b - other_max, 0.0)
            out_b = b * (1.0 - despill) + limit_b * despill
            out_r = np.clip(out_r + spill * 0.10 * despill * alpha, 0.0, 1.0)
            out_g = np.clip(out_g + spill * 0.10 * despill * alpha, 0.0, 1.0)

    # 完全透明領域のRGBを0にして縮小時の色滲みを防止
    fg_mask = (alpha > 0.005).astype(np.float32)
    out_rgb = np.stack([out_r * fg_mask, out_g * fg_mask, out_b * fg_mask], axis=-1)

    rgba = np.concatenate([
        np.clip(out_rgb * 255.0 + 0.5, 0, 255).astype(np.uint8),
        np.clip(alpha * 255.0 + 0.5, 0, 255).astype(np.uint8)[..., None],
    ], axis=-1)
    return Image.fromarray(rgba, "RGBA")


def main():
    parser = argparse.ArgumentParser(description="Chroma Key Cutout — G/B クロマキー透過＆デスピル")
    parser.add_argument("--input", required=True, help="入力画像パス（G/B単色背景）")
    parser.add_argument("--output", required=True, help="出力透過PNGパス")
    parser.add_argument("--key", choices=["green", "blue"], default="green", help="クロマキー背景色 (default: green)")
    parser.add_argument("--low", type=float, default=0.08, help="不透明保護しきい値 (default: 0.08)")
    parser.add_argument("--high", type=float, default=0.34, help="完全透明しきい値 (default: 0.34)")
    parser.add_argument("--despill", type=float, default=1.0, help="色かぶり除去強度 0.0〜1.0 (default: 1.0)")
    args = parser.parse_args()

    im = Image.open(args.input)
    out = chromakey_cutout(im, key=args.key, low_thresh=args.low, high_thresh=args.high, despill=args.despill)
    out_p = Path(args.output)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_p)
    print(f"Saved chromakey [{args.key}]: {out_p}")


if __name__ == "__main__":
    main()
