# garmin-muse-activity-hook

**English** · [日本語](README.ja.md)

Trigger **Meta Muse** automatically when you save an activity on a **Garmin** watch — with **no always-on PC**, **no Raspberry Pi**, **no router port forwarding**, and **no Muse credentials stored in the cloud**.

- A tiny **Connect IQ watch app** (`Toybox.Background.registerForActivityCompletedEvent`) sends a single HTTPS `POST /event` when an activity is saved.
- A minimal **Cloudflare Worker inbox** (`worker/`) queues the event using separate write/read tokens (holds zero Muse or Garmin API credentials).
- An **ESP32-S3** already paired via [`meta/muse-gadget-sdk`](https://github.com/meta/muse-gadget-sdk) (`esp32/`) polls `GET /poll` over outbound HTTPS and forwards the event directly into Muse over its existing encrypted session (`POST /chat/stream`).
- Muse reads the full workout stats (distance, pace, heart rate, GPS) from Garmin's official read-only Personal API using [`gadget-garmin-personal-api`](https://github.com/meta/muse-gadget-sdk/blob/main/skills/gadget-garmin-personal-api/SKILL.md).

## Architecture

```mermaid
flowchart LR
    Watch["Garmin watch (Activity Hook)"] -->|"activity saved: onActivityCompleted"| GCM["Garmin Connect Mobile (4G/5G)"]
    GCM -->|"HTTPS POST /event?token=EVENT_TOKEN"| Worker["worker/ (Cloudflare Worker inbox)"]
    ESP["ESP32-S3 (esp32/garmin_inbox.c)"] -->|"outbound HTTPS GET /poll (15s)"| Worker
    ESP -->|"POST /chat/stream (main or side chat)"| Muse["Muse"]
    Muse -->|"gadget-garmin-personal-api (read-only)"| API["Garmin Connect Personal API"]
```

### Repository layout

- `source/`, `resources/`, `manifest.xml`, `monkey.jungle` — Garmin Connect IQ watch app
- [`worker/`](worker/README.md) — ~180-line Cloudflare Worker inbox (SQLite Durable Object)
- [`esp32/`](esp32/README.md) — polling add-on for `meta/muse-gadget-sdk/esp32`

### Supported watches (`manifest.xml`)

- **Forerunner:** `fr255`, `fr255m`, `fr255s`, `fr255sm`, `fr265`, `fr265s`, `fr57042mm`, `fr57047mm`, `fr955`, `fr965`, `fr970`
- **Fenix / Epix:** `fenix7`, `fenix7s`, `fenix7x`, `fenix843mm`, `fenix847mm`, `epix2`
- **Venu / vivoactive:** `venu3`, `venu3s`, `vivoactive5`

Other Connect IQ `3.0.10+` watches can be added in `manifest.xml` under `<iq:products>`.

---

## Setup

### 1. Deploy the Cloudflare Worker inbox

See [`worker/README.md`](worker/README.md) for details.

```sh
cd worker
cp wrangler.jsonc.example wrangler.jsonc
# Replace "garmin-inbox-REPLACE-WITH-RANDOM-SUFFIX" with e.g. garmin-inbox-$(openssl rand -hex 5)

umask 077
printf 'EVENT_TOKEN=%s\nPOLL_TOKEN=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" > .dev.vars

npx wrangler login
npx wrangler deploy --minify --secrets-file .dev.vars
```

Note your deployed Worker URL: `https://<your-worker>.workers.dev`.
Do not commit `worker/wrangler.jsonc` or `worker/.dev.vars`.

Quick sanity check:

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

curl -i "$BASE/poll" -H "Authorization: Bearer $POLL_TOKEN"    # 200 JSON (pops event)
curl -i "$BASE/poll" -H "Authorization: Bearer $POLL_TOKEN"    # 204 empty
```

### 2. Add polling to your paired ESP32-S3 (`muse-gadget-sdk`)

First pair your ESP32-S3 (e.g. ESP32-S3-DevKitC-1) with Muse using the [Muse Gadget Web Flasher](https://meta.github.io/muse-gadget-sdk/).

Then follow [`esp32/README.md`](esp32/README.md) to copy `esp32/garmin_inbox.{h,c}` into `muse-gadget-sdk/esp32/main/` and configure `~/.config/garmin/sdkconfig.garmin_inbox` (`chmod 600`):

```ini
CONFIG_GARMIN_INBOX_ENABLE=y
CONFIG_GARMIN_INBOX_POLL_URL="https://<your-worker>.workers.dev/poll"
CONFIG_GARMIN_INBOX_POLL_TOKEN="<POLL_TOKEN>"
CONFIG_GARMIN_INBOX_POLL_INTERVAL_S=15

# Destination chat in Muse:
#   ""                         -> main Muse chat
#   new lowercase UUID         -> creates a dedicated side chat on first event
#   existing side-chat ID      -> posts into that existing side chat
CONFIG_GARMIN_INBOX_SESSION_ID=""
```

To generate a new side-chat UUID:

```sh
uuidgen | tr '[:upper:]' '[:lower:]'
```

Build with ESP-IDF `v6.0.3` and flash **only** `0x20000` so your existing Wi-Fi and Muse pairing in NVS are preserved (full command in [`esp32/README.md`](esp32/README.md)).

### 3. Build and install the Garmin watch app

Requires the [Garmin Connect IQ SDK](https://developer.garmin.com/connect-iq/sdk/) (tested with SDK `9.3.1`) and Java (ARM64 OpenJDK on Apple Silicon Macs).

1. Create a developer signing key (first time only; keep it out of git):

   ```sh
   openssl genrsa -out developer_key.pem 4096
   openssl pkcs8 -topk8 -inform PEM -outform DER -in developer_key.pem -out developer_key.der -nocrypt
   ```

2. Temporarily set `webhookUrl` and `apiToken` (`EVENT_TOKEN` from `worker/.dev.vars`) in `resources/settings/properties.xml`:

   ```xml
   <properties>
       <property id="webhookUrl" type="string">https://<your-worker>.workers.dev/event</property>
       <property id="apiToken" type="string">YOUR_EVENT_TOKEN</property>
   </properties>
   ```

   *(Do not commit your real URL or token — restore `properties.xml` after compiling.)*

3. Compile for your watch device ID from `manifest.xml` (example below uses `fr265` for Forerunner 265):

   ```sh
   # Example: Forerunner 265 (-d fr265)
   monkeyc -f monkey.jungle \
     -o build/activity-hook-fr265.prg \
     -d fr265 \
     -y developer_key.der \
     -w -l 3
   ```

   On Apple Silicon Macs where `monkeyc` picks up an old Intel JDK, invoke `monkeybrains.jar` directly with Homebrew OpenJDK:

   ```sh
   # Example: Forerunner 265 (-d fr265)
   /opt/homebrew/opt/openjdk/bin/java -jar /path/to/connectiq-sdk/bin/monkeybrains.jar \
     -f monkey.jungle -o build/activity-hook-fr265.prg -d fr265 -y developer_key.der -w -l 3
   ```

4. Sideload the built `.prg` into `GARMIN/Apps/` over a **data-capable** USB cable.
   - **macOS:** Recent Garmin watches use **MTP**, not USB mass storage. Use OpenMTP or `libmtp` (`mtp-folders` to find the `GARMIN/Apps` folder ID, then `mtp-sendfile build/activity-hook-<device>.prg <folder-id>`).
   - **Important when updating:** Delete the old `GARMIN/Apps/SETTINGS/activity-hook-<device>.SET` (and `.BKR` if present) before copying a rebuilt `.prg` with a new URL or token.

5. **Register the hook once on the watch (required):** Unplug USB, launch **Activity Hook** once, and confirm it shows **`Hook OK`** in green.

| Screen message | Meaning |
|---|---|
| `Set webhookUrl` | `webhookUrl` property is empty (rebuild with URL or clear old `.SET`). |
| `Not registered` | `registerForActivityCompletedEvent()` has not registered yet. |
| `Hook OK` | Background event registered and URL configured. |
| `Waiting for activity` | No `onActivityCompleted` callback result recorded yet. |
| `Sent HTTP 200` | Last completed activity webhook succeeded. |
| `Err HTTP <code>` | Last webhook failed (see Troubleshooting below). |

### 4. Connect Garmin Personal API in Muse

Give Muse the [`gadget-garmin-personal-api`](https://github.com/meta/muse-gadget-sdk/blob/main/skills/gadget-garmin-personal-api/SKILL.md) skill and store your Personal API key securely (not in chat). When the watch saves an activity, the ESP32-S3 wakes Muse within ~15 seconds and Muse fetches and summarizes the full workout.

> **Note:** When using Muse's Secure Credentials Store to supply the token-exchange header directly, Garmin expects the `ApiKey ` prefix (`ApiKey <your-key>`).

---

## Testing in the Connect IQ Simulator

With the simulator open (`connectiq`), load a built `.prg` (example: `fr265`):

```sh
# Example: Forerunner 265
monkeydo build/activity-hook-fr265.prg fr265
```

Trigger **Simulation → Background Events → Activity Completed** to test firing `onActivityCompleted`.

---

## Troubleshooting

- **`Err HTTP -104` (`BLE_CONNECTION_UNAVAILABLE`)**: The watch was not connected to Garmin Connect over Bluetooth when the event fired (common right after unplugging USB).
- **`Err HTTP -300` (`NETWORK_REQUEST_TIMED_OUT`)**: The Worker URL is unreachable from the phone, or an old `.SET` file still points to a previous URL. Check `https://<your-worker>.workers.dev/health` from your phone's browser.
- **`401 Unauthorized`**: `apiToken` in the watch app does not match `EVENT_TOKEN`, or `CONFIG_GARMIN_INBOX_POLL_TOKEN` does not match `POLL_TOKEN`.
- **Android battery optimization**: Set Garmin Connect to *Unrestricted* background usage so webhooks fire promptly after saving.
- **Connect IQ Simulator exits silently with code `255` on macOS**: Check for a stale lock file at `~/Sim-$USER` containing an old PID reused by another process. Remove `~/Sim-$USER` while no simulator is running and launch `ConnectIQ.app` via `open -a`.
- **ESP32-S3 firmware does not run `garmin_inbox`**: Make sure `#include "sdkconfig.h"` is present at the top of `garmin_inbox.c` and delete `build-garmin-s3/sdkconfig` when adding new Kconfig options.

## Security Notes

- Never commit `worker/wrangler.jsonc`, `worker/.dev.vars`, `~/.config/garmin/sdkconfig.garmin_inbox`, `developer_key.{pem,der}`, or Personal API keys.
- Use a random Worker name and two separate 256-bit tokens (`EVENT_TOKEN` and `POLL_TOKEN`).
- The Worker enforces `crypto.subtle.timingSafeEqual`, a 2 KiB payload cap, `{"event":"activity_completed"}` validation, a 6 req/min rate limit, and a 24-hour TTL. It stores no Muse or Garmin credentials and no workout metrics (only `sport` and `sub_sport` IDs).

## Verification Status

- **Connect IQ Simulator (example: `fr265`, SDK `9.3.1`):** Verified `onActivityCompleted` → `POST /event` (`sport=running`).
- **Real hardware (example: Forerunner 265, FW `2952`):** Verified `onActivityCompleted` → Garmin Connect Mobile → HTTPS `POST /event` (`sport=walking`).
- **Cloudflare Worker inbox (`worker/`) + ESP32-S3 (`esp32/garmin_inbox.c`) → live Muse:** Verified end-to-end (`POST /event` `200` → ESP32-S3 `GET /poll` `200`/`204` → Muse main chat received `Garmin activity completed (running)` while preserving existing NVS pairing).
- **Garmin Personal API in live Muse:** Verified retrieving and summarizing saved activities via `gadget-garmin-personal-api`.
- **Side-chat routing (`CONFIG_GARMIN_INBOX_SESSION_ID`):** Build verified with ESP-IDF `v6.0.3` (`esp32s3`); flashing with a non-empty `session_id` has not yet been tested on hardware.
- **Other devices in `manifest.xml`:** Build verified with `-l 3`; not yet tested on hardware.

## Limitations

- `onActivityCompleted` supplies only numeric `sport` and `subSport` IDs. Detailed metrics must be fetched from Garmin Connect after sync (e.g. via the Personal API).
- The watch app must be opened once after sideloading to register the background event.
- Garmin Connect IQ `Toybox.BluetoothLowEnergy` is central-only, so the watch cannot pair directly as a Muse BLE peripheral.

## License

MIT License — see [LICENSE](LICENSE).
