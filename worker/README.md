# Minimal Cloudflare Worker Inbox

A tiny (~180-line) Cloudflare Worker using a SQLite-backed Durable Object as a queue between your Garmin watch and your ESP32-S3 Muse gadget.

- Holds **no Muse credentials** and **no Garmin Personal API keys**
- Separate tokens for write (`EVENT_TOKEN` on `POST /event`) and read (`POLL_TOKEN` on `GET /poll`)
- Constant-time token verification (`crypto.subtle.timingSafeEqual` over SHA-256 digests)
- 2 KiB payload cap, max 6 writes/minute, max 10 queued events, 24-hour TTL

## Deploy

### macOS / Linux

```sh
cd worker
cp wrangler.jsonc.example wrangler.jsonc
# Replace "garmin-inbox-REPLACE-WITH-RANDOM-SUFFIX" with e.g. garmin-inbox-$(openssl rand -hex 5)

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

Do not commit `wrangler.jsonc` or `.dev.vars`.

## Sanity check

See [`../AGENTS.md`](../AGENTS.md#verification-contract-do-not-print-tokens) for the full auth & queue test matrix.

## Endpoints

| Method & Path | Auth | Behavior |
|---|---|---|
| `GET /health` | None | `200 {"ok":true}` |
| `POST /event` | `EVENT_TOKEN` (`Bearer`, `X-Hook-Token`, or `?token=`) | Validates `{"event":"activity_completed"}` and queues it (`200`, or `429` if rate-limited) |
| `GET /poll` | `POLL_TOKEN` (`Bearer`, `X-Hook-Token`, or `?token=`) | Pops oldest event (`200` JSON) or returns `204` when empty. Add `?peek=1` to inspect without popping. |
