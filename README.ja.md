# garmin-muse-activity-hook

[English](README.md) · **日本語**

Garmin ウォッチでアクティビティを保存した直後に、**常時稼働 PC なし**・**Raspberry Pi なし**・**ルーターのポート開放なし**・**クラウドへの Muse 認証情報保存なし** で、実際の **Meta Muse** を自動起動する構成です。

- **Connect IQ ウォッチアプリ**（`Toybox.Background.registerForActivityCompletedEvent`）が、アクティビティ保存時に HTTPS `POST /event` を 1 回送信します。
- **超ミニ Cloudflare Worker**（[`worker/`](worker/README.md)）が、書込用・読取用に分かれたトークンでイベントを一時保存します（Muse / Garmin の認証情報は一切持ちません）。
- **公式ペアリング済みの ESP32-S3**（[`esp32/`](esp32/README.md)）が、外向き HTTPS で 15 秒おきに `GET /poll` し、イベントがあれば既存の暗号化セッション（`POST /chat/stream`）で Muse へ直接送信します。
- Muse は [`gadget-garmin-personal-api`](https://github.com/meta/muse-gadget-sdk/blob/main/skills/gadget-garmin-personal-api/SKILL.md) スキルで Garmin 公式 Personal API（読み取り専用）から距離・ペース・心拍・GPS を取得し、自動で要約します。

## アーキテクチャ

```mermaid
flowchart LR
    Watch["Garmin ウォッチ (Activity Hook)"] -->|"保存時: onActivityCompleted"| GCM["Garmin Connect Mobile (4G/5G)"]
    GCM -->|"HTTPS POST /event?token=EVENT_TOKEN"| Worker["worker/ (Cloudflare Worker 郵便受け)"]
    ESP["ESP32-S3 (esp32/garmin_inbox.c)"] -->|"外向き HTTPS GET /poll (15秒)"| Worker
    ESP -->|"POST /chat/stream (メイン / サイドチャット)"| Muse["Muse"]
    Muse -->|"gadget-garmin-personal-api (読み取り専用)"| API["Garmin Connect Personal API"]
```

### ディレクトリ構成

- `source/`, `resources/`, `manifest.xml`, `monkey.jungle` — Garmin Connect IQ ウォッチアプリ
- [`worker/`](worker/README.md) — 約 180 行の Cloudflare Worker（SQLite Durable Object）
- [`esp32/`](esp32/README.md) — `meta/muse-gadget-sdk/esp32` 用ポーリング拡張

### 対応機種（`manifest.xml`）

- **Forerunner:** `fr255`, `fr255m`, `fr255s`, `fr255sm`, `fr265`, `fr265s`, `fr57042mm`, `fr57047mm`, `fr955`, `fr965`, `fr970`
- **Fenix / Epix:** `fenix7`, `fenix7s`, `fenix7x`, `fenix843mm`, `fenix847mm`, `epix2`
- **Venu / vivoactive:** `venu3`, `venu3s`, `vivoactive5`

Connect IQ `3.0.10+` の他機種も `manifest.xml` の `<iq:products>` に追加できます。

---

## セットアップ

### 1. Cloudflare Worker（郵便受け）をデプロイ

詳細は [`worker/README.md`](worker/README.md) を参照してください。

```sh
cd worker
cp wrangler.jsonc.example wrangler.jsonc
# "garmin-inbox-REPLACE-WITH-RANDOM-SUFFIX" を garmin-inbox-$(openssl rand -hex 5) などに書き換え

umask 077
printf 'EVENT_TOKEN=%s\nPOLL_TOKEN=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" > .dev.vars

npx wrangler login
npx wrangler deploy --minify --secrets-file .dev.vars
```

デプロイされた URL（`https://<your-worker>.workers.dev`）を控えます。
`worker/wrangler.jsonc` と `worker/.dev.vars` は絶対にコミットしないでください。

動作確認：

```sh
BASE="https://<your-worker>.workers.dev"
EVENT_TOKEN=$(grep '^EVENT_TOKEN=' .dev.vars | cut -d= -f2-)
POLL_TOKEN=$(grep '^POLL_TOKEN=' .dev.vars | cut -d= -f2-)

curl "$BASE/health"                                        # 200 {"ok":true}
curl -i -X POST "$BASE/event" \
  -H 'Content-Type: application/json' \
  -d '{"event":"activity_completed","sport":1}'            # 401 unauthorized

curl -i -X POST "$BASE/event" \
  -H "Authorization: Bearer $EVENT_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"event":"activity_completed","sport":1,"sub_sport":0}'  # 200 queued

curl -i "$BASE/poll" -H "Authorization: Bearer $POLL_TOKEN"    # 200 JSON (取り出し)
curl -i "$BASE/poll" -H "Authorization: Bearer $POLL_TOKEN"    # 204 空
```

### 2. ペアリング済み ESP32-S3（`muse-gadget-sdk`）にポーラーを追加

先に [Muse Gadget Web Flasher](https://meta.github.io/muse-gadget-sdk/) で ESP32-S3（例：ESP32-S3-DevKitC-1）を Muse と公式ペアリングしておきます。

次に [`esp32/README.md`](esp32/README.md) の手順で `esp32/garmin_inbox.{h,c}` を `muse-gadget-sdk/esp32/main/` に追加し、`~/.config/garmin/sdkconfig.garmin_inbox`（`chmod 600`）を設定します。

```ini
CONFIG_GARMIN_INBOX_ENABLE=y
CONFIG_GARMIN_INBOX_POLL_URL="https://<your-worker>.workers.dev/poll"
CONFIG_GARMIN_INBOX_POLL_TOKEN="<POLL_TOKEN>"
CONFIG_GARMIN_INBOX_POLL_INTERVAL_S=15

# 投稿先チャットの指定:
#   ""                      -> メインチャット
#   新しい UUID (小文字)     -> 初回通知で専用のサイドチャットを自動作成
#   既存のサイドチャット ID  -> その既存サイドチャットに投稿
CONFIG_GARMIN_INBOX_SESSION_ID=""
```

新しいサイドチャット用 UUID の生成例：

```sh
uuidgen | tr '[:upper:]' '[:lower:]'
```

ESP-IDF `v6.0.3` でビルドし、**`0x20000`（アプリ領域）だけ** を書き込むと、NVS 内の Wi-Fi 設定と Muse ペアリング情報を消さずに更新できます（コマンドは [`esp32/README.md`](esp32/README.md) を参照）。

### 3. Garmin ウォッチアプリをビルド・転送

[Garmin Connect IQ SDK](https://developer.garmin.com/connect-iq/sdk/)（SDK `9.3.1` で確認済み）と Java（Apple Silicon Mac では ARM64 OpenJDK）が必要です。

1. 署名鍵を作成（初回のみ。git には入れない）：

   ```sh
   openssl genrsa -out developer_key.pem 4096
   openssl pkcs8 -topk8 -inform PEM -outform DER -in developer_key.pem -out developer_key.der -nocrypt
   ```

2. ビルド時だけ `resources/settings/properties.xml` に `webhookUrl` と `apiToken`（`worker/.dev.vars` の `EVENT_TOKEN`）を設定：

   ```xml
   <properties>
       <property id="webhookUrl" type="string">https://<your-worker>.workers.dev/event</property>
       <property id="apiToken" type="string">YOUR_EVENT_TOKEN</property>
   </properties>
   ```

   *(コミット前に必ず空へ戻してください。)*

3. `manifest.xml` のデバイス ID でコンパイル（以下は **例として Forerunner 265 = `fr265`**）：

   ```sh
   # 例: Forerunner 265 (-d fr265)
   monkeyc -f monkey.jungle \
     -o build/activity-hook-fr265.prg \
     -d fr265 \
     -y developer_key.der \
     -w -l 3
   ```

   Apple Silicon Mac で `monkeyc` が古い Intel JDK を拾ってしまう場合は、Homebrew OpenJDK で `monkeybrains.jar` を直接呼びます：

   ```sh
   # 例: Forerunner 265 (-d fr265)
   /opt/homebrew/opt/openjdk/bin/java -jar /path/to/connectiq-sdk/bin/monkeybrains.jar \
     -f monkey.jungle -o build/activity-hook-fr265.prg -d fr265 -y developer_key.der -w -l 3
   ```

4. **データ通信対応の USB ケーブル** で接続し、生成した `.prg` を `GARMIN/Apps/` にコピーします。
   - **macOS：** 近年の Garmin ウォッチは **MTP** です。OpenMTP または `libmtp`（`mtp-folders` で `GARMIN/Apps` のフォルダ ID を確認し、`mtp-sendfile build/activity-hook-<device>.prg <folder-id>`）を使います。
   - **更新時の注意：** URL やトークンを変えた `.prg` で上書きするときは、先に `GARMIN/Apps/SETTINGS/activity-hook-<device>.SET`（あれば `.BKR` も）を削除してください。

5. **時計側で初回 1 回だけ起動（必須）：** USB を抜いたあと、時計から **Activity Hook** を 1 回開いて緑色で **`Hook OK`** と出ることを確認します。

| 画面表示 | 意味 |
|---|---|
| `Set webhookUrl` | `webhookUrl` が空（設定して再ビルドするか古い `.SET` を削除） |
| `Not registered` | `registerForActivityCompletedEvent()` が未登録 |
| `Hook OK` | フック登録済み・URL 設定済み |
| `Waiting for activity` | まだ `onActivityCompleted` の結果記録なし |
| `Sent HTTP 200` | 直近の送信が成功 |
| `Err HTTP <code>` | 直近の送信が失敗（下のトラブルシューティング参照） |

### 4. Muse 側で Garmin Personal API を接続

Muse に [`gadget-garmin-personal-api`](https://github.com/meta/muse-gadget-sdk/blob/main/skills/gadget-garmin-personal-api/SKILL.md) スキルを渡し、Personal API キーを安全に保存してください（チャット本文には貼らない）。アクティビティ保存後、約 15 秒以内に ESP32-S3 が Muse を起こし、詳細を取得して要約します。

> **注意：** Muse の Secure Credentials Store 経由でヘッダーに値を直接渡す環境では、Garmin の仕様上 `ApiKey ` の接頭辞付き（`ApiKey <キー>`）が必要な場合があります。

---

## Connect IQ シミュレーターでのテスト

シミュレーターを起動した状態で `.prg` を読み込みます（例：`fr265`）：

```sh
# 例: Forerunner 265
monkeydo build/activity-hook-fr265.prg fr265
```

メニューの **Simulation → Background Events → Activity Completed** を実行すると `onActivityCompleted` の動作を確認できます。

---

## トラブルシューティング

- **`Err HTTP -104` (`BLE_CONNECTION_UNAVAILABLE`)**: 発火時に時計と Garmin Connect が Bluetooth 接続されていません（USB を抜いた直後に起きやすい）。
- **`Err HTTP -300` (`NETWORK_REQUEST_TIMED_OUT`)**: スマホから Worker URL に到達できない、または古い `.SET` が前の URL を向いています。スマホのブラウザで `https://<your-worker>.workers.dev/health` を開いて確認してください。
- **`401 Unauthorized`**: 時計の `apiToken` と `EVENT_TOKEN`、または ESP32 の `CONFIG_GARMIN_INBOX_POLL_TOKEN` と `POLL_TOKEN` が一致していません。
- **Android の省電力設定**: Garmin Connect のバッテリー使用量を「制限なし」にしておくと、保存直後にバックグラウンド送信が安定します。
- **macOS で Connect IQ Simulator が無言で `exit=255` する**: 古いロックファイル `~/Sim-$USER` に残った PID が別プロセスに再利用されている可能性があります。シミュレーター非起動時に `~/Sim-$USER` を削除し、`open -a`（`connectiq` ラッパー）経由で起動してください。
- **ESP32-S3 で `garmin_inbox` が動かない**: `garmin_inbox.c` 先頭に `#include "sdkconfig.h"` があること、新しい Kconfig 項目を追加した際は `build-garmin-s3/sdkconfig` を削除して再構成することを確認してください。

## セキュリティ

- `worker/wrangler.jsonc`、`worker/.dev.vars`、`~/.config/garmin/sdkconfig.garmin_inbox`、`developer_key.{pem,der}`、Personal API キーはコミットしないでください。
- Worker 名にはランダム英数字を付け、`EVENT_TOKEN` と `POLL_TOKEN` は必ず別々の 256-bit トークンにしてください。
- Worker 側は定数時間比較（`timingSafeEqual`）・本文上限 2 KiB・`{"event":"activity_completed"}` 検証・レート制限（6件/分）・24時間 TTL を実装しています。Muse / Garmin の認証情報や距離・心拍・GPS データは保存しません（`sport` / `sub_sport` のみ）。

## 検証状況

- **Connect IQ シミュレーター（例：`fr265` / SDK `9.3.1`）:** `onActivityCompleted` → `POST /event`（`sport=running`）を確認済み
- **実機（例：Forerunner 265 / FW `2952`）:** `onActivityCompleted` → Garmin Connect Mobile → HTTPS `POST /event`（`sport=walking`）を確認済み
- **Cloudflare Worker（`worker/`）＋ ESP32-S3（`esp32/garmin_inbox.c`）→ 実際の Muse:** `POST /event` `200` → ESP32-S3 `GET /poll` `200`/`204` → 既存 NVS ペアリング維持のまま Muse メインチャットで `Garmin activity completed (running)` 受信を確認済み
- **Muse 経由 Garmin Personal API:** 保存済みアクティビティの取得・要約を確認済み
- **サイドチャット指定（`CONFIG_GARMIN_INBOX_SESSION_ID`）:** ESP-IDF `v6.0.3`（`esp32s3`）でビルド確認済み。非空 `session_id` を入れた実機書き込みテストはまだ未実施です。
- **`manifest.xml` の他機種:** `-l 3` ビルド確認済み（実機未検証）。

## 制限事項

- `onActivityCompleted` で取れるのは数値の `sport` / `subSport` のみです。詳細指標は同期後に Personal API などから取得します。
- サイドロード後、バックグラウンドイベントを登録するために時計上でアプリを 1 回開く必要があります。
- Connect IQ の `Toybox.BluetoothLowEnergy` は Central（クライアント）専用のため、時計単体で Muse の BLE Peripheral として直接ペアリングすることはできません。

## ライセンス

MIT License — [LICENSE](LICENSE) を参照してください。
