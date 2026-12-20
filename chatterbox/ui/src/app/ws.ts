// Engine connection: fetch the per-launch token, open one WebSocket, authenticate, auto-reconnect.
import { create } from 'zustand'

export type EngineEvent = { type: string; data: Record<string, unknown>; ts: number; source?: string }
export type Budget = {
  monthly_usd: number
  session_usd: number
  spent_month_usd: number
  spent_session_usd: number
  remaining_month_usd: number
  remaining_session_usd: number
  in_flight_usd: number
  unknown_usd: number
  unknown_rows: number
  denied_calls: number
  count_simulated: boolean
  exhausted: boolean
  tier: string
  note: string
}
export type Status = {
  version: string
  uptime_s: number
  mode: string
  roles: Record<string, string>
  session: SessionInfo
  budget: Budget
  electricity: { note: string; est_usd_per_hour: number }
  network_guard: boolean
  clients: number
  ledger_rows: number
  recovered_reservations: number
  chat: { provider_replies: number; local_replies: number }
  director: {
    activity: 'low' | 'medium' | 'high'
    language_mix: number
    roast_level: number
    pace_cap_per_min: number
    busyness: number
    heat: number
    msgs_per_min: number
    beats: number
    last_moment: { ts: number; kind: string; title: string; score: number } | null
  }
  scenario: ScenarioState
  obs: { mode: string; connected: boolean; replay_buffer: string; requests_logged: number; note: string }
  overlay: { url: string; style: string; show_label: boolean; max_messages: number; message_ttl_s: number; font_scale: number; position: string }
  cast: Record<string, { handle: string; color: string; enabled: boolean; activity: number }>
  memory: { night: number | null; nights_remembered: number; by_kind: Record<string, number>; total: number; forgotten: number; references_this_session: number; max_references_per_session: number }
}
export type SessionInfo = {
  id: string | null
  state: 'none' | 'live' | 'paused' | 'ended'
  title: string | null
  night: number | null
  started_at: number | null
  elapsed_s: number
  paused_s: number
  recovered: boolean
}
export type ScenarioState = {
  state: 'stopped' | 'playing' | 'paused' | 'finished'
  id: string | null
  title: string | null
  speed: number
  position_s: number
  duration_s: number | null
  next_index: number
  events: number
}
export type ChatMessage = {
  id: number | null
  persona_id: string
  handle: string
  name: string
  color: string
  text: string
  lang: string
  trigger: string
  kind: string
  heat: number
  source: string
  usd: number
  reason: string | null
  beat_id: string
  reply_to: number | null
  addressed_to: string | null
  addressed_handle: string | null
  key_moment: string | null
  topic: string | null
  memory: { id: number; kind: string; night: number | null; text: string } | null
  ts: number
}

type State = {
  connected: boolean
  authed: boolean
  status: Status | null
  events: EngineEvent[]
  chat: ChatMessage[]
  send: (msg: Record<string, unknown>) => void
}

let socket: WebSocket | null = null
let token: string | null = null
let backoff = 500

export const useEngine = create<State>(() => ({
  connected: false,
  authed: false,
  status: null,
  events: [],
  chat: [],
  send: (msg) => {
    if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(msg))
  },
}))

export async function getToken(): Promise<string> {
  if (token) return token
  const r = await fetch('/api/token')
  token = (await r.json()).token as string
  return token
}

/** PUT /api/config with the launch token. */
export async function putConfig(patch: Record<string, unknown>) {
  const r = await fetch('/api/config', {
    method: 'PUT',
    headers: { 'content-type': 'application/json', 'X-Chatterbox-Token': await getToken() },
    body: JSON.stringify(patch),
  })
  if (!r.ok) throw new Error(`config update failed: ${r.status}`)
  return r.json()
}

export async function refreshStatus() {
  const r = await fetch('/api/status')
  if (r.ok) useEngine.setState({ status: (await r.json()) as Status })
}

export function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  socket = new WebSocket(`${proto}://${location.host}/ws`)
  socket.onopen = async () => {
    backoff = 500
    useEngine.setState({ connected: true })
    socket?.send(JSON.stringify({ type: 'auth', token: await getToken() }))
    // The session's chat log survives a page refresh or an engine restart.
    const r = await fetch('/api/chat?n=100')
    if (r.ok) useEngine.setState({ chat: (await r.json()) as ChatMessage[] })
  }
  socket.onmessage = (m) => {
    const ev = JSON.parse(m.data) as EngineEvent
    if (ev.type === 'hello' || ev.type === 'status') {
      useEngine.setState({ status: ev.data as unknown as Status })
      if (ev.type === 'hello') return
    }
    if (ev.type === 'auth') {
      useEngine.setState({ authed: Boolean(ev.data.ok) })
      return
    }
    if (ev.type === 'pong') return
    if (ev.type === 'chat.message') {
      const d = ev.data as Omit<ChatMessage, 'ts'>
      useEngine.setState((s) => ({ chat: [...s.chat.slice(-99), { ...d, ts: ev.ts }] }))
    }
    useEngine.setState((s) => ({ events: [...s.events.slice(-199), ev] }))
    // Anything that moves money or changes config: pull a fresh snapshot.
    if (ev.type === 'session.started') useEngine.setState({ chat: [] })
    if (ev.type.startsWith('provider.') || ev.type.startsWith('budget.') || ev.type.startsWith('config.') || ev.type.startsWith('session.') || ev.type.startsWith('scenario.') || ev.type === 'cast.changed' || ev.type === 'director.note' || ev.type === 'clip.marked' || ev.type.startsWith('memory.') || ev.type.startsWith('review.')) {
      void refreshStatus()
    }
  }
  socket.onclose = () => {
    useEngine.setState({ connected: false, authed: false })
    setTimeout(connect, backoff)
    backoff = Math.min(backoff * 2, 8000)
  }
}

/** POST an engine action with the launch token (sessions, clips). */
export async function postAction(path: string, body: Record<string, unknown> = {}) {
  const r = await fetch(path, {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'X-Chatterbox-Token': await getToken() },
    body: JSON.stringify(body),
  })
  if (!r.ok) throw new Error(`${path} failed: ${r.status}`)
  return r.json()
}
