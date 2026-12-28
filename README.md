# garmin-activity-hook

A minimal **Garmin Connect IQ** watch app (`fr265` / `fr265s`) and Python webhook receiver that fires a single HTTP `POST` whenever an activity is saved on the watch (`Toybox.Background.registerForActivityCompletedEvent`).

No watch face changes, no Data Field slot, no polling timer, no images. Open the app once to register the background hook; after that it stays closed and notifies your webhook whenever an activity finishes.

Pair it with [`meta/muse-gadget-sdk`](https://github.com/meta/muse-gadget-sdk)'s [`gadget-garmin-personal-api`](https://github.com/meta/muse-gadget-sdk/blob/main/skills/gadget-garmin-personal-api/SKILL.md) skill so Muse gets notified right after a run and reads the full workout stats via Garmin's official Personal API.

```text
Garmin Forerunner 265 (minimal watch-app)
  activity saved ──► onActivityCompleted(sport, subSport)
                       │ HTTPS POST /event?token=...
                       ▼
bridge/activity_hook_bridge.py (stdlib only, no Muse credentials)
  ──► optional: musegadget send-user-msg --session-id <ID> -
                       ▼
Muse side chat ──► reads full activity via Garmin Personal API
```

## Build the Connect IQ app

Requires the [Garmin Connect IQ SDK](https://developer.garmin.com/connect-iq/sdk/) and a developer key:

```sh
openssl genrsa -out developer_key.pem 4096
openssl pkcs8 -topk8 -inform PEM -outform DER -in developer_key.pem -out developer_key.der -nocrypt

monkeyc -f monkey.jungle -o build/garmin-activity-hook-fr265.prg -d fr265 -y developer_key.der -w -l 3
```

1. Set `webhookUrl` (HTTPS on real hardware) and `apiToken` in `resources/settings/properties.xml` before sideloading (or through Connect IQ settings if distributed via a private beta).
2. Copy the `.prg` into `GARMIN/Apps/` (on macOS, Forerunner 265 uses MTP; `libmtp` or OpenMTP works).
3. If replacing a previous sideloaded `.prg`, delete the old `GARMIN/Apps/SETTINGS/garmin-activity-hook-fr265.SET` file so new defaults take effect.
4. Open **Activity Hook** once on the watch and confirm it displays `Hook OK`.

## Run the webhook bridge

Python standard library only. Holds no Muse credentials (mirrors the design of `linux/examples/pebble_ring_bridge.py` in `meta/muse-gadget-sdk`).

```sh
umask 077 && openssl rand -hex 24 > ./secret

HOOK_SECRET_FILE=./secret \
HOOK_HOST=127.0.0.1 \
HOOK_PORT=8788 \
python3 bridge/activity_hook_bridge.py
```

To forward each event to a running `musegadget` service side chat, also set `HOOK_MUSE_SESSION_ID=<session-uuid>` (and optionally `MUSEGADGET=/path/to/musegadget`).

Expose `127.0.0.1:8788` over HTTPS (for example with `cloudflared` or Tailscale Funnel) because real Garmin watches require HTTPS with a valid certificate chain.

### Test

```sh
cd bridge && PYTHONPATH=. python3 -m unittest discover -v
```

## Payload

`POST /event?token=<token>`

```json
{
  "event": "activity_completed",
  "sport": 1,
  "sub_sport": 0
}
```

## Limitations

- `onActivityCompleted` only provides numeric `sport` and `subSport` IDs. Detailed metrics (distance, heart rate, pace, GPS) come from Garmin Connect after sync (for example via the official Personal API).
- The app must be launched once after sideloading to register the background event.
- Build verified with Connect IQ SDK `9.2.0` (`-l 3 -w`); end-to-end hardware firing on activity save has not yet been tested in this repo.

## License

Apache License 2.0 — see [LICENSE](LICENSE).
