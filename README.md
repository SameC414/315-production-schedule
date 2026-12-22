# 【非公式】315 PRODUCTION SCHEDULE

アイドルマスター SideM の3公式サイトから予定を自動取得・重複統合し、スマートフォンでも見切れずに閲覧できる非公式スケジュールカレンダーです（**案B：アジェンダ連動 × インライン展開・モーダル廃止**）。

- **公開URL（GitHub Pages）：** https://samec414.github.io/315-production-schedule/
- **自動更新（GitHub Actions）：** 毎日3回（JST `00:15` / `12:15` / `18:15`）＋ Actions タブから手動実行可能

## 取得元公式サイト（3サイト）

1. **アイマス ポータル**（`idolmaster-official.jp/schedule` 公開API）
2. **Lantis 公式**（`releaseinfo/`・`event/`・`radio/`）
3. **315 PASSION CONTENTS / ASOBI STORE**（`info/list/`）

## 主な機能

- **先頭の1週間前アラートバー**（終了・締切が1週間以内の期間イベント／チケット受付、および開催1週間以内のライブ関連予定を自動集約・開閉可）
- **ライブチケット受付・抽選期間の自動登録**（アイマス ポータルのお知らせ記事から抽選先行・一般発売・配信チケットの期間を自動抽出し、受付ページ直リンク付きで期間イベント登録。カレンダー上に「締切」バッジ表示）
- **重複統合 ON/OFF 切替**（削減件数をリアルタイム表示、端末保存）
- **インライン元記事アコーディオン**（モーダル不使用のためスマホ・Googleサイト埋め込みでも下端が見切れない）
- **手動の統合解除 / 再統合 / 類似候補の手動統合**（`localStorage` 保存）
- **全期間キーワード検索**（単日予定＋期間イベント・チケット受付を横断検索）、サイト別・カテゴリ別・★お気に入り絞り込み
- **開催中の期間イベント・チケット受付一覧**（残り日数バッジ・Googleカレンダー追加リンク付き）
- **1タップ公式リンク**（ハッシュ差分重複除去済、チケット受付直リンク優先）、Googleカレンダー追加リンク、`.ics` 書き出し（単体／表示月／お気に入り）、JSON書き出し

## Googleサイトへの埋め込み

Googleサイト編集画面で **「挿入 → 埋め込み → URLによる埋め込み」** に公開URLを貼り付けてください。

```text
https://samec414.github.io/315-production-schedule/
```

## 重複統合ロジックの概要

同じ日付の単日予定を対象に Union-Find でクラスタリングします。

1. **URL一致 / 品番一致**（スコア `1.00`）：固有URLまたは `LACA-` / `LACM-` / `LABX-` 品番が一致
2. **公式連動ルール**（スコア `0.95`）：同日の「アイドルたちの1コマ」更新、定例「315プロNight!」、同日の「公開録音イベント」
3. **表記正規化＋文字 bigram Dice 係数**（`>= 0.80` 自動統合、`0.60〜0.79` 類似候補として手動統合ボタン表示）

## ローカル実行

```bash
# 予定データの再取得（data/schedules.json を更新）
python3 scripts/fetch_schedules.py
```

## ファイル構成

- `index.html` — 本番Webアプリ（CDN非依存）
- `assets/styles.css` — 事前コンパイル済み Tailwind CSS
- `data/schedules.json` — 自動更新される予定データJSON
- `scripts/fetch_schedules.py` — 3公式サイト取得スクリプト（動的ローリング期間）
- `.github/workflows/update-and-deploy.yml` — 定期取得＆GitHub Pagesデプロイ用ワークフロー
