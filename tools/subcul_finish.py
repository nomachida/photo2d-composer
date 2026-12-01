#!/usr/bin/env python3
"""
Subcul Finish — 2Dキャラ＆実写合成 ポストプロセスツール（v1.0）

「くすみ低彩度トーン（赤系のみ保護）＋ 外周RGB色収差 ＋ フィルムグレイン ＋ マットリフト」
をクリーンな2D立ち絵・KV・実写合成画像へ再現性高く適用するツール。

使い方:
  1. CLI単発処理:
     python tools/subcul_finish.py --input raw.png --output fin.png --preset seed_lofi

  2. ブラウザで Before/After スライダーを見ながら調整:
     python tools/subcul_finish.py --serve --dir output/completed
"""

from __future__ import annotations

import argparse
import io
import json
import urllib.parse
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

PRESETS: dict[str, dict] = {
    "tachie_clean": {
        "label": "立ち絵・表情差分用（色統一＋赤保護＋極薄粒子）",
        "desaturate": 0.28,
        "red_protect": 0.85,
        "black_lift": 0.04,
        "contrast": 0.96,
        "cool_tint": 0.05,
        "chroma_shift": 0.0,
        "grain": 0.03,
        "soft_bloom": 0.0,
        "vignette": 0.0,
    },
    "subtle_analog": {
        "label": "SNS・サムネ用（視認性重視の軽いローファイ）",
        "desaturate": 0.38,
        "red_protect": 0.88,
        "black_lift": 0.06,
        "contrast": 0.94,
        "cool_tint": 0.08,
        "chroma_shift": 2.2,
        "grain": 0.07,
        "soft_bloom": 0.08,
        "vignette": 0.12,
    },
    "seed_lofi": {
        "label": "Seed再現・KV/自撮り用（くすみ＋強め粒子＋外周色収差）",
        "desaturate": 0.48,
        "red_protect": 0.92,
        "black_lift": 0.09,
        "contrast": 0.92,
        "cool_tint": 0.10,
        "chroma_shift": 4.5,
        "grain": 0.13,
        "soft_bloom": 0.14,
        "vignette": 0.22,
    },
}


def apply_subcul_finish(img: Image.Image, params: dict, seed: int = 42) -> Image.Image:
    """2Dイラスト・実写合成向けポストプロセスを適用（透過PNGのアルファも保持）。"""
    has_alpha = img.mode in ("RGBA", "LA")
    rgba = img.convert("RGBA")
    arr = np.asarray(rgba, dtype=np.float32) / 255.0
    rgb = arr[..., :3]
    alpha = arr[..., 3:4]
    h, w, _ = rgb.shape

    desat = float(params.get("desaturate", 0.35))
    red_protect = float(params.get("red_protect", 0.85))
    black_lift = float(params.get("black_lift", 0.06))
    contrast = float(params.get("contrast", 0.95))
    cool_tint = float(params.get("cool_tint", 0.06))
    chroma_shift = float(params.get("chroma_shift", 0.0))
    grain = float(params.get("grain", 0.05))
    soft_bloom = float(params.get("soft_bloom", 0.0))
    vignette = float(params.get("vignette", 0.0))

    # 1. 赤〜マゼンタ保護マスク（瞳・お札・リボン・血の赤だけ彩度を残す）
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    max_gb = np.maximum(g, b)
    redness = np.clip((r - max_gb) * 2.8, 0.0, 1.0)
    # 肌色（オレンジ寄り：gがbより十分高い）は過度に残さないよう抑制
    skin_guard = np.clip((g - b) * 2.5, 0.0, 1.0)
    crimson_mask = np.clip(redness * (1.0 - 0.55 * skin_guard), 0.0, 1.0)[..., None]

    # 2. くすみ低彩度グレーディング（赤保護付き）
    luma = (0.299 * r + 0.587 * g + 0.114 * b)[..., None]
    eff_desat = desat * (1.0 - red_protect * crimson_mask)
    rgb = rgb * (1.0 - eff_desat) + luma * eff_desat

    # 3. 寒色くすみティント（青灰〜わずかな暗緑寄り）
    if cool_tint > 0:
        tint = np.array([-0.04, 0.01, 0.05], dtype=np.float32) * cool_tint
        rgb = np.clip(rgb + tint * (1.0 - 0.7 * crimson_mask), 0.0, 1.0)

    # 4. マットブラックリフト & ソフトコントラスト
    rgb = (rgb - 0.5) * contrast + 0.5
    rgb = rgb * (1.0 - black_lift) + black_lift
    rgb = np.clip(rgb, 0.0, 1.0)

    # 5. 微細ソフトブルーム（デジタル線の硬さをわずかに馴染ませる）
    if soft_bloom > 0:
        pil_tmp = Image.fromarray((rgb * 255).astype(np.uint8), "RGB")
        blurred = np.asarray(pil_tmp.filter(ImageFilter.GaussianBlur(radius=max(1.2, min(h, w) * 0.004))), dtype=np.float32) / 255.0
        rgb = np.clip(rgb * (1.0 - soft_bloom * 0.55) + blurred * (soft_bloom * 0.55), 0.0, 1.0)

    # 6. 外周方向へ強まる放射状RGB色収差（中心の顔はシャープに保つ）
    if chroma_shift > 0.05:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        cx, cy = (w - 1) * 0.5, (h - 1) * 0.5
        dx = (xx - cx) / max(cx, 1.0)
        dy = (yy - cy) / max(cy, 1.0)
        dist2 = np.clip(dx * dx + dy * dy, 0.0, 2.0)
        # ピクセル単位シフト量（画面サイズに比例させつつ chroma_shift で制御）
        scale = chroma_shift * (max(h, w) / 1000.0)
        rx = np.clip(np.round(xx + dx * dist2 * scale).astype(np.int32), 0, w - 1)
        ry = np.clip(np.round(yy + dy * dist2 * scale).astype(np.int32), 0, h - 1)
        bx = np.clip(np.round(xx - dx * dist2 * scale).astype(np.int32), 0, w - 1)
        by = np.clip(np.round(yy - dy * dist2 * scale).astype(np.int32), 0, h - 1)
        out_r = rgb[ry, rx, 0]
        out_g = rgb[..., 1]
        out_b = rgb[by, bx, 2]
        rgb = np.stack([out_r, out_g, out_b], axis=-1)

    # 7. ビネット（周辺減光）
    if vignette > 0:
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        nx = (xx - w * 0.5) / max(w * 0.5, 1.0)
        ny = (yy - h * 0.5) / max(h * 0.5, 1.0)
        v = 1.0 - vignette * np.clip((nx * nx + ny * ny) * 0.65, 0.0, 1.0)
        rgb = np.clip(rgb * v[..., None], 0.0, 1.0)

    # 8. アナログ・フィルムグレイン（輝度粒子＋微細カラー粒子）
    if grain > 0:
        rng = np.random.default_rng(seed)
        mono_noise = rng.normal(0.0, grain * 0.55, size=(h, w, 1)).astype(np.float32)
        color_noise = rng.normal(0.0, grain * 0.22, size=(h, w, 3)).astype(np.float32)
        # 透過部分にはノイズを乗せない
        rgb = np.clip(rgb + (mono_noise + color_noise) * alpha, 0.0, 1.0)

    out_u8 = (rgb * 255.0 + 0.5).astype(np.uint8)
    if has_alpha:
        a_u8 = (alpha * 255.0 + 0.5).astype(np.uint8)
        return Image.fromarray(np.concatenate([out_u8, a_u8], axis=-1), "RGBA")
    return Image.fromarray(out_u8, "RGB")


HTML_UI = r"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Subcul Finish — ポストプロセス仕上げツール</title>
<style>
  :root { --bg:#101216; --panel:#191c24; --border:#2d3240; --text:#eceef4; --muted:#9198ad; --accent:#e0566b; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Hiragino Sans",sans-serif; background:var(--bg); color:var(--text); height:100vh; display:flex; flex-direction:column; overflow:hidden; }
  header { padding:10px 18px; background:var(--panel); border-bottom:1px solid var(--border); display:flex; align-items:center; justify-content:space-between; gap:12px; }
  .brand { font-weight:700; font-size:15px; }
  .brand span { color:var(--muted); font-size:12px; font-weight:400; margin-left:8px; }
  select, button { background:#232734; color:var(--text); border:1px solid var(--border); border-radius:8px; padding:6px 10px; font-size:12px; cursor:pointer; }
  button.primary { background:var(--accent); border-color:var(--accent); color:#fff; font-weight:600; }
  main { flex:1; display:grid; grid-template-columns:1fr 340px; min-height:0; }
  .preview { position:relative; display:flex; align-items:center; justify-content:center; padding:16px; background:#0a0b0e; overflow:hidden; }
  .compare-wrap { position:relative; max-width:100%; max-height:calc(100vh - 90px); user-select:none; }
  .compare-wrap img { display:block; max-width:100%; max-height:calc(100vh - 96px); object-fit:contain; border-radius:8px; }
  .img-before-clip { position:absolute; inset:0; overflow:hidden; border-right:2px solid #fff; width:50%; }
  .img-before-clip img { max-width:none; height:100%; width:auto; }
  .slider-ctrl { position:absolute; bottom:14px; left:50%; transform:translateX(-50%); background:rgba(16,18,22,0.84); border:1px solid var(--border); padding:6px 14px; border-radius:999px; display:flex; align-items:center; gap:10px; font-size:12px; }
  aside { background:var(--panel); border-left:1px solid var(--border); padding:16px; overflow-y:auto; display:flex; flex-direction:column; gap:12px; }
  .preset-row { display:flex; flex-direction:column; gap:6px; }
  .ctrl { display:flex; flex-direction:column; gap:3px; font-size:12px; }
  .ctrl-head { display:flex; justify-content:space-between; color:var(--muted); }
  .ctrl-head b { color:var(--text); }
  input[type=range] { width:100%; accent-color:var(--accent); }
  .msg { font-size:11px; color:var(--muted); min-height:16px; }
</style>
</head>
<body>
<header>
  <div class="brand">Subcul Finish <span>ポストプロセス検証</span></div>
  <div style="display:flex; gap:8px; align-items:center;">
    <select id="fileSelect"></select>
    <button class="primary" onclick="exportImage()">仕上げ画像を保存</button>
  </div>
</header>
<main>
  <section class="preview">
    <div class="compare-wrap" id="compareWrap">
      <img id="imgAfter" src="" alt="after" />
      <div class="img-before-clip" id="beforeClip">
        <img id="imgBefore" src="" alt="before" />
      </div>
    </div>
    <div class="slider-ctrl">
      <span>Before</span>
      <input type="range" id="splitRange" min="0" max="100" value="45" style="width:160px" />
      <span>After</span>
    </div>
  </section>
  <aside>
    <div class="preset-row">
      <div style="font-size:11px;color:var(--muted);text-transform:uppercase;">プリセット</div>
      <button onclick="applyPreset('tachie_clean')">立ち絵・差分用 (tachie_clean)</button>
      <button onclick="applyPreset('subtle_analog')">SNS・サムネ用 (subtle_analog)</button>
      <button onclick="applyPreset('seed_lofi')">Seed再現・KV用 (seed_lofi)</button>
    </div>
    <div id="sliders"></div>
    <div class="msg" id="statusMsg">スライダーを動かすとリアルタイム更新します</div>
  </aside>
</main>
<script>
const PARAMS_META = [
  ["desaturate", "くすみ低彩度", 0, 0.85, 0.02],
  ["red_protect", "暗赤アクセント保護", 0, 1.0, 0.02],
  ["black_lift", "マット黒リフト", 0, 0.2, 0.01],
  ["contrast", "コントラスト", 0.75, 1.15, 0.01],
  ["cool_tint", "寒色くすみティント", 0, 0.3, 0.01],
  ["chroma_shift", "外周RGB色収差", 0, 10.0, 0.2],
  ["grain", "フィルムグレイン粒子", 0, 0.25, 0.01],
  ["soft_bloom", "微細ソフト滲み", 0, 0.35, 0.01],
  ["vignette", "周辺減光 (ビネット)", 0, 0.5, 0.02]
];
let presets = {};
let params = {};
let timer = null;

function buildSliders() {
  const wrap = document.getElementById("sliders");
  PARAMS_META.forEach(([key, label, min, max, step]) => {
    const div = document.createElement("div");
    div.className = "ctrl";
    div.innerHTML = `<div class="ctrl-head"><span>${label}</span><b id="val_${key}">0</b></div>
      <input type="range" id="rng_${key}" min="${min}" max="${max}" step="${step}" value="0" />`;
    wrap.appendChild(div);
    div.querySelector("input").addEventListener("input", (e) => {
      params[key] = parseFloat(e.target.value);
      document.getElementById("val_" + key).textContent = params[key].toFixed(2);
      scheduleRender();
    });
  });
}

function syncSliders() {
  PARAMS_META.forEach(([key]) => {
    const v = params[key] ?? 0;
    document.getElementById("rng_" + key).value = v;
    document.getElementById("val_" + key).textContent = Number(v).toFixed(2);
  });
}

function applyPreset(name) {
  params = { ...presets[name] };
  syncSliders();
  scheduleRender(true);
}

function scheduleRender(immediate=false) {
  clearTimeout(timer);
  timer = setTimeout(renderPreview, immediate ? 10 : 120);
}

async function renderPreview() {
  const fname = document.getElementById("fileSelect").value;
  if (!fname) return;
  document.getElementById("statusMsg").textContent = "処理中...";
  document.getElementById("imgBefore").src = "/raw/" + encodeURIComponent(fname);
  const res = await fetch("/api/render", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ file: fname, params })
  });
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const after = document.getElementById("imgAfter");
  after.onload = () => {
    const b = document.getElementById("imgBefore");
    b.style.width = after.clientWidth + "px";
    b.style.height = after.clientHeight + "px";
  };
  after.src = url;
  document.getElementById("statusMsg").textContent = "プレビュー更新済み";
}

async function exportImage() {
  const fname = document.getElementById("fileSelect").value;
  if (!fname) return;
  const res = await fetch("/api/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ file: fname, params })
  });
  const data = await res.json();
  document.getElementById("statusMsg").textContent = "保存完了: " + data.saved;
}

document.getElementById("splitRange").addEventListener("input", (e) => {
  document.getElementById("beforeClip").style.width = e.target.value + "%";
});
document.getElementById("fileSelect").addEventListener("change", () => renderPreview());

async function init() {
  buildSliders();
  const res = await fetch("/api/init");
  const data = await res.json();
  presets = data.presets;
  const sel = document.getElementById("fileSelect");
  data.files.forEach(f => {
    const opt = document.createElement("option");
    opt.value = f; opt.textContent = f;
    sel.appendChild(opt);
  });
  applyPreset("seed_lofi");
}
init();
</script>
</body>
</html>
"""


def run_server(img_dir: Path, port: int, open_browser: bool):
    img_dir = img_dir.resolve()
    files = sorted([p.name for p in img_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS])

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                body = HTML_UI.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/init":
                body = json.dumps({"files": files, "presets": PRESETS}, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path.startswith("/raw/"):
                fname = urllib.parse.unquote(parsed.path[5:])
                fpath = (img_dir / fname).resolve()
                if fpath.parent != img_dir or not fpath.is_file():
                    self.send_error(404)
                    return
                data = fpath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png" if fpath.suffix.lower() == ".png" else "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_error(404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            fname = req["file"]
            fpath = (img_dir / fname).resolve()
            if fpath.parent != img_dir or not fpath.is_file():
                self.send_error(404)
                return
            img = Image.open(fpath)
            out_img = apply_subcul_finish(img, req.get("params", {}))

            if self.path == "/api/render":
                buf = io.BytesIO()
                out_img.save(buf, format="PNG")
                data = buf.getvalue()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if self.path == "/api/export":
                out_dir = img_dir / "finished"
                out_dir.mkdir(exist_ok=True)
                out_path = out_dir / f"{fpath.stem}_subcul.png"
                out_img.save(out_path)
                body = json.dumps({"saved": str(out_path)}, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            self.send_error(404)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}"
    print(f"Subcul Finish UI running at {url} ({len(files)} files in {img_dir})")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description="Subcul Finish — ポストプロセスツール")
    parser.add_argument("--input", help="入力画像パス (CLIモード)")
    parser.add_argument("--output", help="出力画像パス (CLIモード)")
    parser.add_argument("--preset", default="seed_lofi", choices=list(PRESETS.keys()), help="プリセット名")
    parser.add_argument("--serve", action="store_true", help="Before/After比較Web UIを起動")
    parser.add_argument("--dir", default="output/completed", help="Web UI対象フォルダ")
    parser.add_argument("--port", type=int, default=8766, help="Web UIポート (default: 8766)")
    parser.add_argument("--no-browser", action="store_true", help="自動でブラウザを開かない")
    args = parser.parse_args()

    if args.serve:
        run_server(Path(args.dir), args.port, not args.no_browser)
        return

    if not args.input or not args.output:
        parser.error("CLIモードでは --input と --output を指定してください（UI起動は --serve）。")

    im = Image.open(args.input)
    out = apply_subcul_finish(im, PRESETS[args.preset])
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    out.save(args.output)
    print(f"Saved [{args.preset}]: {args.output}")


if __name__ == "__main__":
    main()
