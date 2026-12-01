# Tools（自作仕上げ・差分処理・検品スクリプト）

「仮想イラストレーターの最終仕上げ工程」と「立ち絵・差分の量産処理」を自動化するツール群を配置する。

## 実装済みツール

- **[style_curator.py](./style_curator.py)**：参考画像フォルダをブラウザで高速仕分け（Seed / Keep / Effect / Reject ＋ タグ・メモ）し、`curation_result.json` に自動保存するツール。Python標準ライブラリのみで動作。
  ```bash
  cd photo2d-composer
  python tools/style_curator.py --dir owner/ref --out owner/curation_result.json
  ```
- **[subcul_finish.py](./subcul_finish.py)**：2Dイラスト＆実写合成向けのポストプロセスツール。くすみ低彩度トーン（暗赤アクセントのみ保護）・外周RGB色収差・フィルムグレイン・マットリフトをCLIまたはBefore/Afterスライダー付きWeb UIで適用する。
  ```bash
  # CLI適用
  python tools/subcul_finish.py --input raw.png --output fin.png --preset seed_lofi
  # リアルタイム比較Web UI
  python tools/subcul_finish.py --serve --dir output/completed
  ```
- **[chromakey_cutout.py](./chromakey_cutout.py)**：Nano Banana の G/B クロマキー背景（`#00FF00` / `#0000FF`）から白衣装を1pxも抜かずに極細の毛先・ループ内側まで完全透過＋デスピルするツール。
  ```bash
  python tools/chromakey_cutout.py --input green_char.png --output cutout.png --key green
  ```
- **[photo_retouch.py](./photo_retouch.py)**：スマホ撮影の生写真を「実写＋キャラ系アートスタイル（夜道青緑・曇天廃社・リミナル街角）」へ自動レタッチ＆比率クロップするツール。
  ```bash
  python tools/photo_retouch.py --input raw.jpg --output retouched.png --preset night_vending_teal --aspect 4:5
  ```
- **[photo_to_post_ui.py](./photo_to_post_ui.py)**：モバイル対応の写真アップロード → 自動レタッチ → Geminiキャラ自動生成（グリーンバック→クロマキー透過）→ GPT実写合成 → フィルター仕上げ → 1分検品 → X/Instagram自動ポスト（Upload-Post API）の一気通貫ダッシュボード。
  ```bash
  # .env.example を .env にコピーして APIキーを設定してから起動
  python tools/photo_to_post_ui.py --port 8770
  ```
- **[pipeline_runner.py](./pipeline_runner.py)**：Gemini REST API（構図解析＆グリーンバック生成→クロマキー抜き）＆ OpenAI Images Edit API（実写背景合成）のゼロ依存ランナー。
- **[social_poster.py](./social_poster.py)**：Upload-Post API 経由の X / Instagram 自動投稿クライアント（`status == "approved"` 必須の安全ガード＆`--dry-run` 対応）。
- **[setup_composite_skill.py](./setup_composite_skill.py)**：`skills/photo-character-composite/` を ZIP 化して OpenAI Hosted Skills に登録し、`output/photo-composite-api.json` を生成するセットアップヘルパー。

## 実装予定ツール（Phase 2〜3で順次追加）

1. **カラー統一・ポストプロセスツール**（限定パレット調整 / LUT / グラデーションマップ / 肌色・彩度統一）
2. **表情差分アラインメント＆切り抜きツール**（基準立ち絵との顔位置ズレ自動補正・目口眉パーツ切り出し）
3. **透過・エッジクリーンアップツール**（立ち絵背景透過・フリンジ除去）
4. **サムネ視認性・比較プレビュー生成ツール**（縮小確認・Before/After比較HTML出力）
