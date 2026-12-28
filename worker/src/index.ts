// Copyright (c) 2026 kuromoka
// Licensed under the MIT License (see LICENSE).

/**
 * Minimal Cloudflare Worker inbox for Garmin Connect IQ onActivityCompleted events.
 *
 * Holds NO Muse credentials and NO Garmin Personal API keys.
 * - POST /event  (requires EVENT_TOKEN) : queues {event, sport, sub_sport}
 * - GET  /poll   (requires POLL_TOKEN)  : pops the oldest queued event (204 when empty)
 * - GET  /health (no auth)              : returns {"ok": true}
 */

import { DurableObject } from 'cloudflare:workers'

interface Env {
  INBOX: DurableObjectNamespace<InboxQueue>
  EVENT_TOKEN: string
  POLL_TOKEN: string
}

const MAX_BODY_BYTES = 2048
const MAX_QUEUE_LEN = 10
const EVENT_TTL_MS = 24 * 60 * 60 * 1000
const RATE_WINDOW_MS = 60 * 1000
const RATE_MAX = 6

const SPORT_NAMES: Record<number, string> = {
  0: 'generic',
  1: 'running',
  2: 'cycling',
  5: 'swimming',
  10: 'training',
  11: 'walking',
  15: 'rowing',
  17: 'hiking',
}

function sportName(sport: number): string {
  return SPORT_NAMES[sport] ?? `sport-${sport}`
}

async function tokenMatches(presented: string | null, expected: string | undefined): Promise<boolean> {
  if (!presented || !expected) return false
  const enc = new TextEncoder()
  const [a, b] = await Promise.all([
    crypto.subtle.digest('SHA-256', enc.encode(presented)),
    crypto.subtle.digest('SHA-256', enc.encode(expected)),
  ])
  return crypto.subtle.timingSafeEqual(a, b)
}

function extractToken(request: Request, url: URL): string | null {
  const auth = request.headers.get('Authorization')
  if (auth && auth.startsWith('Bearer ')) {
    const val = auth.slice(7).trim()
    if (val) return val
  }
  const hdr = request.headers.get('X-Hook-Token')?.trim()
  if (hdr) return hdr
  const q = url.searchParams.get('token')?.trim()
  return q || null
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
    },
  })
}

export class InboxQueue extends DurableObject<Env> {
  private init(): void {
    this.ctx.storage.sql.exec(`
      CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sport INTEGER NOT NULL,
        sub_sport INTEGER NOT NULL,
        created_at INTEGER NOT NULL
      );
      CREATE TABLE IF NOT EXISTS hits (
        ts INTEGER NOT NULL
      );
    `)
  }

  async push(sport: number, subSport: number): Promise<{ limited?: true; id?: number }> {
    this.init()
    const now = Date.now()
    const sql = this.ctx.storage.sql
    sql.exec('DELETE FROM hits WHERE ts < ?', now - RATE_WINDOW_MS)
    sql.exec('DELETE FROM events WHERE created_at < ?', now - EVENT_TTL_MS)

    const countRow = sql.exec<{ cnt: number }>('SELECT COUNT(*) AS cnt FROM hits').one()
    if (countRow.cnt >= RATE_MAX) {
      return { limited: true }
    }
    sql.exec('INSERT INTO hits (ts) VALUES (?)', now)
    sql.exec('INSERT INTO events (sport, sub_sport, created_at) VALUES (?, ?, ?)', sport, subSport, now)
    sql.exec(
      'DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT ?)',
      MAX_QUEUE_LEN,
    )
    const last = sql.exec<{ id: number }>('SELECT id FROM events ORDER BY id DESC LIMIT 1').one()
    return { id: last.id }
  }

  async pop(peek: boolean): Promise<{ id: number; sport: number; sub_sport: number; created_at: number } | null> {
    this.init()
    const now = Date.now()
    const sql = this.ctx.storage.sql
    sql.exec('DELETE FROM events WHERE created_at < ?', now - EVENT_TTL_MS)
    const rows = sql
      .exec<{ id: number; sport: number; sub_sport: number; created_at: number }>(
        'SELECT id, sport, sub_sport, created_at FROM events ORDER BY id ASC LIMIT 1',
      )
      .toArray()
    if (rows.length === 0) return null
    const row = rows[0]
    if (!peek) {
      sql.exec('DELETE FROM events WHERE id = ?', row.id)
    }
    return row
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url)

    if (request.method === 'GET' && url.pathname === '/health') {
      return json(200, { ok: true })
    }

    if (request.method === 'POST' && url.pathname === '/event') {
      const ok = await tokenMatches(extractToken(request, url), env.EVENT_TOKEN)
      if (!ok) return json(401, { ok: false, error: 'unauthorized' })

      const cl = Number(request.headers.get('Content-Length') ?? '0')
      if (Number.isFinite(cl) && cl > MAX_BODY_BYTES) {
        return json(413, { ok: false, error: 'body too large' })
      }
      const raw = await request.text()
      if (!raw || new TextEncoder().encode(raw).length > MAX_BODY_BYTES) {
        return json(400, { ok: false, error: 'invalid body size' })
      }
      let payload: Record<string, unknown>
      try {
        const parsed: unknown = JSON.parse(raw)
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          return json(400, { ok: false, error: 'expected json object' })
        }
        payload = parsed as Record<string, unknown>
      } catch {
        return json(400, { ok: false, error: 'invalid json' })
      }
      if (payload.event !== 'activity_completed') {
        return json(400, { ok: false, error: 'expected activity_completed' })
      }
      const sport = typeof payload.sport === 'number' && Number.isInteger(payload.sport) ? payload.sport : -1
      const subSport =
        typeof payload.sub_sport === 'number' && Number.isInteger(payload.sub_sport) ? payload.sub_sport : -1

      const stub = env.INBOX.getByName('main')
      const res = await stub.push(sport, subSport)
      if (res.limited) {
        return new Response(JSON.stringify({ ok: false, error: 'rate limited' }), {
          status: 429,
          headers: { 'Content-Type': 'application/json', 'Retry-After': '60', 'Cache-Control': 'no-store' },
        })
      }
      return json(200, { ok: true, queued: true, sport: sportName(sport) })
    }

    if (request.method === 'GET' && url.pathname === '/poll') {
      const ok = await tokenMatches(extractToken(request, url), env.POLL_TOKEN)
      if (!ok) return json(401, { ok: false, error: 'unauthorized' })

      const peek = url.searchParams.get('peek') === '1'
      const stub = env.INBOX.getByName('main')
      const row = await stub.pop(peek)
      if (!row) {
        return new Response(null, { status: 204, headers: { 'Cache-Control': 'no-store' } })
      }
      return json(200, {
        event: 'activity_completed',
        sport: row.sport,
        sub_sport: row.sub_sport,
        sport_name: sportName(row.sport),
        created_at: row.created_at,
      })
    }

    return json(404, { ok: false, error: 'not found' })
  },
} satisfies ExportedHandler<Env>
