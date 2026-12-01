# Photo2D Composer

**Real-world photo background × 2D character compositing pipeline — from photo retouching and chroma-key character generation to physically grounded compositing and 4-way finish comparison.**

実写写真に2Dキャラクターを自然に溶け込ませる、**「実写背景レタッチ → クロマキーキャラ生成＆自動透過 → 接点・環境光・2層影を合わせた実写合成 → 4種仕上げ比較＆SNS投稿（1分検品）」** までを一気通貫で回すオープンソース・ツールキットです。

### Showcase / 合成サンプル

**Scene Mode（通常シーン合成：接地・落ち影・環境光合わせ）**
![Scene Mode Showcase](assets/showcase_scene.jpg)

**Selfie Mode（自撮りアップ合成 ＋ アナログ仕上げ）**
![Selfie Mode Showcase](assets/showcase_selfie.jpg)

---

## Key Features / 主な機能

1. **Style Curator (`tools/style_curator.py`)**
   * 参考画像をブラウザ上で高速仕分け（`Seed / Keep / Effect / Reject`）し、「残した絵 vs 弾いた絵」の差分から画風DNAとNG境界を言語化。
2. **Photo Retouch Engine (`tools/photo_retouch.py`)**
   * スマホ撮影の生写真を、2Dキャラが溶け込むアート背景へ数式レタッチ（CineStill 800T風ハレーション・色相圧縮・選択的レンズボケ・曇天リミナル・レタッチなし）。
3. **Chroma-Key Character Pipeline (`tools/pipeline_runner.py` + `tools/chromakey_cutout.py`)**
   * 写真の構図・光源を自動解析 → 2枚参照（画風原液＋三面図シート）でグリーンバック（`#00FF00`）生成 → VFX方式の色差キー＆デスピルで白衣装・細い毛先まで完全透過。
   * **通常（背景空間に配置） / 自撮り（スマホ顔アップ）** の2モード切替、および `output/poses/` からの既存ポーズ再利用（Gemini課金ゼロ）に対応。
4. **Photo-Character Compositing (`tools/photo_composite_api.py` + `skills/photo-character-composite/`)**
   * OpenAI Hosted Skills（Responses API）を用いて、体重がかかる接点合わせ・無灯火基準の環境光露出・光源面リムライト・2層影（接触影＋落ち影）・前後遮蔽まで自動で実写合成。
5. **4-Way Finish Comparison & Human-in-the-Loop UI (`tools/photo_to_post_ui.py` + `tools/subcul_finish.py`)**
   * 合成後に **No Filter / `tachie_clean` / `subtle_analog` / `seed_lofi`** の4種を一括生成して横並び比較 → クリックで採用画像を選択 → ローカル保存、または1分検品承認後に **Upload-Post API** (`tools/social_poster.py`) で X / Instagram へ投稿。

---

## Quick Start / セットアップ

### Prerequisites / 前提条件
* Python 3.10+
* **Gemini API Key**（画像生成モデルの利用には Google AI Studio 側での Billing 有効化が必要です）
* **OpenAI API Key**（実写合成 Hosted Skill を利用する場合）
* **Upload-Post API Key**（任意：X / Instagram 自動投稿を使う場合）

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure `.env` & Character Profile
```bash
cp .env.example .env
# .env に GEMINI_API_KEY / OPENAI_API_KEY 等を記入
```

次に、ご自身のキャラクター参照画像2枚を配置し、`illustrators/sample-character/profile.json` を編集します：
* `illustrators/sample-character/references/style_master.png`（画風・線画の基準1枚）
* `illustrators/sample-character/references/character_sheet.png`（全身・三面図キャラクターシート）

### 3. Register the OpenAI Hosted Skill (初回1回のみ)
```bash
python tools/setup_composite_skill.py
```
※これにより `skills/photo-character-composite/` がご自身の OpenAI アカウントへ登録され、`output/photo-composite-api.json` がローカル生成されます（`.gitignore` 対象）。

### 4. Launch Photo-to-Post Web UI
```bash
python tools/photo_to_post_ui.py --port 8770
```
ブラウザで `http://127.0.0.1:8770/` を開いて、写真アップロード → レタッチ → キャラ生成（または既存ポーズ選択）→ GPT実写合成 → 4種仕上げ比較 → 保存／投稿まで操作できます。

---

## Repository Structure / ディレクトリ構成

```text
photo2d-composer/
├── README.md
├── LICENSE                            # MIT License
├── requirements.txt                   # Pillow, numpy, requests
├── .env.example
├── docs/
│   ├── 01_methodology_overview.md     # 仮想イラストレーター構築の4層メソッド
│   ├── 02_commercial_safety_rules.md  # 商業利用・権利クリーン運用ガイドライン
│   ├── 03_photo_to_post_pipeline_spec.md
│   └── 04_photo_retouch_research.md   # 実写×2Dキャラ向け写真レタッチ研究
├── skills/
│   ├── virtual-illustrator-builder/   # 仮想イラストレーター構築 Agent Skill
│   └── photo-character-composite/     # 実写背景合成スキル（OpenAI Hosted Skill対応）
├── tools/
│   ├── photo_to_post_ui.py            # 統合Web UI（アップロード〜1分検品・4種比較）
│   ├── pipeline_runner.py             # Gemini構図解析＆生成 ＋ GPT合成ランナー
│   ├── photo_retouch.py               # 実写背景レタッチ（CineStillハレーション・色相圧縮等）
│   ├── chromakey_cutout.py            # G/Bクロマキー高精度透過＆デスピル
│   ├── subcul_finish.py               # ポストプロセス仕上げ＆Before/AfterスライダーUI
│   ├── style_curator.py               # Keep / Reject 高速仕分け Web UI
│   ├── photo_composite_api.py         # OpenAI Hosted Skill 登録＆実行クライアント
│   ├── setup_composite_skill.py       # Hosted Skill 初回登録ワンコマンドヘルパー
│   └── social_poster.py               # Upload-Post API 経由 X / Instagram 投稿クライアント
└── illustrators/
    └── sample-character/
        └── profile.json               # キャラクター設定テンプレート
```

---

## License

MIT License — see [LICENSE](./LICENSE).
