# garmin-muse-activity-hook

A minimal **Garmin Connect IQ** watch app and Python webhook receiver that sends a single HTTP `POST` whenever an activity is saved on the watch (`Toybox.Background.registerForActivityCompletedEvent`).

### Supported devices (`manifest.xml`)

- **Forerunner:** `fr255`, `fr255m`, `fr255s`, `fr255sm`, `fr265`, `fr265s`, `fr57042mm`, `fr57047mm`, `fr955`, `fr965`, `fr970`
- **Fenix / Epix:** `fenix7`, `fenix7s`, `fenix7x`, `fenix843mm`, `fenix847mm`, `epix2`
- **Venu / vivoactive:** `venu3`, `venu3s`, `vivoactive5`

Other Connect IQ `3.0.10+` watches can be added in `manifest.xml` under `<iq:products>`.

- No watch face changes
- No Data Field slot
- No polling timer (fires only when an activity is completed)
- No bundled images or third-party avatar assets

Open the app once after installing to register the background hook. After that it stays closed and notifies your webhook whenever an activity finishes.

Pair it with [`meta/muse-gadget-sdk`](https://github.com/meta/muse-gadget-sdk)'s [`gadget-garmin-personal-api`](https://github.com/meta/muse-gadget-sdk/blob/main/skills/gadget-garmin-personal-api/SKILL.md) skill so Muse gets notified right after a run and reads the full workout stats (distance, pace, heart rate, GPS) from Garmin's official Personal API.

## Architecture

Two forwarding options are included — pick whichever matches your hardware:

### Option A: PC-free 24/7 (Cloudflare Worker + ESP32-S3) — *recommended*

No always-on PC, no Raspberry Pi, no router port forwarding, and **no Muse credentials stored in Cloudflare**.

```mermaid
flowchart LR
    Watch["Garmin watch (Activity Hook)"] -->|"onActivityCompleted"| GCM["Garmin Connect Mobile (4G/5G)"]
    GCM -->|"HTTPS POST /event?token=EVENT_TOKEN"| Worker["worker/ (Cloudflare Worker inbox)"]
    ESP["ESP32-S3 (esp32/garmin_inbox.c)"] -->|"outbound HTTPS GET /poll (15s)"| Worker
    ESP -->|"POST /chat/stream (main or side chat)"| Muse["Muse"]
    Muse -->|"gadget-garmin-personal-api"| API["Garmin Connect Personal API"]
```

- [`worker/`](worker/README.md) — ~180-line Cloudflare Worker (SQLite Durable Object) with separate `EVENT_TOKEN` / `POLL_TOKEN`
- [`esp32/`](esp32/README.md) — small `muse-gadget-sdk` add-on that polls `/poll` and forwards events over your already-paired ESP32-S3 session
- Configurable destination via `CONFIG_GARMIN_INBOX_SESSION_ID`:
  - `""` (empty) → main Muse chat
  - New UUID (`uuidgen | tr '[:upper:]' '[:lower:]'`) → auto-creates a dedicated running side chat on first event
  - Existing side-chat session ID → posts into that existing side chat

### Option B: Linux / Raspberry Pi (`bridge/` + `musegadget`)

```mermaid
flowchart LR
    Watch["Garmin watch (Activity Hook)"] -->|"activity saved: onActivityCompleted(sport, subSport)"| Hook["HTTPS POST /event?token=..."]
    Hook --> Bridge["activity_hook_bridge.py (stdlib only)"]
    Bridge -->|"optional: musegadget send-user-msg --session-id"| Muse["Muse side chat"]
    Muse -->|"gadget-garmin-personal-api (read-only)"| API["Garmin Connect Personal API"]
```

---

## Quick Start

### 1. Start the webhook bridge

Python 3.9+ standard library only. The bridge holds no Muse credentials (same pattern as `linux/examples/pebble_ring_bridge.py` in `meta/muse-gadget-sdk`).

```sh
git clone https://github.com/kuromoka/garmin-muse-activity-hook.git
cd garmin-muse-activity-hook

umask 077 && openssl rand -hex 24 > ./secret

HOOK_SECRET_FILE=./secret \
HOOK_HOST=127.0.0.1 \
HOOK_PORT=8788 \
python3 bridge/activity_hook_bridge.py
```

#### Environment variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `HOOK_SECRET_FILE` | Yes | — | Path to a file containing the shared webhook token (refuses to start if empty). |
| `HOOK_HOST` | No | `127.0.0.1` | Bind address. |
| `HOOK_PORT` | No | `8788` | Listening TCP port. |
| `HOOK_MUSE_SESSION_ID` | No | *(unset)* | Side-chat session ID for forwarding via `musegadget send-user-msg`. When unset, logs received events and returns `200 OK` without forwarding. |
| `MUSEGADGET` | No | `musegadget` | Path to the `musegadget` binary used when `HOOK_MUSE_SESSION_ID` is set. |

### 2. Expose the bridge over HTTPS

Real Garmin watches require **HTTPS with a valid certificate chain** (plain HTTP works only in the Connect IQ simulator). For a quick test you can use a Cloudflare Quick Tunnel:

```sh
cloudflared tunnel --url http://127.0.0.1:8788
```

Note the printed URL (e.g. `https://<random>.trycloudflare.com`). Your webhook endpoint is:

```text
https://<random>.trycloudflare.com/event
```

For permanent hosting, use Tailscale Funnel, a reverse proxy with TLS, or a small Linux host such as a Raspberry Pi.

Quick sanity check before flashing the watch:

```sh
# Health check (no token required)
curl http://127.0.0.1:8788/health

# Should return 401 without a token
curl -i -X POST http://127.0.0.1:8788/event \
  -H 'Content-Type: application/json' \
  -d '{"event":"activity_completed","sport":1,"sub_sport":0}'

# Should return 200 with the token
curl -i -X POST "http://127.0.0.1:8788/event?token=$(cat ./secret)" \
  -H 'Content-Type: application/json' \
  -d '{"event":"activity_completed","sport":1,"sub_sport":0}'
```

### 3. Build the Connect IQ app

Requires the [Garmin Connect IQ SDK](https://developer.garmin.com/connect-iq/sdk/) (tested with SDK `9.2.0` and `9.3.1` using the `fr265` device profile) and Java (ARM64 OpenJDK on Apple Silicon Macs).

1. Create a developer signing key (first time only; keep it out of git):

   ```sh
   openssl genrsa -out developer_key.pem 4096
   openssl pkcs8 -topk8 -inform PEM -outform DER -in developer_key.pem -out developer_key.der -nocrypt
   ```

2. Temporarily set `webhookUrl` and `apiToken` in `resources/settings/properties.xml`:

   ```xml
   <properties>
       <property id="webhookUrl" type="string">https://your-host.example/event</property>
       <property id="apiToken" type="string">YOUR_SECRET_TOKEN</property>
   </properties>
   ```

   *(Do not commit your real URL or token.)*

3. Compile for Forerunner 265 (`-d fr265s` for 265S):

   ```sh
   monkeyc -f monkey.jungle \
     -o build/garmin-activity-hook-fr265.prg \
     -d fr265 \
     -y developer_key.der \
     -w -l 3
   ```

   On Apple Silicon Macs where `monkeyc` picks up an old Intel JDK, invoke `monkeybrains.jar` directly with Homebrew OpenJDK:

   ```sh
   /opt/homebrew/opt/openjdk/bin/java -jar /path/to/connectiq-sdk/bin/monkeybrains.jar \
     -f monkey.jungle -o build/garmin-activity-hook-fr265.prg -d fr265 -y developer_key.der -w -l 3
   ```

### Testing in the Connect IQ Simulator

With the simulator open (`connectiq`), load the built `.prg` using `monkeydo` (replace `fr265` with any target device ID above):

```sh
monkeydo build/garmin-activity-hook-fr265.prg fr265
```

In the simulator, trigger **Simulation → Background Events → Activity Completed** to test firing `onActivityCompleted` against a running local bridge (plain HTTP works in the simulator).

### 4. Sideload onto Forerunner 265

1. Connect the watch directly to your computer with a **data-capable** USB cable (charge-only cables will not enumerate).
2. Copy `build/garmin-activity-hook-fr265.prg` into `GARMIN/Apps/`.
   - **macOS:** Forerunner 265 uses **MTP**, not USB mass storage. Use OpenMTP or `libmtp` (`mtp-folders` to find the `GARMIN/Apps` folder ID, then `mtp-sendfile build/garmin-activity-hook-fr265.prg <folder-id>`).
3. **Important when updating:** Garmin watches keep the existing `GARMIN/Apps/SETTINGS/garmin-activity-hook-fr265.SET` file when overwriting a `.prg`. Delete the old `.SET` file before copying a rebuilt `.prg` with a new `webhookUrl` or `apiToken`.

### 5. Register the hook once on the watch (required)

1. Unplug the USB cable so the watch imports the `.prg`.
2. Open the activity list and launch **Activity Hook** once.
3. Confirm the screen shows **`Hook OK`** in green. You can now exit the app and use your watch normally.

| Screen message | Meaning |
|---|---|
| `Set webhookUrl` | `webhookUrl` property is empty (rebuild with URL or clear old `.SET`). |
| `Not registered` | `registerForActivityCompletedEvent()` has not registered yet. |
| `Hook OK` | Background event registered and URL configured. |
| `Waiting for activity` | No `onActivityCompleted` callback result recorded yet. |
| `Sent HTTP 200` | Last completed activity webhook succeeded. |
| `Err HTTP <code>` | Last webhook failed (see Troubleshooting below). |

### 6. Test with a short activity

Start a short Indoor Run (5–10 seconds), stop it, and **save** it while the watch is connected to Garmin Connect on your phone over Bluetooth.

The bridge receives:

```json
{
  "event": "activity_completed",
  "sport": 1,
  "sub_sport": 0
}
```

And logs:

```text
INFO received activity_completed (sport=running)
```

Opening **Activity Hook** afterwards displays `Sent HTTP 200`.

---

## Connecting to Muse (`meta/muse-gadget-sdk`)

1. Run `bridge/activity_hook_bridge.py` on a Linux host with a paired `musegadget` service (e.g. a Raspberry Pi Home Link).
2. Pick or create a dedicated side-chat UUID and set `HOOK_MUSE_SESSION_ID=<uuid>`.
3. When an activity completes, the bridge runs:

   ```text
   musegadget send-user-msg --session-id <uuid> -
   ```

   with a short message such as:

   ```text
   Garmin activity completed (running). Please check the latest activity via Garmin Connect Personal API and summarize it.
   ```

4. Give Muse the [`gadget-garmin-personal-api`](https://github.com/meta/muse-gadget-sdk/blob/main/skills/gadget-garmin-personal-api/SKILL.md) skill so it fetches the synced workout details safely using Garmin's official read-only Personal API.

---

## Running Bridge Tests

```sh
PYTHONPATH=bridge python3 -m unittest discover -s bridge -v
```

---

## Troubleshooting

- **`Err HTTP -104` (`BLE_CONNECTION_UNAVAILABLE`)**: The watch was not connected to Garmin Connect over Bluetooth when the event fired (common immediately after unplugging USB). Wait until Garmin Connect shows the watch as connected.
- **`Err HTTP -300` (`NETWORK_REQUEST_TIMED_OUT`)**: The bridge URL is unreachable from the phone, the tunnel is stopped, or an old `.SET` file still points to a previous URL. Verify `https://your-host/health` from your phone's browser.
- **`401 Unauthorized`**: `apiToken` in the watch app does not match `HOOK_SECRET_FILE` on the bridge.
- **Connect IQ Simulator exits silently with code `255` on macOS**: Check for a stale lock file at `~/Sim-$USER` containing an old PID that the OS later reused for another process. Remove `~/Sim-$USER` while no simulator is running and launch `ConnectIQ.app` via `open -a` (the `connectiq` wrapper).
- **Query parameter auth**: `activity_hook_bridge.py` accepts `Authorization: Bearer <token>`, `X-Hook-Token: <token>`, and `?token=<token>`. The watch sends `?token=<token>` for reliability across Garmin Connect proxies; the bridge intentionally omits query strings from its logs.

## Security Notes

- Keep `secret`, `developer_key.pem`, `developer_key.der`, and any Personal API keys out of git and chat logs.
- Always expose the bridge over HTTPS with a strong random token.
- The bridge enforces a 16 KiB body limit, constant-time token comparison (`hmac.compare_digest`), and accepts only `{"event": "activity_completed"}`.

## Verification Status

- **Simulator (`fr265`, Connect IQ SDK `9.3.1`):** Verified end-to-end (`Simulation → Background Events → Activity Completed` → local HTTP `POST /event` → `INFO received activity_completed (sport=running)`).
- **Real hardware (`Forerunner 265`, FW `2952`) → `activity_hook_bridge.py`:** Verified end-to-end (`onActivityCompleted` → Garmin Connect Mobile → `cloudflared` HTTPS tunnel → `INFO received activity_completed (sport=walking)`).
- **Real Cloudflare Worker inbox (`worker/`) + ESP32-S3 (`esp32/garmin_inbox.c`) → live Muse:** Verified end-to-end (`POST /event` → Worker `200` → ESP32-S3 `GET /poll` `200`/`204` → Muse main chat received `Garmin activity completed (running)` while preserving existing NVS pairing).
- **Side-chat routing (`CONFIG_GARMIN_INBOX_SESSION_ID`):** Implemented and configurable (main chat, new UUID, or existing session ID); not yet flashed/tested with a non-empty `session_id` in this repo.
- **Other devices in `manifest.xml`:** Build verified with `-l 3`; not yet tested on hardware.
- **Linux `musegadget send-user-msg` forwarding:** Not yet verified in this repo (requires a Linux/BlueZ host paired with the Muse app).

## Limitations

- `onActivityCompleted` provides only numeric `sport` and `subSport` IDs. Detailed metrics (distance, pace, heart rate, GPS) must be fetched from Garmin Connect after sync (e.g. via Garmin's Personal API).
- The app must be opened once after sideloading to register the background event.
- Forwarding directly into a live Muse side chat requires a paired `musegadget` service running alongside the bridge (the watch itself cannot act as a BLE peripheral because Connect IQ `Toybox.BluetoothLowEnergy` is central-only).

## License

MIT License — see [LICENSE](LICENSE).
