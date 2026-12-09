---
name: kf-g-artifacts-creation-rules
description: Mandatory authoring, design-token, and workflow rules for creating artifacts (HTML documents, reports, specs, visual summaries, and standalone deliverables). Always use this skill before drafting, revising, or archiving any artifact to follow the visual-first layout with diagrams/tables/screenshots, plain high-school-level Japanese vocabulary, short concise sentences, shared HTML design tokens (references/design-tokens.md), and the local HTML artifact workflow (~/artifacts placement, sequential filename reservation, Tailscale viewer URL linking, and post-task archiving).
---

# kf-g-artifacts-creation-rules

artifacts（HTML 資料、設計メモ、調査レポート、比較資料などの成果物）を作成・修正する際に参照する作成基準。

「頑張って読む長文」ではなく、「パッと見で全体がつかめる資料」を作ることを目的とする。

## 3 つの基本原則

### ビジュアル重視（テキストは最小限）

文章だけで説明しようとしない。視線を動かすだけで要点が頭に入る構成を優先する。

- 構造・流れ・比較・数値は、文章ではなく図表やレイアウトに置き換える。
- カード、2 カラム比較、ステップ図、比較表、SVG 図解、チャート、スクリーンショットを積極的に使う。
- 画面や UI の説明では、文章で長々と描写せず、スクリーンショットやワイヤーフレーム図を載せる。
- 1 画面に文字がぎっしり詰まらないよう、余白・見出し・アイコン・色分けで情報の塊を作る。

### 高校生に伝わる語彙

専門知識がなくても読める平易な言葉を選ぶ。背伸びした表現や不必要なカタカナ語を避ける。

- 難しい熟語や業界スラングは、日常で使うわかりやすい言葉に言い換える。
  - 悪い例: 「冪等性を担保しつつ非同期ポーリングで差分を検知する」
  - 良い例: 「何度実行しても同じ結果になるようにし、一定時間ごとに裏側で新しいファイルを探す」
- 技術用語や固有名詞がどうしても必要な場合は、初出時に短い補足（括弧書きなど）を添える。
  - 例: `ローカルストレージ（ブラウザ内の保存領域）`
- 抽象的な説明より、具体的な例や操作イメージで伝える。

### 1 文を短く、簡潔に

1 つの文に複数の内容を詰め込まない。読み手が息継ぎせずに理解できる長さを保つ。

- 1 文の目安は 40〜60 文字程度に抑える。
- 3 行以上続く段落は避け、箇条書き（Bullet list）や番号付きリスト（Num list）に分解する。
- 接続詞（「〜であり、さらに〜するため、〜となる」）で繋げず、文を切るかリスト化する。
- 見出しと短いリスト（または表）の組み合わせを基本形にする。

## テキストを図表に置き換える目安

文章で書き始めたら、次のどれかに置き換えられないか確認する。

| 伝えたい内容 | 優先する表現 |
| --- | --- |
| 案やツールの違い | 比較表・2 カラムカード |
| 作業の流れ・手順 | 番号付きリスト・ステップ図・フロー図（SVG / Mermaid） |
| フォルダやシステムの構成 | 構成図・ツリー図 |
| 数値・割合・推移 | KPI カード・グラフ・バー表示 |
| 画面レイアウト・操作感 | スクリーンショット・簡易モック図 |
| 重要な注意点・結論 | 強調ボックス（コールアウト） |

## 書き換え例

**避ける例（長い段落・難しい語彙・図なし）:**
> 本システムはローカル環境上でマルチスレッド HTTP サーバーを常駐稼働させ、ディレクトリ配下の静的アセットをパストラバーサル対策を施しつつ非同期 API 経由で取得し、クライアント側ではリサイズ可能な 2 ペインレイアウトとローカルストレージによる永続化、さらにモバイル端末向けにはトランジション付きドロワーナビゲーションを提供する。

**目指す例（短い文・平易な語彙・リスト化＋図解前提）:**
> Mac Studio で動く、ローカル HTML 閲覧ツール。
>
> - **PC 画面**: 左にファイル一覧、右にページ本体を並べて表示する。境界のドラッグで幅を変えられる。
> - **スマホ画面**: 左メニューを隠し、ボタンで出し入れする。ページを選ぶと自動で閉じて全画面になる。
> - **安全対策**: 指定フォルダ以外のファイルは開けない仕組みにする。
>
> （ここに PC / スマホの画面構成図を並べて配置する）

## HTML デザイントークンとスタイル基準

HTML 形式のアーティファクトでは、毎回配色や余白を独自に組まず、共通のデザイントークン（CSS カスタムプロパティ・タイポグラフィ・余白・基本コンポーネント）を適用する。

- **詳細リファレンス**: [references/design-tokens.md](references/design-tokens.md) — HTML を書き始める前に必ず開き、標準 `:root` 定義・カラー使い分け・タイポグラフィ・レイアウト基準を参照する。
- **テーマカラー上書き**: サービス固有のテーマカラーがある場合は、`--primary` 系 3 トークンと `.hero` グラデーション末尾のみ差し替え、その他のトークンは維持する。

## HTML アーティファクトの配置・命名・運用手順

HTML 形式のアーティファクトを作成する場合は、次の運用ルールに従う。

### 配置先と命名規則

- **作業中・新規作成時**: `~/artifacts/` 直下に配置する。
- **ファイル名**:
  - 単一: `{01始まりの2桁連番}_{テーマ名}.html`（例: `01_API設計調査.html`）
  - 同一タスクで複数: `{親連番}-{子連番}_{テーマ名}.html`（例: `02-1_競合比較.html`, `02-2_アーキテクチャ図.html`）
- **採番基準**: `~/artifacts/` 直下と当月 `~/artifacts/YYYY/MM/` 配下の最大親連番 + 1（月ごとリセット、日付プレフィックスなし）。

### 作成開始時の連番先取り（必須）

他セッションとの番号重複を防ぐため、作成を決めた時点でまず `reserve.py` を実行して空ファイルを作成する。

```sh
# 単一ファイル予約
python3 ~/projects/coding-ai/viewer/scripts/reserve.py <テーマ名>

# 同一タスクで複数予約（NN-1, NN-2, ...）
python3 ~/projects/coding-ai/viewer/scripts/reserve.py <テーマ1> <テーマ2>

# 既存親連番に子連番を追加
python3 ~/projects/coding-ai/viewer/scripts/reserve.py --parent <親番号> <テーマ名>
```

予約された空ファイルに対して HTML を書き込む。

### ユーザーへのリンク提示

HTML アーティファクトを作成・更新したときは、回答の先頭あたりに Tailscale 経由のビューワー直接リンクを含める。

- トップ直下: `https://coding-ai-viewer.tailb3cfd6.ts.net/?file=<URLエンコード済みファイル名>`
- アーカイブ済み: `https://coding-ai-viewer.tailb3cfd6.ts.net/?file=YYYY%2FMM%2F<URLエンコード済みファイル名>`

### タスク完了後のアーカイブ

タスクが完了したら、作成した HTML を `archive.py` で `~/artifacts/YYYY/MM/` 配下へ移動する（日ディレクトリは作らない）。

```sh
python3 ~/projects/coding-ai/viewer/scripts/archive.py <ファイル名> [<ファイル名2> ...]
```

## 作成前・提出前チェックリスト

- ページをパッと見ただけで、何の資料か・結論は何かがわかるか
- 文章だけで説明している箇所を、図・表・レイアウト・スクショに置き換えられないか
- 高校生が読んで意味が止まる専門用語や言い回しが残っていないか
- 1 文が長すぎないか（3 行以上の塊になった段落がないか）
- Bullet list・Num list・表を使って、ひと目でスキャンできる形になっているか
- HTML 形式の場合、[references/design-tokens.md](references/design-tokens.md) の共通デザイントークン（配色・タイポグラフィ・余白・レスポンシブ基準）に沿っているか
- 認証・秘密や鍵の置き場・権限などセキュリティが絡む資料は、人へ出す前に `kf-g-security-independent-audit-rules` の別エージェント監査と指摘の改善を済ませ、監査の結果を載せたか（この「監査」欄は `kf-g-artifacts-sanitize` を当てても残す）
- 必要に応じて `kf-g-artifacts-sanitize` も適用し、会話のやり取りや制作過程のメモが紛れ込んでいないか
