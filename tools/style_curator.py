#!/usr/bin/env python3
"""
Style Curator — 仮想イラストレーター Style DNA 抽出用の高速画像仕分けツール

使い方:
  python tools/style_curator.py --dir owner/ref --out owner/curation_result.json

特徴:
  - Python標準ライブラリのみで動作（追加インストール不要）
  - キーボード操作で高速仕分け:
      K / Right : Keep（画風採用）
      S         : Seed（核となる1枚に指定＋Keep）
      E / Up    : Effect（演出・加工・背景枠）
      R / Left  : Reject（これは違う → Negative Direction抽出用）
      Z / Back  : 1つ前に戻る
  - 仕分けのたびに JSON へ自動保存（途中再開OK）
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import threading
import urllib.parse
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Style Curator — Photo2D Composer</title>
<style>
  :root {
    --bg: #111216;
    --panel: #1a1c23;
    --panel-2: #222530;
    --border: #2e3240;
    --text: #eceef4;
    --muted: #9399ad;
    --keep: #2ecc71;
    --seed: #f5b041;
    --effect: #5dade2;
    --reject: #e74c3c;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Hiragino Sans", "Meiryo", sans-serif;
    background: var(--bg);
    color: var(--text);
    height: 100vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 18px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
    gap: 16px;
  }
  .brand { font-weight: 700; font-size: 15px; letter-spacing: 0.03em; }
  .brand span { color: var(--muted); font-weight: 400; font-size: 12px; margin-left: 8px; }
  .stats { display: flex; gap: 10px; align-items: center; font-size: 12px; flex-wrap: wrap; }
  .badge {
    padding: 4px 10px;
    border-radius: 999px;
    background: var(--panel-2);
    border: 1px solid var(--border);
    cursor: pointer;
    user-select: none;
  }
  .badge.active { outline: 2px solid #fff; }
  .b-seed { color: var(--seed); border-color: rgba(245,176,65,0.4); }
  .b-keep { color: var(--keep); border-color: rgba(46,204,113,0.4); }
  .b-effect { color: var(--effect); border-color: rgba(93,173,226,0.4); }
  .b-reject { color: var(--reject); border-color: rgba(231,76,60,0.4); }

  .progress-wrap { height: 4px; background: #20232c; width: 100%; }
  .progress-bar { height: 100%; background: linear-gradient(90deg, var(--seed), var(--keep)); width: 0%; transition: width 0.2s; }

  main {
    flex: 1;
    display: grid;
    grid-template-columns: 1fr 370px;
    min-height: 0;
  }
  .stage {
    position: relative;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 16px;
    min-height: 0;
    background: #0c0d10;
  }
  .stage.bg-light { background: #e8eaef; }
  .stage.bg-checker {
    background-image: linear-gradient(45deg, #252830 25%, transparent 25%),
      linear-gradient(-45deg, #252830 25%, transparent 25%),
      linear-gradient(45deg, transparent 75%, #252830 75%),
      linear-gradient(-45deg, transparent 75%, #252830 75%);
    background-size: 20px 20px;
    background-position: 0 0, 0 10px, 10px -10px, -10px 0px;
  }
  .stage-toolbar {
    position: absolute;
    top: 12px;
    left: 16px;
    right: 16px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    pointer-events: none;
  }
  .stage-toolbar > * { pointer-events: auto; }
  .pill {
    background: rgba(20,22,28,0.82);
    border: 1px solid var(--border);
    color: var(--text);
    padding: 5px 10px;
    border-radius: 8px;
    font-size: 12px;
    backdrop-filter: blur(6px);
  }
  .bg-switch button {
    background: rgba(20,22,28,0.82);
    border: 1px solid var(--border);
    color: var(--text);
    padding: 4px 8px;
    border-radius: 6px;
    font-size: 11px;
    cursor: pointer;
    margin-left: 4px;
  }
  .img-box {
    max-width: 100%;
    max-height: calc(100vh - 180px);
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .img-box img {
    max-width: 100%;
    max-height: calc(100vh - 190px);
    object-fit: contain;
    border-radius: 8px;
    box-shadow: 0 12px 36px rgba(0,0,0,0.45);
  }
  .status-stamp {
    position: absolute;
    bottom: 18px;
    left: 50%;
    transform: translateX(-50%);
    padding: 6px 16px;
    border-radius: 999px;
    font-weight: 700;
    font-size: 13px;
    letter-spacing: 0.06em;
    display: none;
  }

  aside {
    background: var(--panel);
    border-left: 1px solid var(--border);
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 14px;
    overflow-y: auto;
  }
  .section-title {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: var(--muted);
    margin-bottom: 6px;
  }
  .action-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .btn {
    border: 1px solid var(--border);
    background: var(--panel-2);
    color: var(--text);
    padding: 12px 10px;
    border-radius: 10px;
    cursor: pointer;
    font-weight: 600;
    font-size: 13px;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 3px;
    transition: transform 0.08s, border-color 0.15s, background 0.15s;
  }
  .btn:hover { transform: translateY(-1px); }
  .btn small { font-size: 11px; font-weight: 400; color: var(--muted); }
  .btn-seed { border-color: rgba(245,176,65,0.5); color: var(--seed); grid-column: span 2; }
  .btn-seed.selected { background: rgba(245,176,65,0.18); }
  .btn-keep { border-color: rgba(46,204,113,0.5); color: var(--keep); }
  .btn-keep.selected { background: rgba(46,204,113,0.18); }
  .btn-reject { border-color: rgba(231,76,60,0.5); color: var(--reject); }
  .btn-reject.selected { background: rgba(231,76,60,0.18); }
  .btn-effect { border-color: rgba(93,173,226,0.5); color: var(--effect); grid-column: span 2; }
  .btn-effect.selected { background: rgba(93,173,226,0.18); }

  .tags { display: flex; flex-wrap: wrap; gap: 6px; }
  .tag {
    font-size: 11px;
    padding: 5px 9px;
    border-radius: 999px;
    background: var(--panel-2);
    border: 1px solid var(--border);
    color: var(--muted);
    cursor: pointer;
    user-select: none;
  }
  .tag.active-pos { background: rgba(46,204,113,0.18); border-color: var(--keep); color: #d8f8e5; }
  .tag.active-neg { background: rgba(231,76,60,0.18); border-color: var(--reject); color: #fadbd8; }

  textarea {
    width: 100%;
    min-height: 66px;
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    color: var(--text);
    padding: 8px 10px;
    font-size: 12px;
    resize: vertical;
  }
  .nav-row { display: flex; gap: 8px; }
  .nav-row button {
    flex: 1;
    padding: 8px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--panel-2);
    color: var(--text);
    cursor: pointer;
    font-size: 12px;
  }
  .save-msg { font-size: 11px; color: var(--muted); text-align: right; min-height: 16px; }

  .filmstrip {
    height: 76px;
    background: var(--panel);
    border-top: 1px solid var(--border);
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 14px;
    overflow-x: auto;
  }
  .thumb {
    position: relative;
    width: 56px;
    height: 56px;
    flex: 0 0 56px;
    border-radius: 6px;
    overflow: hidden;
    border: 2px solid transparent;
    cursor: pointer;
    background: #0c0d10;
  }
  .thumb img { width: 100%; height: 100%; object-fit: cover; }
  .thumb.current { border-color: #fff; }
  .thumb .dot {
    position: absolute;
    top: 3px;
    right: 3px;
    width: 10px;
    height: 10px;
    border-radius: 50%;
  }
  .dot-seed { background: var(--seed); }
  .dot-keep { background: var(--keep); }
  .dot-effect { background: var(--effect); }
  .dot-reject { background: var(--reject); }
</style>
</head>
<body>
<header>
  <div class="brand">Style Curator <span id="dirLabel"></span></div>
  <div class="stats">
    <span class="badge" id="filterAll" onclick="setFilter('all')">All: <b id="cntAll">0</b></span>
    <span class="badge" id="filterUnset" onclick="setFilter('unset')">未分類: <b id="cntUnset">0</b></span>
    <span class="badge b-seed" id="filterSeed" onclick="setFilter('seed')">★ Seed: <b id="cntSeed">0</b></span>
    <span class="badge b-keep" id="filterKeep" onclick="setFilter('keep')">Keep: <b id="cntKeep">0</b></span>
    <span class="badge b-effect" id="filterEffect" onclick="setFilter('effect')">Effect: <b id="cntEffect">0</b></span>
    <span class="badge b-reject" id="filterReject" onclick="setFilter('reject')">Reject: <b id="cntReject">0</b></span>
  </div>
</header>
<div class="progress-wrap"><div class="progress-bar" id="progressBar"></div></div>

<main>
  <section class="stage" id="stage">
    <div class="stage-toolbar">
      <div class="pill" id="fileInfo">-</div>
      <div class="bg-switch">
        <button onclick="setBg('dark')">Dark</button>
        <button onclick="setBg('light')">Light</button>
        <button onclick="setBg('checker')">透過</button>
      </div>
    </div>
    <div class="img-box"><img id="mainImg" src="" alt="preview" /></div>
    <div class="status-stamp" id="statusStamp"></div>
  </section>

  <aside>
    <div>
      <div class="section-title">1. 判定（ショートカット対応）</div>
      <div class="action-grid">
        <button class="btn btn-seed" id="btnSeed" onclick="decide('seed')">
          ★ Seed（核になる1枚）
          <small>Key: S</small>
        </button>
        <button class="btn btn-keep" id="btnKeep" onclick="decide('keep')">
          Keep（画風採用）
          <small>Key: K / →</small>
        </button>
        <button class="btn btn-reject" id="btnReject" onclick="decide('reject')">
          Reject（これは違う）
          <small>Key: R / ←</small>
        </button>
        <button class="btn btn-effect" id="btnEffect" onclick="decide('effect')">
          Effect / Mood（加工・背景枠）
          <small>Key: E / ↑</small>
        </button>
      </div>
    </div>

    <div>
      <div class="section-title">2. 良い点タグ（Keep / Seed 用・任意）</div>
      <div class="tags" id="posTags"></div>
    </div>

    <div>
      <div class="section-title">3. 違和感タグ（Reject 用・任意）</div>
      <div class="tags" id="negTags"></div>
    </div>

    <div>
      <div class="section-title">4. 一言メモ（任意・自動保存）</div>
      <textarea id="noteInput" placeholder="例: 目の描き込みと線のラフさは最高、背景の色味は別枠"></textarea>
    </div>

    <div class="nav-row">
      <button onclick="step(-1)">← 前へ (Z)</button>
      <button onclick="clearDecision()">判定クリア</button>
      <button onclick="step(1)">次へ → (Space)</button>
    </div>
    <div class="save-msg" id="saveMsg">自動保存待機中</div>
  </aside>
</main>

<div class="filmstrip" id="filmstrip"></div>

<script>
const POS_TAGS = ["線の味", "顔のバランス", "瞳の描き込み", "配色が好み", "引き算・抜け感", "シルエット", "表情・雰囲気", "サブカル衣装"];
const NEG_TAGS = ["塗りが厚すぎ", "彩度が高すぎ", "線が硬い/均等", "頭身が違う", "AIっぽい/ツルツル", "情報量多すぎ", "テイストが違う", "キャラ寄りすぎ"];

let state = { files: [], items: {}, dir: "", out: "" };
let filterMode = "all";
let visibleFiles = [];
let idx = 0;

function initTags() {
  const posWrap = document.getElementById("posTags");
  POS_TAGS.forEach(t => {
    const el = document.createElement("span");
    el.className = "tag";
    el.textContent = t;
    el.onclick = () => toggleTag(t, "pos");
    posWrap.appendChild(el);
  });
  const negWrap = document.getElementById("negTags");
  NEG_TAGS.forEach(t => {
    const el = document.createElement("span");
    el.className = "tag";
    el.textContent = t;
    el.onclick = () => toggleTag(t, "neg");
    negWrap.appendChild(el);
  });
}

async function loadState() {
  const res = await fetch("/api/state");
  state = await res.json();
  document.getElementById("dirLabel").textContent = `${state.dir} → ${state.out}`;
  rebuildVisible(true);
}

function getItem(fname) {
  if (!state.items[fname]) {
    state.items[fname] = { status: "unset", pos_tags: [], neg_tags: [], note: "" };
  }
  return state.items[fname];
}

function setFilter(mode) {
  filterMode = mode;
  idx = 0;
  rebuildVisible(false);
}

function rebuildVisible(jumpFirstUnset) {
  visibleFiles = state.files.filter(f => {
    const st = getItem(f).status;
    if (filterMode === "all") return true;
    return st === filterMode;
  });
  if (jumpFirstUnset && filterMode === "all") {
    const firstUnset = visibleFiles.findIndex(f => getItem(f).status === "unset");
    idx = firstUnset >= 0 ? firstUnset : 0;
  }
  if (idx >= visibleFiles.length) idx = Math.max(0, visibleFiles.length - 1);
  render();
}

function render() {
  // counts
  let cSeed=0, cKeep=0, cEffect=0, cReject=0, cUnset=0;
  state.files.forEach(f => {
    const st = getItem(f).status;
    if (st === "seed") cSeed++;
    else if (st === "keep") cKeep++;
    else if (st === "effect") cEffect++;
    else if (st === "reject") cReject++;
    else cUnset++;
  });
  document.getElementById("cntAll").textContent = state.files.length;
  document.getElementById("cntUnset").textContent = cUnset;
  document.getElementById("cntSeed").textContent = cSeed;
  document.getElementById("cntKeep").textContent = cKeep;
  document.getElementById("cntEffect").textContent = cEffect;
  document.getElementById("cntReject").textContent = cReject;

  const done = state.files.length - cUnset;
  const pct = state.files.length ? Math.round((done / state.files.length) * 100) : 0;
  document.getElementById("progressBar").style.width = pct + "%";

  ["All","Unset","Seed","Keep","Effect","Reject"].forEach(k => {
    const el = document.getElementById("filter" + k);
    el.classList.toggle("active", filterMode === k.toLowerCase());
  });

  // filmstrip
  const strip = document.getElementById("filmstrip");
  strip.innerHTML = "";
  visibleFiles.forEach((f, i) => {
    const st = getItem(f).status;
    const div = document.createElement("div");
    div.className = "thumb" + (i === idx ? " current" : "");
    div.onclick = () => { idx = i; render(); };
    const im = document.createElement("img");
    im.src = "/image/" + encodeURIComponent(f);
    im.loading = "lazy";
    div.appendChild(im);
    if (st !== "unset") {
      const dot = document.createElement("span");
      dot.className = "dot dot-" + st;
      div.appendChild(dot);
    }
    strip.appendChild(div);
  });

  const mainImg = document.getElementById("mainImg");
  const stamp = document.getElementById("statusStamp");
  if (!visibleFiles.length) {
    document.getElementById("fileInfo").textContent = "該当する画像がありません";
    mainImg.style.display = "none";
    stamp.style.display = "none";
    return;
  }

  mainImg.style.display = "block";
  const fname = visibleFiles[idx];
  const item = getItem(fname);
  const globalIdx = state.files.indexOf(fname) + 1;
  document.getElementById("fileInfo").textContent = `#${String(globalIdx).padStart(2,"0")} / ${state.files.length}  —  ${fname}`;
  mainImg.src = "/image/" + encodeURIComponent(fname);

  // buttons
  ["seed","keep","effect","reject"].forEach(s => {
    document.getElementById("btn" + s[0].toUpperCase() + s.slice(1)).classList.toggle("selected", item.status === s);
  });

  // stamp
  const stampMap = {
    seed: ["★ SEED（核）", "rgba(245,176,65,0.92)", "#111"],
    keep: ["KEEP（採用）", "rgba(46,204,113,0.92)", "#111"],
    effect: ["EFFECT / MOOD", "rgba(93,173,226,0.92)", "#111"],
    reject: ["REJECT（除外）", "rgba(231,76,60,0.92)", "#fff"]
  };
  if (stampMap[item.status]) {
    stamp.textContent = stampMap[item.status][0];
    stamp.style.background = stampMap[item.status][1];
    stamp.style.color = stampMap[item.status][2];
    stamp.style.display = "block";
  } else {
    stamp.style.display = "none";
  }

  // tags & note
  document.querySelectorAll("#posTags .tag").forEach(el => {
    el.classList.toggle("active-pos", item.pos_tags.includes(el.textContent));
  });
  document.querySelectorAll("#negTags .tag").forEach(el => {
    el.classList.toggle("active-neg", item.neg_tags.includes(el.textContent));
  });
  document.getElementById("noteInput").value = item.note || "";

  const curThumb = strip.children[idx];
  if (curThumb) curThumb.scrollIntoView({ behavior: "smooth", inline: "center", block: "nearest" });
}

async function saveCurrent(fname) {
  const item = getItem(fname);
  document.getElementById("saveMsg").textContent = "保存中...";
  await fetch("/api/update", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ file: fname, data: item })
  });
  document.getElementById("saveMsg").textContent = `自動保存済み (${new Date().toLocaleTimeString()})`;
}

async function decide(status) {
  if (!visibleFiles.length) return;
  const fname = visibleFiles[idx];
  const item = getItem(fname);
  item.status = status;
  item.note = document.getElementById("noteInput").value;
  await saveCurrent(fname);
  if (filterMode === "unset") {
    rebuildVisible(false);
  } else {
    if (idx < visibleFiles.length - 1) idx++;
    render();
  }
}

async function clearDecision() {
  if (!visibleFiles.length) return;
  const fname = visibleFiles[idx];
  const item = getItem(fname);
  item.status = "unset";
  await saveCurrent(fname);
  render();
}

async function toggleTag(tag, kind) {
  if (!visibleFiles.length) return;
  const fname = visibleFiles[idx];
  const item = getItem(fname);
  const key = kind === "pos" ? "pos_tags" : "neg_tags";
  const i = item[key].indexOf(tag);
  if (i >= 0) item[key].splice(i, 1);
  else item[key].push(tag);
  render();
  await saveCurrent(fname);
}

function step(delta) {
  if (!visibleFiles.length) return;
  idx = Math.max(0, Math.min(visibleFiles.length - 1, idx + delta));
  render();
}

function setBg(mode) {
  const st = document.getElementById("stage");
  st.classList.remove("bg-light", "bg-checker");
  if (mode === "light") st.classList.add("bg-light");
  if (mode === "checker") st.classList.add("bg-checker");
}

let noteTimer = null;
document.getElementById("noteInput").addEventListener("input", () => {
  if (!visibleFiles.length) return;
  const fname = visibleFiles[idx];
  getItem(fname).note = document.getElementById("noteInput").value;
  clearTimeout(noteTimer);
  noteTimer = setTimeout(() => saveCurrent(fname), 350);
});

document.addEventListener("keydown", (e) => {
  if (document.activeElement && (document.activeElement.tagName === "TEXTAREA" || document.activeElement.tagName === "INPUT")) {
    if (e.key === "Escape") document.activeElement.blur();
    return;
  }
  const k = e.key.toLowerCase();
  if (k === "k" || e.key === "ArrowRight") { e.preventDefault(); decide("keep"); }
  else if (k === "r" || e.key === "ArrowLeft") { e.preventDefault(); decide("reject"); }
  else if (k === "e" || e.key === "ArrowUp") { e.preventDefault(); decide("effect"); }
  else if (k === "s") { e.preventDefault(); decide("seed"); }
  else if (k === "z" || e.key === "Backspace") { e.preventDefault(); step(-1); }
  else if (e.key === " ") { e.preventDefault(); step(1); }
});

initTags();
loadState();
</script>
</body>
</html>
"""


class CuratorStore:
    def __init__(self, image_dir: Path, out_path: Path):
        self.image_dir = image_dir.resolve()
        self.out_path = out_path.resolve()
        self.lock = threading.Lock()
        self.files = sorted(
            [p.name for p in self.image_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
        )
        self.items: dict[str, dict] = {}
        self._load()

    def _load(self):
        if self.out_path.exists():
            try:
                raw = json.loads(self.out_path.read_text(encoding="utf-8"))
                self.items = raw.get("items", {})
            except Exception:
                self.items = {}

    def _save(self):
        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        summary = {"seed": [], "keep": [], "effect": [], "reject": [], "unset": []}
        for f in self.files:
            st = self.items.get(f, {}).get("status", "unset")
            summary.setdefault(st, []).append(f)
        payload = {
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "source_dir": str(self.image_dir),
            "total": len(self.files),
            "counts": {k: len(v) for k, v in summary.items()},
            "groups": summary,
            "items": self.items,
        }
        self.out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def update(self, fname: str, data: dict):
        with self.lock:
            self.items[fname] = {
                "status": data.get("status", "unset"),
                "pos_tags": data.get("pos_tags", []),
                "neg_tags": data.get("neg_tags", []),
                "note": data.get("note", ""),
            }
            self._save()


def make_handler(store: CuratorStore):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send_json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                body = HTML_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == "/api/state":
                self._send_json({
                    "dir": str(store.image_dir),
                    "out": str(store.out_path),
                    "files": store.files,
                    "items": store.items,
                })
                return

            if parsed.path.startswith("/image/"):
                fname = urllib.parse.unquote(parsed.path[len("/image/"):])
                fpath = (store.image_dir / fname).resolve()
                if fpath.parent != store.image_dir or not fpath.is_file():
                    self.send_error(404)
                    return
                ctype, _ = mimetypes.guess_type(str(fpath))
                data = fpath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            self.send_error(404)

        def do_POST(self):
            if self.path == "/api/update":
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                body = json.loads(raw.decode("utf-8"))
                store.update(body["file"], body["data"])
                self._send_json({"ok": True})
                return
            self.send_error(404)

    return Handler


def main():
    parser = argparse.ArgumentParser(description="Style Curator — Keep/Reject 高速仕分けツール")
    parser.add_argument("--dir", default="owner/ref", help="対象画像フォルダ (default: owner/ref)")
    parser.add_argument("--out", default="owner/curation_result.json", help="出力JSONパス (default: owner/curation_result.json)")
    parser.add_argument("--port", type=int, default=8765, help="ローカルポート番号 (default: 8765)")
    parser.add_argument("--no-browser", action="store_true", help="自動でブラウザを開かない")
    args = parser.parse_args()

    image_dir = Path(args.dir)
    if not image_dir.is_dir():
        raise SystemExit(f"Error: directory not found: {image_dir}")

    store = CuratorStore(image_dir, Path(args.out))
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(store))
    url = f"http://127.0.0.1:{args.port}"
    print(f"Style Curator running at {url}")
    print(f"  Images : {store.image_dir} ({len(store.files)} files)")
    print(f"  Output : {store.out_path}")
    print("  Ctrl+C で終了します。")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
