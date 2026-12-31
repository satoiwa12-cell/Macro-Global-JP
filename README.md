# MacroGlobal (GitHub Pages + Actions)

FRED API を主系に `data/global.json` / `data/jp.json` を自動更新し、GitHub Pages 上の `index.html` で閲覧する構成です。
J-Quants 無料枠（12週間遅延）は日次スコアから隔離し、`data/history_jquants.json` のみに保存します。

## 初期セットアップ（GitHubモバイル/ブラウザで完結）
1. **Settings → Secrets and variables → Actions**
   - `FRED_API_KEY`: 登録済みの FRED API キー
   - `JQUANTS_API_KEY`: 登録済みの J-Quants API キー（任意・隔離ジョブ用）
2. **Settings → Pages**
   - Source: `Deploy from a branch` / Branch: `main` / `/ (root)`
3. **Actions → Update Macro JSON → Run workflow**
   - 初回実行で `data/global.json` と `data/jp.json` が生成・検証・コミットされます。

## Android（Pydroid 3 等）でのローカル検証コマンド
```bash
python scripts/build_macro_json.py --view all --config config/macro_config.json --out-dir data
python scripts/validate_envelope.py data/global.json global
python scripts/validate_envelope.py data/jp.json jp

