// Engine connection: one WebSocket, auto-reconnect with backoff, events into a small store.
import { create } from 'zustand'

export type EngineEvent = { type: string; data: Record<string, unknown>; ts: number; source?: string }
export type Status = {
  version: string
  uptime_s: number
  mode: string
  roles: Record<string, string>
  budget: { monthly_usd: number; session_usd: number; spent_month_usd: number; spent_session_usd: number; note: string }
  clients: number
  ledger_rows: number
}

type State = {
  connected: boolean
  status: Status | null
  events: EngineEvent[]
  send: (msg: Record<string, unknown>) => void
}

let socket: WebSocket | null = null
let backoff = 500

export const useEngine = create<State>(() => ({
  connected: false,
  status: null,
  events: [],
  send: (msg) => {
    if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(msg))
  },
}))

export function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  socket = new WebSocket(`${proto}://${location.host}/ws`)
  socket.onopen = () => {
    backoff = 500
    useEngine.setState({ connected: true })
  }
  socket.onmessage = (m) => {
    const ev = JSON.parse(m.data) as EngineEvent
    if (ev.type === 'hello' || ev.type === 'status') {
      useEngine.setState({ status: ev.data as unknown as Status })
      if (ev.type === 'hello') return
    }
    if (ev.type === 'pong') return
    useEngine.setState((s) => ({ events: [...s.events.slice(-199), ev] }))
  }
  socket.onclose = () => {
    useEngine.setState({ connected: false })
    setTimeout(connect, backoff)
    backoff = Math.min(backoff * 2, 8000)
  }
}
