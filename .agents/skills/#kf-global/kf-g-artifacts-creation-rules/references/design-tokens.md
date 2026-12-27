# HTML アーティファクト共通デザイントークン

HTML 形式のアーティファクトを作成する際は、本リファレンスで定義する CSS カスタムプロパティ（`:root`）とスタイル基準をそのまま適用する。視覚的な一貫性を保ち、毎回ゼロから配色や余白を決め直す手間を省く。

## 基本方針

1. ライトテーマ基調（Slate 系ニュートラル背景・白カード）を標準とし、ページ先頭のヒーロー（`.hero`）のみダークグラデーションで締める。
1. セマンティックカラーは 5 色（Primary / Green / Amber / Red / Purple）を「本体・淡い背景（`-soft`）・枠線（`-border`）」の 3 段階セットで使う。
1. 対象サービスやプロジェクトに固有のテーマカラーがある場合は、`--primary` 系 3 トークンと `.hero` グラデーション末尾の色だけを差し替え、その他のニュートラル・余白・角丸・タイポグラフィは維持する。
1. 外部 CDN や Web フォントへの依存を避け、システムフォントとインライン `<style>` のみで完結させる。

## 標準 `:root` トークン定義

HTML の `<style>` 先頭に次の `:root` ブロックを配置する。

```css
:root {
  color-scheme: light;

  /* Surface & Background */
  --bg: #f8fafc;
  --surface: #ffffff;
  --surface-subtle: #f1f5f9;

  /* Border */
  --border: #e2e8f0;
  --border-strong: #cbd5e1;

  /* Text */
  --text: #0f172a;
  --text-muted: #475569;
  --text-light: #64748b;

  /* Primary (Blue - Default Accent) */
  --primary: #2563eb;
  --primary-soft: #eff6ff;
  --primary-border: #bfdbfe;

  /* Semantic Colors */
  --green: #059669;
  --green-soft: #ecfdf5;
  --green-border: #a7f3d0;
  --amber: #d97706;
  --amber-soft: #fffbeb;
  --amber-border: #fde68a;
  --red: #dc2626;
  --red-soft: #fef2f2;
  --red-border: #fecaca;
  --purple: #7c3aed;
  --purple-soft: #f5f3ff;
  --purple-border: #ddd6fe;

  /* Radius & Shadow */
  --radius: 12px;
  --radius-sm: 8px;
  --shadow: 0 1px 3px rgba(15, 23, 42, 0.06), 0 1px 2px rgba(15, 23, 42, 0.04);
}
```

## 背景色と文字色は必ず組で指定する

背景色だけを指定した要素は、文字色を親から継承する。淡い背景の `code` をダーク背景の `.hero` や `pre` に置くと、白背景に白文字となって読めない（オーナー指摘の実例あり）。

1. `background` を指定する規則には、同じ規則の中で `color` も指定する（`code`・バッジ・表ヘッダ・カード・コールアウトなど、文字が載る要素すべて）。
1. ダーク背景の領域（`.hero`・`pre`、自作のダークなカードなど）に置く `code` は、その領域用の背景色と文字色で上書きする。
1. 端末のテーマで色を変えない。`color-scheme: light` を `:root` に置き、`body` の背景色と文字色を明示する。`prefers-color-scheme: dark` で切り替えるなら、背景と文字の両方のトークンを組で差し替え、両テーマで確かめる。
1. 本文と `code` は、文字と背景のコントラスト比を 4.5 以上にする。

標準 CSS（`:root` の直後に置く）:

```css
body { background: var(--bg); color: var(--text); }

code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  background: var(--surface-subtle);
  color: var(--text);
  padding: 1px 5px;
  border-radius: 4px;
}
pre { background: #0f172a; color: #e2e8f0; }

/* ダーク背景の中の code */
pre code { background: none; color: inherit; padding: 0; }
.hero { background: linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #1e3a8a 100%); color: #fff; }
.hero code { background: rgba(255, 255, 255, 0.14); color: #f8fafc; }
```

`.hero` の中に白いカードを置いて `code` を載せるときは、`.hero .<カードのクラス> code` に通常の組（`--surface-subtle` ＋ `--text`）を指定し直す。

## カラーの使い分け

| トークン群 | 代表色 | 主な用途 |
| --- | --- | --- |
| `--bg` / `--surface` / `--surface-subtle` | `#f8fafc` / `#ffffff` / `#f1f5f9` | ページ背景 / セクション・カード / 表ヘッダ・コード・薄い補助領域 |
| `--border` / `--border-strong` | `#e2e8f0` / `#cbd5e1` | 標準枠線・区切り線 / 入力欄・ボタン・モックアップ外枠 |
| `--text` / `--text-muted` / `--text-light` | `#0f172a` / `#475569` / `#64748b` | 見出し・本文 / リード文・リスト説明 / ラベル・矢印・補足 |
| `--primary` 系 | `#2563eb` | 主要アクション・結論コールアウト・セクション番号・選択中タブ |
| `--green` 系 | `#059669` | After・成功・稼働中・推奨案 |
| `--amber` 系 | `#d97706` | 注意・警告・読み取り専用・検討中 |
| `--red` 系 | `#dc2626` | Before・課題・危険・エラー |
| `--purple` 系 | `#7c3aed` | 補助カテゴリ・サービス別アクセント |

### テーマカラー差し替え例

対象ドメインのテーマカラーに合わせる場合、`:root` の `--primary` 系と `.hero` グラデーション末尾だけを上書きする。

| テーマ | `--primary` | `--primary-soft` | `--primary-border` | `.hero` グラデーション末尾 |
| --- | --- | --- | --- | --- |
| 標準（青） | `#2563eb` | `#eff6ff` | `#bfdbfe` | `#1e3a8a` |
| 紫 | `#7c3aed` | `#f5f3ff` | `#ddd6fe` | `#4c1d95` |
| 緑 | `#059669` | `#ecfdf5` | `#a7f3d0` | `#065f46` |

## タイポグラフィ

- **本文フォント**: `-apple-system, BlinkMacSystemFont, "Hiragino Sans", "Hiragino Kaku Gothic ProN", "Yu Gothic", sans-serif`
- **等幅フォント**: `ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace`（`code`・URL・ID に使用）

| 要素 | サイズ | 行間・ウェイト |
| --- | --- | --- |
| `body` | `15px` | `line-height: 1.65` |
| `.hero h1` | `26px` | `line-height: 1.3`, `letter-spacing: -0.01em` |
| `section h2` | `19px` | `line-height: 1.35` |
| `h3` / モック見出し | `15px` | `font-weight: 700` |
| リード文（`p.lead`） | `14px` | `color: var(--text-muted)` |
| カード本文・表・コールアウト | `13.5px` | `color: var(--text-muted)`（表本文は `--text`） |
| 表ヘッダ・コード・ボタン | `12px` | `font-weight: 700`（`code` は通常ウェイト） |
| バッジ・KPI ラベル・小ラベル | `11px` | `font-weight: 700` |

## レイアウト・余白・角丸・影

| 要素 | 基準値 |
| --- | --- |
| ページコンテナ（`.container`） | `max-width: 1080px; margin: 0 auto; padding: 32px 20px 72px;` |
| ヒーロー（`.hero`） | `border-radius: 16px; padding: 32px 32px 28px; margin-bottom: 28px; box-shadow: 0 10px 25px rgba(15, 23, 42, 0.14);` |
| セクション（`section`） | `border-radius: var(--radius); padding: 26px 28px; margin-bottom: 22px; box-shadow: var(--shadow);` |
| カード（`.card`） | `border-radius: var(--radius-sm); padding: 16px;` |
| ダイアグラム枠（`.diagram-box`） | `background: #fafcff; border: 1px solid var(--border); border-radius: 10px; padding: 18px 14px; overflow-x: auto;` |
| モックアップ枠（`.mockup`） | `border: 1px solid var(--border-strong); border-radius: 12px; box-shadow: 0 4px 16px rgba(15, 23, 42, 0.07);` |
| グリッド間隔 | 2 カラム `gap: 16px`、3 カラム `gap: 14px`、4 カラム・KPI `gap: 12px` |
| レスポンシブ基準 | `@media (max-width: 820px)` で多カラムグリッドを `1fr` へ折り返し、`section` を `padding: 20px 18px` に縮小 |

## 基本コンポーネントの標準パターン

資料の構成要素は次のパターンを基準に組み立てる。

- **ヒーロー（`.hero`）**: `linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #1e3a8a 100%)` の上に、半透明ピルバッジ（`rgba(255, 255, 255, 0.14)`）、白見出し、`#cbd5e1` の要約文、4 列 KPI カード（`rgba(255, 255, 255, 0.08)`）を配置する。中の `code` は `.hero code`（`rgba(255, 255, 255, 0.14)` 背景＋`#f8fafc` 文字）にする。
- **セクション見出し（`.section-header`）**: 28px 四方の角丸番号バッジ（`.section-num`、`--primary-soft` 背景＋`--primary` 文字）と `h2` を横並びにし、下線で区切る。
- **カード（`.card`）**: 白背景＋`--border` を基本とし、Before/After や結論比較では `.red` / `.green` / `.blue` / `.amber` / `.purple` の `-soft` 背景＋`-border` 枠線で色分けする。
- **バッジ（`.badge`）**: `border-radius: 999px; padding: 2px 8px; font-size: 11px; font-weight: 700;` で `-soft` 背景・本体色文字・`-border` 枠線を組にする。
- **コールアウト（`.callout`）**: 左 `4px` の実線（`--primary` または `--amber`）＋`-soft` 背景＋右側角丸 `0 8px 8px 0`。
- **テーブル（`.table-wrap > table`）**: 横スクロール用ラッパーで包み、`th` は `--surface-subtle` 背景＋`--text-muted` 文字、行区切りは `--border` の下線のみ（最終行は下線なし）。
- **SVG 図解**: `.diagram-box` 内に `viewBox` 付きで配置し、`max-width: 100%; height: auto;` を指定する。SVG 内の配色も `:root` と同じカラーパレット（`#2563eb` / `#059669` / `#dc2626` / `#64748b` / `#0f172a` 等）に揃える。
