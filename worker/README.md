# Minimal Cloudflare Worker Inbox

A tiny (~180-line) Cloudflare Worker using a SQLite-backed Durable Object as a queue between your Garmin watch and your ESP32-S3 Muse gadget.

- Holds **no Muse credentials** and **no Garmin Personal API keys**
- Separate tokens for write (`EVENT_TOKEN` on `POST /event`) and read (`POLL_TOKEN` on `GET /poll`)
- Constant-time token verification (`crypto.subtle.timingSafeEqual` over SHA-256 digests)
- 2 KiB payload cap, max 6 writes/minute, max 10 queued events, 24-hour TTL

## Deploy

```sh
cd worker
cp wrangler.jsonc.example wrangler.jsonc
# Replace "garmin-inbox-REPLACE-WITH-RANDOM-SUFFIX" with e.g. garmin-inbox-$(openssl rand -hex 5)

umask 077
printf 'EVENT_TOKEN=%s\nPOLL_TOKEN=%s\n' "$(openssl rand -hex 32)" "$(openssl rand -hex 32)" > .dev.vars

npx wrangler login
npx wrangler deploy --minify --secrets-file .dev.vars
```

Do not commit `wrangler.jsonc` or `.dev.vars`.

## Sanity check

```sh
BASE="https://<your-worker>.workers.dev"

# 1. Health check (200)
curl "$BASE/health"

# 2. Unauthenticated requests are rejected (401)
curl -i -X POST "$BASE/event" -H 'Content-Type: application/json' -d '{"event":"activity_completed","sport":1}'
curl -i "$BASE/poll"

# 3. Round trip with separate tokens (200 -> 200 -> 204)
EVENT_TOKEN=$(grep '^EVENT_TOKEN=' .dev.vars | cut -d= -f2-)
POLL_TOKEN=$(grep '^POLL_TOKEN=' .dev.vars | cut -d= -f2-)

curl -i -X POST "$BASE/event" \
  -H "Authorization: Bearer $EVENT_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"event":"activity_completed","sport":1,"sub_sport":0}'

curl -i "$BASE/poll" -H "Authorization: Bearer $POLL_TOKEN"
curl -i "$BASE/poll" -H "Authorization: Bearer $POLL_TOKEN"
```

## Endpoints

| Method & Path | Auth | Behavior |
|---|---|---|
| `GET /health` | None | `200 {"ok":true}` |
| `POST /event` | `EVENT_TOKEN` (`Bearer`, `X-Hook-Token`, or `?token=`) | Validates `{"event":"activity_completed"}` and queues it (`200`, or `429` if rate-limited) |
| `GET /poll` | `POLL_TOKEN` (`Bearer`, `X-Hook-Token`, or `?token=`) | Pops oldest event (`200` JSON) or returns `204` when empty. Add `?peek=1` to inspect without popping. |
