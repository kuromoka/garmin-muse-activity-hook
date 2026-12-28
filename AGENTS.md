# AGENTS.md

Technical runbook for coding agents setting up, modifying, or verifying **`garmin-muse-activity-hook`** on **macOS, Linux, or Windows**.

For a short human overview, see [`README.md`](README.md) or [`README.ja.md`](README.ja.md).

## Architecture & Invariants

```text
Garmin watch (Connect IQ watch-app, onActivityCompleted)
  -> Garmin Connect Mobile (BLE -> HTTPS)
  -> POST /event?token=EVENT_TOKEN  (worker/src/index.ts, Cloudflare Worker + SQLite Durable Object)
  <- GET  /poll (Authorization: Bearer POLL_TOKEN, every 15s, outbound HTTPS)
  <- ESP32-S3 (esp32/garmin_inbox.c inside meta/muse-gadget-sdk/esp32)
  -> noise_ctrl_req_open("POST", "/chat/stream", ...) over existing paired Noise session
  -> Meta Muse (main chat or side chat via CONFIG_GARMIN_INBOX_SESSION_ID)
  -> gadget-garmin-personal-api (read-only Garmin Connect Personal API)
```

### Hard rules

1. **Never commit or print secrets or deployed personal URLs:**
   - `worker/wrangler.jsonc`, `worker/.dev.vars`, `.wrangler/`, `node_modules/`
   - `~/.config/garmin/sdkconfig.garmin_inbox` (or `%USERPROFILE%\.config\garmin\sdkconfig.garmin_inbox`)
   - `developer_key.pem`, `developer_key.der`, `build/`, `*.prg`
   - Garmin Personal API keys and Muse SDK tokens (`mgst_...`)
2. **Never leave real URLs or tokens in `resources/settings/properties.xml`:** inject only for the build and restore it immediately afterwards (e.g. `try/finally`).
3. **Never erase NVS on an already-paired ESP32-S3:** inspect the device's partition table and active OTA slot first, then write **only** `muse-gadget.bin` to the active app slot (`0x20000` for `ota_0` in standard `partitions.csv`).
4. **Always include `#include "sdkconfig.h"` at the top of `garmin_inbox.c`:** without it, `#if CONFIG_GARMIN_INBOX_ENABLE` silently evaluates to `0` and compiles an empty stub.
5. **Delete `build-garmin-s3/sdkconfig` whenever Kconfig options change** (e.g. adding `CONFIG_GARMIN_INBOX_SESSION_ID`) so ESP-IDF regenerates it cleanly.
6. **Keep `fr265` / Forerunner 265 labeled as an example:** the app targets all 20 devices in `manifest.xml`.
7. **Always delete stale `GARMIN/Apps/SETTINGS/activity-hook-<device>.SET` (and `.BKR` if present)** on the watch before sideloading a rebuilt `.prg` with a changed URL or token — Garmin preserves old `.SET` files across `.prg` overwrites.
8. **Be honest about verification status:** distinguish build-verified, simulator-verified, and real-hardware-verified items.

## Repository Layout

- `manifest.xml` — Connect IQ manifest (`watch-app`, `minApiLevel="3.0.10"`, permissions: `Background`, `Communications`, 20 `<iq:product>` entries)
- `monkey.jungle` — Connect IQ build config
- `source/ActivityHookApp.mc` — registers `Background.registerForActivityCompletedEvent()` in `onStart()` and `onSettingsChanged()`, stores last callback result string in `Storage`
- `source/ActivityHookService.mc` — `(:background)` `ServiceDelegate.onActivityCompleted(activity)` → `Communications.makeWebRequest()` `POST` to `webhookUrl` with `?token=<apiToken>` and JSON `{"event":"activity_completed","sport":<num>,"sub_sport":<num>}`
- `source/ActivityHookView.mc` — responsive status view (`Set webhookUrl`, `Not registered`, `Hook OK`, `Waiting for activity`, `Sent HTTP 200`, `Err HTTP <code>`)
- `resources/settings/properties.xml` — must stay empty in git
- `worker/src/index.ts` — Cloudflare Worker inbox (`InboxQueue` SQLite Durable Object)
- `worker/wrangler.jsonc.example` — config template (replace worker name with a random suffix)
- `esp32/garmin_inbox.{h,c}` — ESP-IDF polling task using `esp_http_client`, `esp_crt_bundle_attach`, `cJSON`, and `noise_ctrl_req_open`
- `esp32/Kconfig.garmin_inbox` — Kconfig snippet to paste into `muse-gadget-sdk/esp32/main/Kconfig.projbuild`
- `esp32/sdkconfig.garmin_inbox.example` — private sdkconfig fragment template

## Step 1: Deploy Cloudflare Worker (`worker/`)

Prerequisites: Node.js + `npx wrangler` (works identically on macOS, Linux, Windows).

### macOS / Linux (sh/bash/zsh)

```sh
cd worker
cp wrangler.jsonc.example wrangler.jsonc
# Pick a random Worker name, e.g. garmin-inbox-$(openssl rand -hex 5)

umask 077
printf 'EVENT_TOKEN=%s\nPOLL_TOKEN=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" > .dev.vars

npx wrangler login
npx wrangler deploy --minify --secrets-file .dev.vars
```

### Windows (PowerShell)

```powershell
Set-Location worker
Copy-Item wrangler.jsonc.example wrangler.jsonc
# Replace "garmin-inbox-REPLACE-WITH-RANDOM-SUFFIX" with a random suffix

$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
function New-HexToken {
  $b = New-Object byte[] 32; $rng.GetBytes($b)
  ($b | ForEach-Object { $_.ToString("x2") }) -join ""
}
"EVENT_TOKEN=$(New-HexToken)`nPOLL_TOKEN=$(New-HexToken)" | Set-Content -NoNewline -Encoding ascii .dev.vars

npx wrangler login
npx wrangler deploy --minify --secrets-file .dev.vars
```

### Verification contract (do not print tokens)

- `GET /health` → `200 {"ok":true}`
- `POST /event` without token or with `POLL_TOKEN` → `401`
- `GET /poll` without token or with `EVENT_TOKEN` → `401`
- `POST /event` with `EVENT_TOKEN` and `{"event":"activity_completed","sport":1,"sub_sport":0}` → `200 {"ok":true,"queued":true,"sport":"running"}`
- `GET /poll` with `POLL_TOKEN` → `200` with JSON containing `"sport_name":"running"`
- Second `GET /poll` with `POLL_TOKEN` → `204` empty body

Security details in `worker/src/index.ts`:
- `crypto.subtle.timingSafeEqual` over SHA-256 digests of presented vs expected tokens
- `EVENT_TOKEN` (write-only) and `POLL_TOKEN` (read-only) are distinct secrets
- Accepts `Authorization: Bearer <token>`, `X-Hook-Token: <token>`, or `?token=<token>`
- Enforces 2 KiB max body, integer `sport`/`sub_sport`, `event === "activity_completed"`, 6 req/min rate limit, max 10 queued rows, 24 h TTL
- Stores no Muse or Garmin credentials and no distance/HR/GPS metrics

## Step 2: Build & Flash ESP32-S3 (`esp32/`)

Requires **ESP-IDF `v6.0.3`** (other versions are not supported by `meta/muse-gadget-sdk/esp32`).

### Install ESP-IDF `v6.0.3` (target `esp32s3` only)

- **macOS:** install `cmake`, `ninja`, `dfu-util`, `python3` (via Homebrew, MacPorts, or official installers), then:
  ```sh
  mkdir -p ~/esp && git clone --depth 1 -b v6.0.3 --recursive --shallow-submodules https://github.com/espressif/esp-idf.git ~/esp/esp-idf-v6
  ~/esp/esp-idf-v6/install.sh esp32s3
  . ~/esp/esp-idf-v6/export.sh
  ```
- **Linux (Debian/Ubuntu example; use your distro's equivalents):** install `git wget flex bison gperf python3 python3-pip python3-venv cmake ninja-build ccache libffi-dev libssl-dev dfu-util libusb-1.0-0`, then run the same `git clone` / `install.sh esp32s3` / `export.sh` commands above.
- **Windows:** install ESP-IDF `v6.0.3` using Espressif's installer (EIM / Tools Installer) and open the **ESP-IDF PowerShell / CMD** environment.

### Integrate add-on into `muse-gadget-sdk/esp32/`

1. Copy `esp32/garmin_inbox.h` and `esp32/garmin_inbox.c` into `muse-gadget-sdk/esp32/main/`.
2. In `muse-gadget-sdk/esp32/main/CMakeLists.txt`, add `"garmin_inbox.c"` to `GADGET_SRCS`.
3. In `muse-gadget-sdk/esp32/main/Kconfig.projbuild`, paste `esp32/Kconfig.garmin_inbox` just before the final `endmenu`.
4. In `muse-gadget-sdk/esp32/main/app.c`:
   - Add `#include "garmin_inbox.h"` next to `#include "daily_wake.h"`.
   - Call `garmin_inbox_start();` right after `daily_wake_start();`.

### Configure destination chat & secrets (outside git)

Create `~/.config/garmin/sdkconfig.garmin_inbox` (`chmod 600` on POSIX) from `esp32/sdkconfig.garmin_inbox.example`:

- `CONFIG_GARMIN_INBOX_ENABLE=y`
- `CONFIG_GARMIN_INBOX_POLL_URL="https://<your-worker>.workers.dev/poll"`
- `CONFIG_GARMIN_INBOX_POLL_TOKEN="<POLL_TOKEN>"`
- `CONFIG_GARMIN_INBOX_POLL_INTERVAL_S=15`
- `CONFIG_GARMIN_INBOX_SESSION_ID`:
  - `""` → main Muse chat
  - New UUID → auto-creates a dedicated side chat on the first event, then reuses it
    - macOS / Linux: `uuidgen | tr '[:upper:]' '[:lower:]'` (or `cat /proc/sys/kernel/random/uuid` on Linux)
    - Windows PowerShell: `[guid]::NewGuid().Guid`
  - Existing side-chat session ID → posts into that existing side chat

### Build

- **macOS / Linux:**
  ```sh
  . ~/esp/esp-idf-v6/export.sh
  cd muse-gadget-sdk/esp32
  IDF_TARGET=esp32s3 idf.py -B build-garmin-s3 \
    -DIDF_TARGET=esp32s3 \
    -DSDKCONFIG_DEFAULTS="sdkconfig.defaults;devices/sdkconfig.espressif-s3-devkitc-1;$HOME/.config/garmin/sdkconfig.garmin_inbox" \
    build
  ```
- **Windows (ESP-IDF PowerShell):**
  ```powershell
  Set-Location muse-gadget-sdk\esp32
  $env:IDF_TARGET = "esp32s3"
  idf.py -B build-garmin-s3 `
    -DIDF_TARGET=esp32s3 `
    -DSDKCONFIG_DEFAULTS="sdkconfig.defaults;devices/sdkconfig.espressif-s3-devkitc-1;$env:USERPROFILE\.config\garmin\sdkconfig.garmin_inbox" `
    build
  ```

### Verify partition table & flash app only (keep NVS pairing)

First ensure the board was paired with Muse via the [Muse Gadget Web Flasher](https://meta.github.io/muse-gadget-sdk/).

Common serial ports:
- **macOS:** `/dev/cu.usbmodem*` or `/dev/cu.usbserial*`
- **Linux:** `/dev/ttyACM*` or `/dev/ttyUSB*` (add user to `dialout` / `uucp` group if permission denied)
- **Windows:** `COMx` (check Device Manager)

Read the existing partition table (`0x10000`, `0x1000`) and `otadata` (`0x17000`, `0x2000`) to confirm the active app slot (`ota_0` = `0x20000`), then flash **only** `muse-gadget.bin`:

```sh
python3 -m esptool --chip esp32s3 --port <PORT> -b 460800 \
  --before default-reset --after hard-reset \
  write-flash --flash-mode dio --flash-size keep --flash-freq 80m \
  0x20000 build-garmin-s3/muse-gadget.bin
```

On Windows, use `python` instead of `python3` and pass `COMx` as `<PORT>`.
Verify over serial (`115200` baud) that `link.heartbeat` reports `setup=done wifi=up ws=up`.

## Step 3: Build, Test, and Sideload Connect IQ App

### Create signing key (first time only)

```sh
openssl genrsa -out developer_key.pem 4096
openssl pkcs8 -topk8 -inform PEM -outform DER -in developer_key.pem -out developer_key.der -nocrypt
```

### Build (inject `properties.xml` temporarily, restore afterwards)

Target any device ID in `manifest.xml` (example below uses `fr265` for Forerunner 265):

- **macOS / Linux:**
  ```sh
  # Example: Forerunner 265 (-d fr265)
  monkeyc -f monkey.jungle -o build/activity-hook-fr265.prg -d fr265 -y developer_key.der -w -l 3
  ```
  - On Apple Silicon Macs where `monkeyc` picks up an old Intel JDK (`Bad CPU type in executable`), invoke `monkeybrains.jar` directly with an ARM64 OpenJDK:
    ```sh
    java -jar /path/to/connectiq-sdk/bin/monkeybrains.jar \
      -f monkey.jungle -o build/activity-hook-fr265.prg -d fr265 -y developer_key.der -w -l 3
    ```
- **Windows:**
  ```powershell
  # Example: Forerunner 265 (-d fr265)
  monkeyc.bat -f monkey.jungle -o build\activity-hook-fr265.prg -d fr265 -y developer_key.der -w -l 3
  ```

### Simulator check

- Launch simulator (`connectiq` on macOS/Linux, `connectiq.bat` on Windows).
  - **macOS tip:** if `ConnectIQ.app` silently exits with code `255`, check for a stale `~/Sim-$USER` lock file whose old PID was reused by another OS process; remove `~/Sim-$USER` while no simulator is running and launch via `open -a`.
  - **Apple Silicon JDK tip:** use `java -classpath .../monkeybrains.jar com.garmin.monkeybrains.monkeydodeux.MonkeyDoDeux -f <prg> -d <device> -s .../bin/shell` if `monkeydo` invokes an Intel JDK.
- Load app (example: `fr265`): `monkeydo build/activity-hook-fr265.prg fr265`
- Trigger **Simulation → Background Events → Activity Completed**.

### Sideload to watch

1. Connect via a **data-capable** USB cable (charge-only cables fail to enumerate).
2. Remove any old `GARMIN/Apps/SETTINGS/activity-hook-<device>.SET` (and `.BKR`) before copying an updated `.prg`.
3. Copy `build/activity-hook-<device>.prg` into `GARMIN/Apps/`:
   - **macOS (MTP):** OpenMTP or `libmtp` (`mtp-folders` → find `GARMIN/Apps` folder ID → `mtp-delfile` old `.SET`/`.BKR` → `mtp-sendfile build/activity-hook-<device>.prg <folder-id>`).
   - **Linux:** file manager MTP mount, `mtp-tools`, or USB mass storage if the model exposes it.
   - **Windows:** copy via File Explorer into `<watch>\Internal Storage\GARMIN\Apps\`.
4. Unplug USB, launch **Activity Hook** once on the watch, verify **`Hook OK`**.

## Step 4: Muse + Garmin Connect Personal API

- Pass [`gadget-garmin-personal-api`](https://github.com/meta/muse-gadget-sdk/blob/main/skills/gadget-garmin-personal-api/SKILL.md) to Muse.
- Never paste the Personal API key into chat text or command lines.
- If using Muse's **Secure Credentials Store** to supply the token-exchange header directly, note that Garmin requires `Authorization: ApiKey <key>` (so the stored value may need the `ApiKey ` prefix).
- On Garmin's API, `POST .../token` returns a plain-text JWT (not JSON), and `GET /hrv-service/hrv/{date}` can return `204` empty body.
- macOS system Python 3.9 (older LibreSSL) fails TLS 1.3 against `personal.connectapi.garmin.com`; use Python 3.12+ / OpenSSL 3.x or `curl`.

## Troubleshooting

- **Watch shows `Err HTTP -104`**: `BLE_CONNECTION_UNAVAILABLE` (not connected to Garmin Connect yet after unplugging USB).
- **Watch shows `Err HTTP -300`**: unreachable URL or stale `.SET` file.
- **Worker returns `401`**: mismatch between watch `apiToken` and `EVENT_TOKEN`, or ESP32 `CONFIG_GARMIN_INBOX_POLL_TOKEN` and `POLL_TOKEN`.
- **Android drops background webhook**: set Garmin Connect battery usage to Unrestricted.
- **ESP32-S3 never polls**: verify `#include "sdkconfig.h"` is at line 1 of `garmin_inbox.c` and confirm symbols with `nm build-garmin-s3/esp-idf/main/CMakeFiles/__idf_main.dir/garmin_inbox.c.obj` (must contain `garmin_inbox_task` and `poll_once`, not only `garmin_inbox_start`).
- **Docker `espressif/idf:v6.0.3` fails with `no space left on device`**: the multi-target Docker image is very large; native ESP-IDF installed for `esp32s3` only is much smaller and faster on Apple Silicon.

## Pre-commit Checklist

- `resources/settings/properties.xml` has empty `webhookUrl` and `apiToken`
- No `worker/wrangler.jsonc`, `worker/.dev.vars`, `*.prg`, `*.der`, `*.pem`, or real `*.workers.dev` URLs in git diff
- Run `grep -rnE "workers\.dev|mgst_|trycloudflare" . --exclude-dir=.git --exclude-dir=build` and confirm only placeholder examples (`<your-worker>.workers.dev`, `<random>.trycloudflare.com`) appear
