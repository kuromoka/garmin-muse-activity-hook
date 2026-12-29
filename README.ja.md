# garmin-muse-activity-hook

[English](README.md) · **日本語** · [AGENTS.md（エージェント向け手順書）](AGENTS.md)

Garmin ウォッチでアクティビティを保存した直後に、**常時稼働 PC なし**・**ポート開放なし**・**クラウドへの Muse 認証情報保存なし** で、実際の **Meta Muse** から自動で振り返り要約を受け取る仕組みです。

```mermaid
flowchart LR
    Watch["Garmin ウォッチ (Activity Hook)"] -->|"onActivityCompleted"| GCM["Garmin Connect Mobile"]
    GCM -->|"HTTPS POST /event"| Worker["Cloudflare Worker (worker/)"]
    ESP["ESP32-S3 (esp32/)"] -->|"外向き HTTPS GET /poll"| Worker
    ESP -->|"POST /chat/stream"| Muse["Muse (メイン / サイドチャット)"]
    Muse -->|"gadget-garmin-personal-api"| API["Garmin Connect Personal API"]
```

## 構成

| パス | 役割 |
|---|---|
| `source/`, `resources/`, `manifest.xml` | 最小構成の Connect IQ ウォッチアプリ（保存時に 1 回だけ POST） |
| [`worker/`](worker/) | 送信・受信用にトークンを分けた超ミニ Cloudflare Worker 郵便受け |
| [`esp32/`](esp32/) | ペアリング済み [`meta/muse-gadget-sdk`](https://github.com/meta/muse-gadget-sdk) ESP32-S3 用ポーラー |
| [`AGENTS.md`](AGENTS.md) | AI エージェント向けの詳細手順・OS 別コマンド・安全ルール |

## 必要なもの

- Connect IQ `3.0.10+` 対応 **Garmin ウォッチ**（`manifest.xml` に 20 機種を登録済み。例：`fr265`、`fr965`、`fenix7`、`venu3`、`vivoactive5`）
- [Muse Gadget Web Flasher](https://meta.github.io/muse-gadget-sdk/) で Muse とペアリング済みの **ESP32-S3**（例：ESP32-S3-DevKitC-1）
- **Cloudflare** アカウント（無料枠でOK）
- [`gadget-garmin-personal-api`](https://github.com/meta/muse-gadget-sdk/blob/main/skills/gadget-garmin-personal-api/SKILL.md) で Muse に接続する **Garmin Connect Personal API キー**（読み取り専用）
- 初回セットアップ用の PC（**macOS / Linux / Windows** のいずれか）

## 全体手順（4 ステップ）

1. **Worker をデプロイ（`worker/`）:** `wrangler.jsonc.example` を `wrangler.jsonc` にコピーしてランダムな名前に変え、`.dev.vars` に別々の `EVENT_TOKEN` / `POLL_TOKEN` を生成して `npx wrangler deploy --minify --secrets-file .dev.vars` を実行します。
2. **ESP32-S3 にポーラーを追加（`esp32/`）:** `garmin_inbox.{h,c}` を `muse-gadget-sdk/esp32/main/` に追加し、Worker の `/poll` URL・`POLL_TOKEN`・お好みで `CONFIG_GARMIN_INBOX_SESSION_ID`（空＝メインチャット／新規 UUID＝専用サイドチャット自動作成）を設定します。**ESP-IDF `v6.0.3`** でビルドし、**アプリ領域（`0x20000`）だけ** 書き込めばペアリングは消えません。
3. **ウォッチアプリをビルドして転送:** 署名鍵を作り、対象デバイス ID（例：`fr265` = Forerunner 265）向けに `/event` URL と `EVENT_TOKEN` を入れてビルドし、`GARMIN/Apps/` へコピーします。USB を抜いたら時計で **Activity Hook を 1 回開いて `Hook OK`** を確認します。
4. **テスト:** 短いウォークやランを開始 → 停止 → 保存します。約 15 秒以内に Muse へイベントが届き、最新アクティビティを要約してくれます。

| OS | ウォッチへの転送方法 | ESP32 シリアルポート |
|---|---|---|
| **macOS** | MTP（OpenMTP または `libmtp`） | `/dev/cu.usbmodem*` または `/dev/cu.usbserial*` |
| **Linux** | MTP（`mtp-tools` / ファイルマネージャー）またはマスストレージ | `/dev/ttyACM*` または `/dev/ttyUSB*` |
| **Windows** | エクスプローラー（`GARMIN/Apps/`） | `COMx` |

> **AI エージェントでセットアップする場合:** OS 別の正確なコマンド、編集箇所、トラブルシューティング、秘密情報ルールは [`AGENTS.md`](AGENTS.md) を参照させてください。

## 検証状況

- **外出先（5G+）エンドツーエンド:** 実機 Forerunner 265 → Garmin Connect Mobile → Cloudflare Worker → ESP32-S3 → 専用サイドチャット → Garmin Personal API まで実機確認済み
- **シミュレーター（例：`fr265`、Connect IQ SDK `9.3.1`）:** `onActivityCompleted` → `POST /event` 確認済み
- **`manifest.xml` の他機種:** `-l 3` ビルド確認済み（実機未テスト）

## Muse の分析内容をカスタマイズする

時計と Worker が送るのは **種別名（`running` / `walking` 等）だけ** です。通知を受けた **Muse 自身が Garmin Connect Personal API から睡眠・Body Battery・HRV・ストレス・過去履歴・VO2 Max・元 `.FIT` ファイルなどを取得** します。

カスタマイズ方法は 2 通りあります：

1. **チャット側で指定（焼き直し不要）:** 専用サイドチャットに「今後この通知が来たらこの形式で分析して」と伝えておきます（コピペ例は [`AGENTS.md`](AGENTS.md#customizing-the-analysis-prompt) に収録）。
2. **ESP32 設定で指定:** `~/.config/garmin/sdkconfig.garmin_inbox` の `CONFIG_GARMIN_INBOX_PROMPT` にテンプレート（`{sport}` が種別名に置換されます）を書いて再ビルド・`0x20000` のみ書き込みます。

## セキュリティと制限

- `worker/wrangler.jsonc`、`worker/.dev.vars`、`~/.config/garmin/sdkconfig.garmin_inbox`、`developer_key.{pem,der}`、API キーはコミットしないでください。
- `worker/` には **Muse / Garmin の認証情報** も **距離・心拍・GPS データ** も保存されません（`sport` / `sub_sport` のみ）。
- `onActivityCompleted` で届くのは数値の `sport` / `subSport` だけです。詳細データは同期後に Personal API から取得します。
- Connect IQ の BLE は Central 専用のため、時計単体で Muse の BLE Peripheral として直接ペアリングすることはできません。

## ライセンス

MIT License — [LICENSE](LICENSE) を参照してください。
