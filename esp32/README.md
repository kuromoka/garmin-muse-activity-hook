# ESP32-S3 Polling Add-on (`muse-gadget-sdk`)

Minimal extension for [`meta/muse-gadget-sdk/esp32`](https://github.com/meta/muse-gadget-sdk/tree/main/esp32) that polls the [Cloudflare Worker inbox](../worker) over outbound HTTPS every 15 seconds and forwards completed activities directly into Muse via the gadget's existing encrypted `POST /chat/stream` session.

- No always-on PC or Raspberry Pi
- No router port forwarding or TLS certificates at home
- Keeps your existing Muse pairing & Wi-Fi credentials in NVS when flashing **only** the app partition (`0x20000`)

## Setup

### 1. Copy files into `muse-gadget-sdk/esp32/main/`

- Copy `garmin_inbox.h` and `garmin_inbox.c` into `muse-gadget-sdk/esp32/main/`.
- Add `"garmin_inbox.c"` to `GADGET_SRCS` in `muse-gadget-sdk/esp32/main/CMakeLists.txt`.
- Paste the contents of `Kconfig.garmin_inbox` right before the final `endmenu` in `muse-gadget-sdk/esp32/main/Kconfig.projbuild`.
- In `muse-gadget-sdk/esp32/main/app.c`:
  - Add `#include "garmin_inbox.h"` next to `#include "daily_wake.h"`.
  - Call `garmin_inbox_start();` right after `daily_wake_start();`.

### 2. Configure URL, token, and destination chat

```sh
mkdir -p ~/.config/garmin && chmod 700 ~/.config/garmin
cp esp32/sdkconfig.garmin_inbox.example ~/.config/garmin/sdkconfig.garmin_inbox
chmod 600 ~/.config/garmin/sdkconfig.garmin_inbox
```

Edit `~/.config/garmin/sdkconfig.garmin_inbox`:

| Option | Description |
|---|---|
| `CONFIG_GARMIN_INBOX_POLL_URL` | `https://<your-worker>.workers.dev/poll` |
| `CONFIG_GARMIN_INBOX_POLL_TOKEN` | `POLL_TOKEN` from `worker/.dev.vars` |
| `CONFIG_GARMIN_INBOX_POLL_INTERVAL_S` | Polling interval in seconds (default `15`) |
| `CONFIG_GARMIN_INBOX_SESSION_ID` | **Main chat:** leave `""` <br/> **New dedicated side chat:** paste a fresh UUID (`uuidgen \| tr '[:upper:]' '[:lower:]'`) <br/> **Existing side chat:** paste that chat's session ID |

### 3. Build with ESP-IDF `v6.0.3`

```sh
. ~/esp/esp-idf-v6/export.sh
cd muse-gadget-sdk/esp32

IDF_TARGET=esp32s3 idf.py -B build-garmin-s3 \
  -DIDF_TARGET=esp32s3 \
  -DSDKCONFIG_DEFAULTS="sdkconfig.defaults;devices/sdkconfig.espressif-s3-devkitc-1;$HOME/.config/garmin/sdkconfig.garmin_inbox" \
  build
```

### 4. Flash app only (preserves existing NVS pairing)

First confirm your board is already paired via the [Muse Gadget Web Flasher](https://meta.github.io/muse-gadget-sdk/) and verify the active OTA slot (`ota_0` = `0x20000`). Then flash **only** `muse-gadget.bin`:

```sh
python3 -m esptool --chip esp32s3 --port /dev/cu.usbmodemXXXX -b 460800 \
  --before default-reset --after hard-reset \
  write-flash --flash-mode dio --flash-size keep --flash-freq 80m \
  0x20000 build-garmin-s3/muse-gadget.bin
```

> **Note:** Flashing only `0x20000` leaves `nvs` (`0x11000`), `otadata` (`0x17000`), `phy_init` (`0x19000`), and `prod_data` untouched, so you do not need to re-pair or re-enter Wi-Fi.
