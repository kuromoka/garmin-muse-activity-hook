# garmin-muse-activity-hook

**English** · [日本語](README.ja.md) · [AGENTS.md (for coding agents)](AGENTS.md)

Get an automatic summary in **Meta Muse** shortly after you save an activity on a **Garmin** watch — with **no always-on PC**, **no router port forwarding**, and **no Muse credentials in the cloud**.

```mermaid
flowchart LR
    Watch["Garmin watch (Activity Hook)"] -->|"onActivityCompleted"| GCM["Garmin Connect Mobile"]
    GCM -->|"HTTPS POST /event"| Worker["Cloudflare Worker (worker/)"]
    ESP["ESP32-S3 (esp32/)"] -->|"outbound HTTPS GET /poll"| Worker
    ESP -->|"POST /chat/stream"| Muse["Muse (main or side chat)"]
    Muse -->|"gadget-garmin-personal-api"| API["Garmin Connect Personal API"]
```

## What's inside

| Path | Role |
|---|---|
| `source/`, `resources/`, `manifest.xml` | Minimal Connect IQ watch app (fires once when an activity is saved) |
| [`worker/`](worker/) | Tiny Cloudflare Worker inbox with separate write/read tokens |
| [`esp32/`](esp32/) | Polling add-on for a paired [`meta/muse-gadget-sdk`](https://github.com/meta/muse-gadget-sdk) ESP32-S3 |
| [`AGENTS.md`](AGENTS.md) | Detailed setup, build, cross-OS commands, and safety rules for AI agents |

## What you need

- A **Garmin watch** with Connect IQ `3.0.10+` (20 models prelisted in `manifest.xml`, e.g. `fr265`, `fr965`, `fenix7`, `venu3`, `vivoactive5`)
- An **ESP32-S3** board (e.g. ESP32-S3-DevKitC-1) paired with Muse via the [Muse Gadget Web Flasher](https://meta.github.io/muse-gadget-sdk/)
- A **Cloudflare** account (free tier is enough)
- A **Garmin Connect Personal API key** (read-only) connected to Muse via [`gadget-garmin-personal-api`](https://github.com/meta/muse-gadget-sdk/blob/main/skills/gadget-garmin-personal-api/SKILL.md)
- A computer with **macOS, Linux, or Windows** for the one-time setup

## Overview (4 steps)

1. **Deploy the Worker (`worker/`):** Copy `wrangler.jsonc.example` to `wrangler.jsonc` with a random suffix, generate two separate tokens (`EVENT_TOKEN`, `POLL_TOKEN`) in `.dev.vars`, and run `npx wrangler deploy --minify --secrets-file .dev.vars`.
2. **Add polling to your ESP32-S3 (`esp32/`):** Copy `garmin_inbox.{h,c}` into `muse-gadget-sdk/esp32/main/`, set your Worker `/poll` URL, `POLL_TOKEN`, and optional `CONFIG_GARMIN_INBOX_SESSION_ID` (empty = main chat, new UUID = auto-creates a dedicated side chat), build with **ESP-IDF `v6.0.3`**, and flash **only** the app partition (`0x20000`) to keep your existing pairing.
3. **Build & copy the watch app:** Create a Connect IQ signing key, build for your device ID (example: `fr265` for Forerunner 265) with your Worker `/event` URL and `EVENT_TOKEN`, copy the `.prg` into `GARMIN/Apps/`, unplug USB, and **open Activity Hook once** until it shows **`Hook OK`**.
4. **Test with a short activity:** Start, stop, and save a short walk/run while connected to Garmin Connect. Within ~15 seconds, Muse receives the event and summarizes your latest activity.

| OS | Watch copy method | ESP32 serial port |
|---|---|---|
| **macOS** | MTP (OpenMTP or `libmtp`) | `/dev/cu.usbmodem*` or `/dev/cu.usbserial*` |
| **Linux** | MTP (`mtp-tools`/file manager) or USB mass storage | `/dev/ttyACM*` or `/dev/ttyUSB*` |
| **Windows** | File Explorer (`GARMIN/Apps/`) | `COMx` |

> **Tip for AI coding agents:** Point your agent at [`AGENTS.md`](AGENTS.md) for exact cross-OS commands, file edits, troubleshooting, and security rules.

## Verification status

- **End-to-end outdoors (5G+):** Real Forerunner 265 → Garmin Connect Mobile → Cloudflare Worker → ESP32-S3 → dedicated Muse side chat → Garmin Personal API verified live
- **Simulator (example: `fr265`, Connect IQ SDK `9.3.1`):** `onActivityCompleted` → `POST /event` verified
- **Other devices in `manifest.xml`:** `-l 3` build verified (hardware untested)

## Customizing Muse's analysis

The watch and Worker only send the activity type (`running`, `walking`, etc.). After receiving the trigger, **Muse fetches full data directly from Garmin Connect Personal API** (sleep, Body Battery, HRV, stress, recent activities, VO2 Max, and even original `.FIT` files).

You can customize the output in two ways:

1. **In Muse chat (no reflash needed):** Tell your dedicated side chat how you want future `Garmin activity completed` triggers analyzed (copy-paste templates are in [`AGENTS.md`](AGENTS.md#customizing-the-analysis-prompt)).
2. **In ESP32 config:** Set `CONFIG_GARMIN_INBOX_PROMPT` in `~/.config/garmin/sdkconfig.garmin_inbox` (use `{sport}` as the placeholder) and rebuild/flash `0x20000`.

## Security & limitations

- Never commit `worker/wrangler.jsonc`, `worker/.dev.vars`, `~/.config/garmin/sdkconfig.garmin_inbox`, `developer_key.{pem,der}`, or API keys.
- `worker/` stores **no Muse or Garmin credentials** and **no workout metrics** (only `sport` / `sub_sport` IDs).
- `onActivityCompleted` fires only with numeric `sport` / `subSport`; detailed stats come from Garmin's Personal API after sync.
- Connect IQ BLE is central-only, so the watch cannot pair directly as a Muse BLE peripheral.

## License

MIT License — see [LICENSE](LICENSE).
