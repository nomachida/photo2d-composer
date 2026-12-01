#!/usr/bin/env python3
"""
Photo-to-Post UI (Phase C) — 写真アップ→レタッチ→キャラ自動生成→GPT合成→1分検品→X/IG投稿

.env に GEMINI_API_KEY / OPENAI_API_KEY / UPLOAD_POST_API_KEY を設定することで、
全ステップをブラウザ上のボタン1クリックで実行できる。

使い方:
  cd photo2d-composer
  python tools/photo_to_post_ui.py --port 8770
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import shutil
import sys
import threading
import urllib.parse
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from photo_retouch import ASPECT_SIZES, RETOUCH_PRESETS, retouch_photo
from pipeline_runner import (
    analyze_and_generate_character,
    composite_with_gpt,
    generate_finish_variants,
    get_api_status,
)
from social_poster import post_job
from subcul_finish import PRESETS as FINISH_PRESETS, apply_subcul_finish

REPO_ROOT = Path(__file__).resolve().parent.parent
POSES_DIR = REPO_ROOT / "output" / "poses"
DEFAULT_COMPLETED_DIR = REPO_ROOT / "output" / "completed"

HTML_UI = r"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0" />
<title>Photo2D Composer — Real-World Photo × 2D Character Studio</title>
<style>
  :root { --bg:#0f1116; --panel:#181b23; --panel2:#212531; --border:#2d3242; --text:#eef0f6; --muted:#939ab0; --accent:#e0566b; --ok:#2ecc71; --blue:#5dade2; --warn:#f5b041; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Hiragino Sans",sans-serif; background:var(--bg); color:var(--text); min-height:100vh; }
  header { padding:10px 16px; background:var(--panel); border-bottom:1px solid var(--border); display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; position:sticky; top:0; z-index:10; }
  .brand { font-weight:700; font-size:15px; }
  .brand small { color:var(--muted); font-weight:400; margin-left:6px; font-size:11px; }
  .api-badges { display:flex; gap:6px; flex-wrap:wrap; font-size:11px; }
  .api-badge { padding:3px 9px; border-radius:999px; border:1px solid var(--border); background:var(--panel2); color:var(--muted); }
  .api-badge.ok { border-color:rgba(46,204,113,0.5); color:var(--ok); }
  .wrap { max-width:1320px; margin:0 auto; padding:16px; display:grid; grid-template-columns:300px 1fr; gap:16px; }
  @media (max-width: 900px) { .wrap { grid-template-columns:1fr; } }
  .card { background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:14px; display:flex; flex-direction:column; gap:12px; }
  h2 { margin:0; font-size:13px; color:var(--muted); text-transform:uppercase; letter-spacing:0.06em; }
  input[type=file], select, input[type=text], textarea, button {
    width:100%; background:var(--panel2); color:var(--text); border:1px solid var(--border);
    border-radius:8px; padding:9px 10px; font-size:13px;
  }
  textarea { min-height:74px; resize:vertical; font-family:inherit; }
  button { cursor:pointer; font-weight:600; transition:opacity 0.15s; }
  button:disabled { opacity:0.45; cursor:not-allowed; }
  button.primary { background:var(--accent); border-color:var(--accent); color:#fff; }
  button.blue { background:rgba(93,173,226,0.18); border-color:var(--blue); color:#cfeaff; }
  button.ok { background:rgba(46,204,113,0.18); border-color:var(--ok); color:#b9f6d2; }
  button.post { background:linear-gradient(90deg, #e0566b, #8e44ad); border:none; color:#fff; }
  .row { display:flex; gap:8px; }
  .row > * { flex:1; }
  .job-list { display:flex; flex-direction:column; gap:6px; max-height:46vh; overflow-y:auto; }
  .job-item { padding:10px; border-radius:8px; border:1px solid var(--border); background:var(--panel2); cursor:pointer; display:flex; justify-content:space-between; align-items:center; font-size:12px; gap:6px; }
  .job-item.active { border-color:var(--accent); }
  .pill { font-size:10px; padding:2px 8px; border-radius:999px; background:#2b3040; color:var(--muted); white-space:nowrap; }
  .pill.approved, .pill.posted { background:rgba(46,204,113,0.2); color:var(--ok); }
  .pill.char_generated, .pill.ready_for_review { background:rgba(93,173,226,0.2); color:var(--blue); }
  .stage-grid { display:grid; grid-template-columns:repeat(3, minmax(0, 1fr)); gap:12px; }
  @media (max-width: 1050px) { .stage-grid { grid-template-columns:1fr; } }
  .img-card { min-width:0; overflow:hidden; background:#0b0c10; border:1px solid var(--border); border-radius:10px; padding:10px; display:flex; flex-direction:column; gap:8px; }
  .img-card .step-label { font-size:12px; font-weight:700; color:var(--text); display:flex; justify-content:space-between; }
  .img-card .preview-box { min-height:240px; height:320px; display:flex; align-items:center; justify-content:center; border-radius:6px; overflow:hidden; background:#14161d; }
  .img-card .preview-box.checker {
    background-image: linear-gradient(45deg, #222630 25%, transparent 25%), linear-gradient(-45deg, #222630 25%, transparent 25%),
      linear-gradient(45deg, transparent 75%, #222630 75%), linear-gradient(-45deg, transparent 75%, #222630 75%);
    background-size:16px 16px; background-position:0 0, 0 8px, 8px -8px, -8px 0;
  }
  .img-card img { max-width:100%; max-height:100%; object-fit:contain; display:block; }
  .placeholder { color:var(--muted); font-size:12px; padding:24px; text-align:center; }
  .pose-drawer { min-width:0; background:#12141b; border:1px solid var(--border); border-radius:10px; padding:10px; display:flex; flex-direction:column; gap:6px; }
  .pose-picker { display:flex; gap:8px; overflow-x:auto; padding:4px 2px; min-height:78px; }
  .pose-thumb { flex:0 0 64px; height:72px; border-radius:6px; border:2px solid var(--border); overflow:hidden; cursor:pointer; background:#1d212c; position:relative; }
  .pose-thumb:hover { border-color:var(--blue); }
  .pose-thumb img { width:100%; height:100%; object-fit:contain; display:block; }
  .finish-section { min-width:0; background:#12141b; border:1px solid var(--border); border-radius:10px; padding:12px; display:flex; flex-direction:column; gap:10px; }
  .finish-grid { display:grid; grid-template-columns:repeat(4, minmax(0, 1fr)); gap:10px; }
  @media (max-width: 1050px) { .finish-grid { grid-template-columns:repeat(2, minmax(0, 1fr)); } }
  .finish-item { min-width:0; background:#0b0c10; border:2px solid var(--border); border-radius:8px; padding:8px; cursor:pointer; display:flex; flex-direction:column; gap:6px; transition:border-color 0.15s; }
  .finish-item:hover { border-color:var(--blue); }
  .finish-item.selected { border-color:var(--ok); background:rgba(46,204,113,0.08); }
  .finish-item .f-head { font-size:11px; font-weight:700; display:flex; justify-content:space-between; color:var(--text); }
  .finish-item img { width:100%; height:240px; object-fit:contain; border-radius:4px; background:#14161d; }
  .msg { font-size:12px; color:var(--muted); min-height:18px; }
  .err { color:#ff7b89; font-size:12px; background:rgba(224,86,107,0.12); border:1px solid rgba(224,86,107,0.35); padding:8px 10px; border-radius:8px; display:none; white-space:pre-wrap; }
  label { font-size:11px; color:var(--muted); display:block; margin-bottom:4px; }
</style>
</head>
<body>
<header>
  <div class="brand">Photo2D Composer <small>Real-World Photo × 2D Character Studio</small></div>
  <div class="api-badges" id="apiBadges"></div>
</header>

<div class="wrap">
  <section class="card">
    <h2>① 写真アップロード</h2>
    <div>
      <label>スマホ・PCから写真を選択</label>
      <input type="file" id="photoFile" accept="image/*" />
    </div>
    <div class="row">
      <div>
        <label>レタッチ</label>
        <select id="retouchPreset"></select>
      </div>
      <div>
        <label>比率</label>
        <select id="aspectSelect">
          <option value="4:5">4:5 (IG/X縦)</option>
          <option value="16:9">16:9 (横KV)</option>
          <option value="9:16">9:16 (縦)</option>
          <option value="original">元比率</option>
        </select>
      </div>
    </div>
    <div>
      <label>キャラ・ポーズ指示（重要：Geminiが構図と合成を自動設計）</label>
      <input type="text" id="poseMemo" placeholder="例: 椅子に座ってタンブラーでコーヒーを飲んでいる" />
    </div>
    <button class="primary" onclick="uploadPhoto()">アップロード＆背景レタッチ</button>

    <h2 style="margin-top:6px;">ジョブ一覧</h2>
    <div class="job-list" id="jobList"></div>
  </section>

  <section class="card">
    <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
      <h2>②〜④ パイプライン実行 ＆ 1分検品・自動投稿</h2>
      <div class="msg" id="topMsg">左からジョブを選択してください</div>
    </div>
    <div class="err" id="errBox"></div>

    <div class="stage-grid" id="stageGrid" style="display:none;">
      <!-- Step 1: Retouched BG -->
      <div class="img-card">
        <div class="step-label"><span>Step 1. 背景レタッチ</span></div>
        <div class="preview-box"><img id="imgRetouched" src="" alt="retouched" /></div>
        <div class="row">
          <select id="reRetouchPreset"></select>
          <button onclick="reRetouch()">再レタッチ</button>
        </div>
      </div>

      <!-- Step 2: Character Auto Gen -->
      <div class="img-card">
        <div class="step-label"><span>Step 2. キャラ自動生成（透過済み）</span></div>
        <div class="preview-box checker" id="charBox">
          <img id="imgChar" src="" alt="char" style="display:none;" />
          <div class="placeholder" id="charEmpty">下のボタンでGeminiが構図解析→グリーンバック生成→自動透過します</div>
        </div>
        <div class="row">
          <select id="shotModeSelect">
            <option value="scene">通常（背景空間に配置）</option>
            <option value="selfie">自撮り（スマホ顔アップ）</option>
          </select>
        </div>
        <button class="blue" id="btnGenChar" onclick="runGenChar()">▶ Geminiでキャラ自動生成</button>
        <button onclick="savePoseToLibrary()">📦 このポーズを output/poses へ保存</button>
      </div>

      <!-- Step 3: GPT Composite & Finish -->
      <div class="img-card">
        <div class="step-label"><span>Step 3. 実写合成 ＆ 仕上げ</span></div>
        <div class="preview-box" id="finalBox">
          <img id="imgFinal" src="" alt="final" style="display:none;" />
          <div class="placeholder" id="finalEmpty">Step 2のあと「GPTで実写合成」または手動画像登録</div>
        </div>
        <button class="blue" id="btnCompose" onclick="runCompose()">▶ GPTで実写合成</button>
        <button onclick="generateAllFinishes()">🎨 仕上げ4種（NoFilter+3種）を一括生成</button>
        <div class="row">
          <input type="file" id="finalUpload" accept="image/*" />
          <button onclick="uploadFinal()">手動登録</button>
        </div>
        <div style="border-top:1px solid var(--border); padding-top:8px; display:flex; flex-direction:column; gap:6px;">
          <label>ローカル保存先フォルダ（相対または絶対パス）</label>
          <input type="text" id="saveDirInput" value="output/completed" />
          <button class="ok" onclick="saveCompletedLocal()">💾 選択中の仕上げをローカル保存</button>
        </div>
      </div>
    </div>

    <div class="finish-section" id="finishSection" style="display:none;">
      <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
        <h2 style="margin:0;">🎨 最終仕上げ比較（クリックで採用画像を選択）</h2>
        <span class="msg" id="finishHint">緑枠の画像がローカル保存・SNS投稿の対象になります</span>
      </div>
      <div class="finish-grid" id="finishGrid"></div>
    </div>

    <div class="pose-drawer" id="poseDrawer" style="display:none;">
      <label style="margin:0;">📂 既存ポーズから選ぶ（output/poses — クリックでStep 2へ即セット・Gemini課金なし）</label>
      <div class="pose-picker" id="posePicker"></div>
    </div>

    <div id="postEditor" style="display:none; flex-direction:column; gap:10px; border-top:1px solid var(--border); padding-top:12px;">
      <h2>Step 4. 1分検品 ＆ X / Instagram 自動ポスト</h2>
      <div class="row">
        <div>
          <label>X (Twitter) ポスト文（<span id="xCount">0</span> / 140字・URLなし推奨）</label>
          <textarea id="xText" placeholder="Step 2実行時に自動提案されます（手動編集可）"></textarea>
        </div>
        <div>
          <label>Instagram キャプション＆ハッシュタグ</label>
          <textarea id="igText" placeholder="Step 2実行時に自動提案されます（手動編集可）"></textarea>
        </div>
      </div>
      <div class="row">
        <button onclick="saveReview('ready_for_review')">下書き保存</button>
        <button class="ok" onclick="saveReview('approved')">✓ 1分検品OK（投稿承認）</button>
        <button onclick="runPost(true)">ドライラン確認</button>
        <button class="post" id="btnPost" onclick="runPost(false)">🚀 X ＆ Instagram に自動ポスト</button>
      </div>
    </div>
  </section>
</div>

<script>
let jobs = [];
let currentJobId = null;
let isBusy = false;

function showError(msg) {
  const el = document.getElementById("errBox");
  if (!msg) { el.style.display = "none"; el.textContent = ""; return; }
  el.textContent = msg;
  el.style.display = "block";
}

async function apiPost(url, payload) {
  showError("");
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  const data = await res.json();
  if (!res.ok || data.error) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

async function init() {
  const res = await fetch("/api/meta");
  const meta = await res.json();
  const badges = document.getElementById("apiBadges");
  const labels = { gemini: "Gemini API", openai: "OpenAI API", upload_post: "Upload-Post API" };
  Object.entries(labels).forEach(([k, label]) => {
    const ok = meta.api_status[k];
    const span = document.createElement("span");
    span.className = "api-badge" + (ok ? " ok" : "");
    span.textContent = `${label}: ${ok ? "接続OK" : ".env未設定"}`;
    badges.appendChild(span);
  });
  const sel = document.getElementById("retouchPreset");
  const sel2 = document.getElementById("reRetouchPreset");
  Object.entries(meta.retouch_presets).forEach(([k, v]) => {
    const opt = document.createElement("option");
    opt.value = k; opt.textContent = v.label;
    sel.appendChild(opt);
    sel2.appendChild(opt.cloneNode(true));
  });
  await refreshPoses();
  await refreshJobs();
}

async function refreshPoses() {
  const res = await fetch("/api/poses");
  const files = await res.json();
  const picker = document.getElementById("posePicker");
  picker.innerHTML = "";
  if (!files.length) {
    picker.innerHTML = '<div style="color:var(--muted);font-size:11px;padding:12px;">output/poses に画像がありません</div>';
    return;
  }
  files.forEach(fname => {
    const div = document.createElement("div");
    div.className = "pose-thumb";
    div.title = fname;
    div.onclick = () => selectExistingPose(fname);
    const im = document.createElement("img");
    im.src = "/posefile/" + encodeURIComponent(fname);
    im.loading = "lazy";
    div.appendChild(im);
    picker.appendChild(div);
  });
}

async function selectExistingPose(fname) {
  if (!currentJobId) return alert("先に左からジョブを選択（または写真をアップロード）してください");
  const shotMode = document.getElementById("shotModeSelect").value;
  try {
    document.getElementById("topMsg").textContent = "既存ポーズをセット中: " + fname;
    await apiPost("/api/use_pose", { job_id: currentJobId, pose_file: fname, shot_mode: shotMode });
    document.getElementById("topMsg").textContent = "既存ポーズをセットしました: " + fname + " → そのままStep 3へ進めます";
    await refreshJobs(currentJobId);
  } catch (e) { showError(e.message); }
}

async function refreshJobs(selectId=null) {
  const res = await fetch("/api/jobs");
  jobs = await res.json();
  const list = document.getElementById("jobList");
  list.innerHTML = "";
  jobs.forEach(j => {
    const div = document.createElement("div");
    div.className = "job-item" + (j.job_id === (selectId || currentJobId) ? " active" : "");
    div.onclick = () => selectJob(j.job_id);
    div.innerHTML = `<div style="overflow:hidden;text-overflow:ellipsis;"><b>${j.job_id}</b><br><small style="color:var(--muted)">${j.pose_memo || j.retouch_preset}</small></div>
      <span class="pill ${j.status}">${j.status}</span>`;
    list.appendChild(div);
  });
  if (selectId) selectJob(selectId);
  else if (currentJobId) selectJob(currentJobId);
  else if (jobs.length) selectJob(jobs[0].job_id);
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result.split(",")[1]);
    r.onerror = reject;
    r.readAsDataURL(file);
  });
}

async function uploadPhoto() {
  const input = document.getElementById("photoFile");
  if (!input.files.length) return alert("写真を選択してください");
  try {
    document.getElementById("topMsg").textContent = "アップロード＆レタッチ中...";
    const b64 = await readFileAsBase64(input.files[0]);
    const data = await apiPost("/api/upload", {
      filename: input.files[0].name,
      image_b64: b64,
      retouch_preset: document.getElementById("retouchPreset").value,
      aspect: document.getElementById("aspectSelect").value,
      pose_memo: document.getElementById("poseMemo").value
    });
    document.getElementById("topMsg").textContent = "ジョブ作成完了: " + data.job_id;
    await refreshJobs(data.job_id);
  } catch (e) { showError(e.message); }
}

function selectJob(jobId) {
  currentJobId = jobId;
  const j = jobs.find(x => x.job_id === jobId);
  if (!j) return;
  document.getElementById("stageGrid").style.display = "grid";
  document.getElementById("poseDrawer").style.display = "flex";
  document.getElementById("postEditor").style.display = "flex";
  document.getElementById("topMsg").textContent = `Job: ${j.job_id} | Status: ${j.status}`;
  document.getElementById("reRetouchPreset").value = j.retouch_preset || "cinestill_night";
  document.getElementById("shotModeSelect").value = j.shot_mode || "scene";

  const ts = Date.now();
  document.getElementById("imgRetouched").src = `/jobfile/${jobId}/retouched.png?t=${ts}`;

  const imgChar = document.getElementById("imgChar");
  const charEmpty = document.getElementById("charEmpty");
  if (j.char_file) {
    imgChar.src = `/jobfile/${jobId}/${j.char_file}?t=${ts}`;
    imgChar.style.display = "block";
    charEmpty.style.display = "none";
  } else {
    imgChar.style.display = "none";
    charEmpty.style.display = "block";
  }

  const imgFinal = document.getElementById("imgFinal");
  const finalEmpty = document.getElementById("finalEmpty");
  if (j.final_file) {
    imgFinal.src = `/jobfile/${jobId}/${j.final_file}?t=${ts}`;
    imgFinal.style.display = "block";
    finalEmpty.style.display = "none";
  } else {
    imgFinal.style.display = "none";
    finalEmpty.style.display = "block";
  }

  document.getElementById("xText").value = j.post?.x_text || "";
  document.getElementById("igText").value = j.post?.ig_text || "";
  document.getElementById("btnPost").disabled = (j.status !== "approved");
  renderFinishGrid(j, ts);
  updateXCount();
}

const FINISH_LABELS = [
  ["nofilter", "No Filter（合成原画）"],
  ["tachie_clean", "tachie_clean（クリーン）"],
  ["subtle_analog", "subtle_analog（SNS推奨）"],
  ["seed_lofi", "seed_lofi（強ローファイ）"]
];

function renderFinishGrid(j, ts) {
  const sec = document.getElementById("finishSection");
  const grid = document.getElementById("finishGrid");
  const variants = j.finish_variants || {};
  if (!Object.keys(variants).length) {
    sec.style.display = "none";
    grid.innerHTML = "";
    return;
  }
  sec.style.display = "flex";
  grid.innerHTML = "";
  const selectedKey = j.selected_finish || "nofilter";
  FINISH_LABELS.forEach(([key, label]) => {
    const fname = variants[key];
    if (!fname) return;
    const div = document.createElement("div");
    div.className = "finish-item" + (selectedKey === key ? " selected" : "");
    div.onclick = () => selectFinishVariant(key);
    div.innerHTML = `<div class="f-head"><span>${label}</span><span>${selectedKey === key ? "✓ 採用中" : ""}</span></div>
      <img src="/jobfile/${j.job_id}/${fname}?t=${ts}" alt="${key}" />`;
    grid.appendChild(div);
  });
}

async function generateAllFinishes() {
  if (!currentJobId) return;
  try {
    document.getElementById("topMsg").textContent = "仕上げ4種（NoFilter + 3フィルター）を一括生成中...";
    await apiPost("/api/gen_finishes", { job_id: currentJobId });
    document.getElementById("topMsg").textContent = "仕上げ4種を生成しました！下の比較から選んでください";
    await refreshJobs(currentJobId);
  } catch (e) { showError(e.message); }
}

async function selectFinishVariant(key) {
  if (!currentJobId) return;
  try {
    await apiPost("/api/select_finish", { job_id: currentJobId, key });
    document.getElementById("topMsg").textContent = `採用画像を「${key}」に切り替えました`;
    await refreshJobs(currentJobId);
  } catch (e) { showError(e.message); }
}

async function reRetouch() {
  if (!currentJobId) return;
  try {
    document.getElementById("topMsg").textContent = "レタッチ再適用中...";
    await apiPost("/api/reretouch", { job_id: currentJobId, preset: document.getElementById("reRetouchPreset").value });
    document.getElementById("topMsg").textContent = "レタッチ更新完了";
    await refreshJobs(currentJobId);
  } catch (e) { showError(e.message); }
}

async function runGenChar() {
  if (!currentJobId || isBusy) return;
  const shotMode = document.getElementById("shotModeSelect").value;
  const modeLabel = shotMode === "selfie" ? "自撮り（スマホ顔アップ）" : "通常（背景空間に配置）";
  if (!confirm(`Gemini API を使用して【${modeLabel}】でキャラ自動生成＆透過を実行しますか？\n（APIクレジットを消費します）`)) return;
  isBusy = true;
  const btn = document.getElementById("btnGenChar");
  const origLabel = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ キャラ自動生成中...（20〜40秒）";
  document.getElementById("topMsg").textContent = `Gemini構図解析 [${modeLabel}] → グリーンバック生成 → クロマキー透過中...`;
  try {
    await apiPost("/api/gen_char", { job_id: currentJobId, shot_mode: shotMode });
    document.getElementById("topMsg").textContent = "キャラ自動生成＆透過完了！";
    await refreshJobs(currentJobId);
  } catch (e) { showError(e.message); }
  finally {
    isBusy = false;
    btn.disabled = false;
    btn.textContent = origLabel;
  }
}

async function runCompose() {
  if (!currentJobId || isBusy) return;
  if (!confirm("OpenAI API（登録済み合成スキル）で実写背景合成を実行しますか？\n（APIクレジットを消費し、完了まで数分かかります）")) return;
  isBusy = true;
  const btn = document.getElementById("btnCompose");
  const origLabel = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ GPT実写合成 受付中...";
  try {
    const startRes = await apiPost("/api/compose_gpt", { job_id: currentJobId });
    const startedAt = Date.now();
    // 5秒ごとにバックグラウンド完了をポーリング（ブラウザのfetchタイムアウトを完全回避）
    while (true) {
      const sec = Math.floor((Date.now() - startedAt) / 1000);
      btn.textContent = `⏳ GPT実写合成中... (${sec}秒経過)`;
      await new Promise(r => setTimeout(r, 5000));
      const stRes = await fetch(`/api/compose_status?job_id=${encodeURIComponent(currentJobId)}`);
      const st = await stRes.json();
      if (st.log_tail) {
        document.getElementById("topMsg").textContent = `GPT合成中 (${sec}s): ${st.log_tail}`;
      }
      if (st.status === "ready_for_review") {
        document.getElementById("topMsg").textContent = "GPT実写合成完了！仕上がりを確認してください";
        await refreshJobs(currentJobId);
        break;
      }
      if (st.status === "composite_failed") {
        throw new Error(st.error || "GPT合成に失敗しました");
      }
    }
  } catch (e) { showError(e.message); }
  finally {
    isBusy = false;
    btn.disabled = false;
    btn.textContent = origLabel;
  }
}

async function uploadFinal() {
  if (!currentJobId) return;
  const input = document.getElementById("finalUpload");
  if (!input.files.length) return alert("合成済み画像を選択してください");
  try {
    const b64 = await readFileAsBase64(input.files[0]);
    await apiPost("/api/upload_final", { job_id: currentJobId, image_b64: b64 });
    document.getElementById("topMsg").textContent = "合成画像を手動登録しました";
    await refreshJobs(currentJobId);
  } catch (e) { showError(e.message); }
}

async function applyFinish() {
  if (!currentJobId) return;
  try {
    document.getElementById("topMsg").textContent = "フィルター適用中...";
    await apiPost("/api/apply_finish", { job_id: currentJobId, preset: document.getElementById("finishPreset").value });
    document.getElementById("topMsg").textContent = "フィルター適用完了";
    await refreshJobs(currentJobId);
  } catch (e) { showError(e.message); }
}

async function saveCompletedLocal() {
  if (!currentJobId) return;
  const destDir = document.getElementById("saveDirInput").value.trim();
  try {
    document.getElementById("topMsg").textContent = "ローカル保存中...";
    const res = await apiPost("/api/save_completed", { job_id: currentJobId, dest_dir: destDir });
    document.getElementById("topMsg").textContent = "保存完了: " + res.saved_path;
  } catch (e) { showError(e.message); }
}

async function savePoseToLibrary() {
  if (!currentJobId) return;
  try {
    document.getElementById("topMsg").textContent = "ポーズを output/poses へ保存中...";
    const res = await apiPost("/api/save_pose", { job_id: currentJobId });
    document.getElementById("topMsg").textContent = "ポーズ保存完了: " + res.saved_path;
    await refreshPoses();
  } catch (e) { showError(e.message); }
}

async function saveReview(status) {
  if (!currentJobId) return;
  try {
    await apiPost("/api/review", {
      job_id: currentJobId,
      status,
      x_text: document.getElementById("xText").value,
      ig_text: document.getElementById("igText").value
    });
    document.getElementById("topMsg").textContent = `保存しました (${status})`;
    await refreshJobs(currentJobId);
  } catch (e) { showError(e.message); }
}

async function runPost(dryRun) {
  if (!currentJobId) return;
  try {
    document.getElementById("topMsg").textContent = dryRun ? "ドライラン確認中..." : "X & Instagram へ投稿中...";
    const res = await apiPost("/api/post_social", { job_id: currentJobId, dry_run: dryRun });
    if (dryRun) {
      alert("【ドライランOK】\n" + JSON.stringify(res, null, 2));
      document.getElementById("topMsg").textContent = "ドライラン確認完了";
    } else {
      document.getElementById("topMsg").textContent = "X & Instagram 投稿完了！";
      await refreshJobs(currentJobId);
    }
  } catch (e) { showError(e.message); }
}

function updateXCount() {
  document.getElementById("xCount").textContent = document.getElementById("xText").value.length;
}
document.getElementById("xText").addEventListener("input", updateXCount);

init();
</script>
</body>
</html>
"""


class JobManager:
    def __init__(self, jobs_dir: Path):
        self.jobs_dir = jobs_dir.resolve()
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def list_jobs(self) -> list[dict]:
        items = []
        for p in sorted(self.jobs_dir.iterdir(), reverse=True):
            mf = p / "manifest.json"
            if p.is_dir() and mf.is_file():
                try:
                    items.append(json.loads(mf.read_text(encoding="utf-8")))
                except Exception:
                    pass
        return items

    def _save_manifest(self, job_id: str, data: dict):
        mf = self.jobs_dir / job_id / "manifest.json"
        data["updated_at"] = datetime.now().isoformat(timespec="seconds")
        mf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _load_manifest(self, job_id: str) -> dict:
        return json.loads((self.jobs_dir / job_id / "manifest.json").read_text(encoding="utf-8"))

    def create_job(self, raw_bytes: bytes, filename: str, preset: str, aspect: str, pose_memo: str) -> dict:
        job_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        jdir = self.jobs_dir / job_id
        jdir.mkdir(parents=True, exist_ok=True)
        raw_im = Image.open(io.BytesIO(raw_bytes))
        raw_im.save(jdir / "raw.png")
        retouched = retouch_photo(raw_im, preset_name=preset, aspect=aspect)
        retouched.save(jdir / "retouched.png")
        manifest = {
            "job_id": job_id,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "source_filename": filename,
            "retouch_preset": preset,
            "aspect": aspect,
            "pose_memo": pose_memo,
            "status": "retouched",
            "char_file": None,
            "final_file": None,
            "post": {"x_text": "", "ig_text": "", "platforms": ["x", "instagram"]},
        }
        self._save_manifest(job_id, manifest)
        return manifest

    def reretouch(self, job_id: str, preset: str):
        jdir = self.jobs_dir / job_id
        m = self._load_manifest(job_id)
        raw_im = Image.open(jdir / "raw.png")
        retouched = retouch_photo(raw_im, preset_name=preset, aspect=m.get("aspect", "4:5"))
        retouched.save(jdir / "retouched.png")
        m["retouch_preset"] = preset
        self._save_manifest(job_id, m)

    def save_final(self, job_id: str, img_bytes: bytes):
        jdir = self.jobs_dir / job_id
        Image.open(io.BytesIO(img_bytes)).save(jdir / "composed.png")
        m = self._load_manifest(job_id)
        m["final_file"] = "composed.png"
        m["status"] = "ready_for_review"
        self._save_manifest(job_id, m)

    def apply_finish(self, job_id: str, preset: str):
        jdir = self.jobs_dir / job_id
        m = self._load_manifest(job_id)
        src_name = "composed.png" if (jdir / "composed.png").is_file() else "retouched.png"
        im = Image.open(jdir / src_name)
        out = apply_subcul_finish(im, FINISH_PRESETS[preset])
        out.save(jdir / "finished.png")
        m["final_file"] = "finished.png"
        m["finish_preset"] = preset
        m["status"] = "ready_for_review"
        self._save_manifest(job_id, m)

    def update_review(self, job_id: str, status: str, x_text: str, ig_text: str):
        m = self._load_manifest(job_id)
        m["status"] = status
        m.setdefault("post", {})["x_text"] = x_text
        m["post"]["ig_text"] = ig_text
        self._save_manifest(job_id, m)


def run_server(jobs_dir: Path, port: int, open_browser: bool):
    mgr = JobManager(jobs_dir)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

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
            if parsed.path == "/api/meta":
                self._json({
                    "retouch_presets": RETOUCH_PRESETS,
                    "aspects": list(ASPECT_SIZES.keys()),
                    "api_status": get_api_status(),
                })
                return
            if parsed.path == "/api/jobs":
                self._json(mgr.list_jobs())
                return
            if parsed.path == "/api/poses":
                POSES_DIR.mkdir(parents=True, exist_ok=True)
                files = [p.name for p in sorted(POSES_DIR.glob("*.png"), key=lambda x: x.stat().st_mtime, reverse=True)]
                self._json(files)
                return
            if parsed.path.startswith("/posefile/"):
                fname = urllib.parse.unquote(parsed.path[len("/posefile/"):])
                poses_dir = POSES_DIR.resolve()
                fpath = (poses_dir / fname).resolve()
                if fpath.parent != poses_dir or not fpath.is_file():
                    self.send_error(404)
                    return
                data = fpath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if parsed.path == "/api/compose_status":
                qs = urllib.parse.parse_qs(parsed.query)
                jid = (qs.get("job_id") or [""])[0]
                jdir = mgr.jobs_dir / jid
                m = mgr._load_manifest(jid)
                log_p = jdir / "composite.log"
                tail = ""
                if log_p.is_file():
                    lines = [ln.strip() for ln in log_p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
                    tail = lines[-1] if lines else ""
                self._json({
                    "status": m.get("status"),
                    "error": m.get("composite_error", ""),
                    "log_tail": tail,
                })
                return
            if parsed.path.startswith("/jobfile/"):
                parts = parsed.path[len("/jobfile/"):].split("/", 1)
                if len(parts) != 2:
                    self.send_error(404)
                    return
                fpath = (mgr.jobs_dir / parts[0] / parts[1]).resolve()
                if not str(fpath).startswith(str(mgr.jobs_dir)) or not fpath.is_file():
                    self.send_error(404)
                    return
                data = fpath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_error(404)

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                if self.path == "/api/upload":
                    raw = base64.b64decode(req["image_b64"])
                    m = mgr.create_job(raw, req.get("filename", "photo.jpg"), req["retouch_preset"], req["aspect"], req.get("pose_memo", ""))
                    self._json(m)
                    return
                if self.path == "/api/reretouch":
                    mgr.reretouch(req["job_id"], req["preset"])
                    self._json({"ok": True})
                    return
                if self.path == "/api/gen_char":
                    m = analyze_and_generate_character(mgr.jobs_dir / req["job_id"], shot_mode=req.get("shot_mode"))
                    self._json(m)
                    return
                if self.path == "/api/use_pose":
                    jid = req["job_id"]
                    fname = req["pose_file"]
                    poses_dir = POSES_DIR.resolve()
                    src_p = (poses_dir / fname).resolve()
                    if src_p.parent != poses_dir or not src_p.is_file():
                        raise FileNotFoundError(f"ポーズファイルが見つかりません: {fname}")
                    jdir = mgr.jobs_dir / jid
                    shutil.copy2(src_p, jdir / "char_cutout.png")
                    m = mgr._load_manifest(jid)
                    m["char_file"] = "char_cutout.png"
                    m["pose_source"] = fname
                    if req.get("shot_mode") in ("scene", "selfie"):
                        m["shot_mode"] = req["shot_mode"]
                    m["status"] = "char_generated"
                    mgr._save_manifest(jid, m)
                    self._json(m)
                    return
                if self.path == "/api/compose_gpt":
                    jdir = mgr.jobs_dir / req["job_id"]
                    def _bg_worker(d: Path):
                        try:
                            composite_with_gpt(d)
                        except Exception:
                            pass
                    threading.Thread(target=_bg_worker, args=(jdir,), daemon=True).start()
                    self._json({"accepted": True, "job_id": req["job_id"]}, code=202)
                    return
                if self.path == "/api/upload_final":
                    mgr.save_final(req["job_id"], base64.b64decode(req["image_b64"]))
                    self._json({"ok": True})
                    return
                if self.path == "/api/apply_finish":
                    mgr.apply_finish(req["job_id"], req["preset"])
                    self._json({"ok": True})
                    return
                if self.path == "/api/gen_finishes":
                    jid = req["job_id"]
                    jdir = mgr.jobs_dir / jid
                    m = mgr._load_manifest(jid)
                    # composed.png が無い場合、final_file から補完
                    if not (jdir / "composed.png").is_file() and m.get("final_file") and (jdir / m["final_file"]).is_file():
                        shutil.copy2(jdir / m["final_file"], jdir / "composed.png")
                    variants = generate_finish_variants(jdir)
                    m["finish_variants"] = variants
                    sel = m.get("selected_finish") or "nofilter"
                    m["selected_finish"] = sel if sel in variants else "nofilter"
                    m["final_file"] = variants[m["selected_finish"]]
                    mgr._save_manifest(jid, m)
                    self._json(m)
                    return
                if self.path == "/api/select_finish":
                    jid = req["job_id"]
                    key = req["key"]
                    m = mgr._load_manifest(jid)
                    variants = m.get("finish_variants") or {}
                    if key not in variants:
                        raise ValueError(f"Unknown finish variant: {key}")
                    m["selected_finish"] = key
                    m["final_file"] = variants[key]
                    mgr._save_manifest(jid, m)
                    self._json(m)
                    return
                if self.path == "/api/save_completed":
                    jid = req["job_id"]
                    jdir = mgr.jobs_dir / jid
                    m = mgr._load_manifest(jid)
                    fname = m.get("final_file")
                    if not fname or not (jdir / fname).is_file():
                        raise FileNotFoundError("完成アート（合成またはフィルター済み画像）がまだありません。")
                    raw_dest = (req.get("dest_dir") or "").strip()
                    dest_dir = Path(raw_dest) if raw_dest else DEFAULT_COMPLETED_DIR
                    if not dest_dir.is_absolute():
                        dest_dir = REPO_ROOT / dest_dir
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                    stem = Path(fname).stem
                    ext = Path(fname).suffix or ".png"
                    dest_path = dest_dir / f"{jid}_{stem}_{ts}{ext}"
                    idx = 2
                    while dest_path.exists():
                        dest_path = dest_dir / f"{jid}_{stem}_{ts}_{idx}{ext}"
                        idx += 1
                    shutil.copy2(jdir / fname, dest_path)
                    self._json({"ok": True, "saved_path": str(dest_path)})
                    return
                if self.path == "/api/save_pose":
                    jid = req["job_id"]
                    jdir = mgr.jobs_dir / jid
                    m = mgr._load_manifest(jid)
                    cname = m.get("char_file") or "char_cutout.png"
                    src_p = jdir / cname
                    if not src_p.is_file():
                        raise FileNotFoundError("保存できるキャラ画像がまだありません。先にStep 2を実行してください。")
                    POSES_DIR.mkdir(parents=True, exist_ok=True)
                    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                    dest_path = POSES_DIR / f"{jid}_{ts}_cutout.png"
                    idx = 2
                    while dest_path.exists():
                        dest_path = POSES_DIR / f"{jid}_{ts}_{idx}_cutout.png"
                        idx += 1
                    shutil.copy2(src_p, dest_path)
                    self._json({"ok": True, "saved_path": str(dest_path)})
                    return
                if self.path == "/api/review":
                    mgr.update_review(req["job_id"], req["status"], req.get("x_text", ""), req.get("ig_text", ""))
                    self._json({"ok": True})
                    return
                if self.path == "/api/post_social":
                    res = post_job(mgr.jobs_dir / req["job_id"], dry_run=bool(req.get("dry_run", False)))
                    self._json(res)
                    return
                self.send_error(404)
            except Exception as e:
                self._json({"error": str(e)}, code=400)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}"
    print(f"Photo-to-Post UI (Phase C) running at {url} (jobs dir: {mgr.jobs_dir})")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description="Photo-to-Post Phase C 全自動パイプライン＆1分検品UI")
    parser.add_argument("--jobs-dir", default="jobs", help="ジョブ保存フォルダ (default: jobs)")
    parser.add_argument("--port", type=int, default=8770, help="ポート番号 (default: 8770)")
    parser.add_argument("--no-browser", action="store_true", help="自動でブラウザを開かない")
    args = parser.parse_args()
    run_server(Path(args.jobs_dir), args.port, not args.no_browser)


if __name__ == "__main__":
    main()
