import { useEffect, useState } from 'react'
import { useEngine } from '../app/ws'
import type { ChatMessage } from '../app/ws'

type Row = { id: string; title: string | null; game: string | null; started_at: number; ended_at: number | null; state: string; duration_s: number; messages: number; moments: number; summary: Record<string, number>; ended_reason: string | null }
type Moment = { id: number; ts: number; title: string; reaction_score: number; marked_by: string; replay_saved: number }
type Detail = Row & { chat: ChatMessage[]; moments: Moment[] }

// Past and current sessions, with their chat log and moments. The review screen (M7) builds on this.
export default function Sessions() {
  const [rows, setRows] = useState<Row[]>([])
  const [open, setOpen] = useState<Detail | null>(null)
  const status = useEngine((s) => s.status)
  const current = status?.session.id
  useEffect(() => {
    void fetch('/api/sessions').then((r) => r.json()).then(setRows)
  }, [status?.session.state, status?.session.id])
  const load = async (id: string) => setOpen((await (await fetch(`/api/sessions/${id}`)).json()) as Detail)
  const when = (t: number) => new Date(t * 1000).toLocaleString()
  const mmss = (v: number) => `${Math.floor(v / 60)}:${String(Math.floor(v % 60)).padStart(2, '0')}`
  return (
    <div className="p-5 grid grid-cols-1 lg:grid-cols-[380px_1fr] gap-4 min-h-0">
      <section className="flex flex-col gap-2">
        <h1 className="text-lg font-semibold">Sessions</h1>
        <div className="text-xs text-dim">The overlay and the per-session budget follow the current session. Closing the app pauses it; it comes back on the next launch.</div>
        <div className="rounded-xl bg-surface border border-line divide-y divide-line overflow-auto">
          {rows.length === 0 && <div className="p-3 text-dim text-sm">No sessions yet. Press Start session.</div>}
          {rows.map((r) => (
            <button key={r.id} onClick={() => void load(r.id)} className={`w-full text-left px-3 py-2 text-xs hover:bg-raised ${open?.id === r.id ? 'bg-raised' : ''}`}>
              <div className="flex items-center gap-2">
                <span className="font-semibold text-text">{r.title ?? r.id}</span>
                <span className={`px-1.5 rounded-full border ${r.id === current ? (r.state === 'live' ? 'text-ok border-ok/40' : 'text-warn border-warn/40') : 'text-dim border-line'}`}>{r.id === current ? r.state : 'ended'}</span>
                <span className="ml-auto text-dim tabular-nums">{mmss(r.duration_s)}</span>
              </div>
              <div className="text-dim mt-0.5">{when(r.started_at)} · {r.messages} messages · {r.moments} moments{r.summary?.api_spend_usd !== undefined ? ` · $${r.summary.api_spend_usd.toFixed(4)} API` : ''}</div>
            </button>
          ))}
        </div>
      </section>
      <section className="flex flex-col gap-3 min-w-0">
        {!open ? <div className="text-dim text-sm">Pick a session to read its log and moments.</div> : (
          <>
            <div className="flex items-baseline gap-3"><h2 className="text-lg font-semibold">{open.title ?? open.id}</h2><span className="text-xs text-dim">{when(open.started_at)} · {open.messages} messages</span></div>
            <div className="grid grid-cols-1 xl:grid-cols-[1fr_300px] gap-3 min-h-0">
              <div className="rounded-xl bg-surface border border-line p-3 flex flex-col gap-1.5 max-h-[70vh] overflow-auto">
                {open.chat.map((m) => (
                  <div key={m.id ?? m.ts} className="text-sm" style={{ borderLeft: `3px solid ${m.color}`, paddingLeft: 8 }}>
                    <span className="font-semibold text-xs" style={{ color: m.color }}>{m.handle}</span>
                    {m.addressed_to && m.addressed_to !== 'streamer' && <span className="text-xs text-dim"> ↳ {m.addressed_to}</span>}
                    {m.key_moment && <span className="text-xs text-accent"> ★ {m.key_moment}</span>}
                    <span className="text-xs text-dim ml-2">{new Date(m.ts * 1000).toLocaleTimeString()}</span>
                    <div>{m.text}</div>
                  </div>
                ))}
              </div>
              <div className="rounded-xl bg-surface border border-line p-3 text-xs flex flex-col gap-1.5">
                <div className="text-dim tracking-widest font-semibold">MOMENTS</div>
                {open.moments.length === 0 && <div className="text-dim">none</div>}
                {open.moments.map((mo) => (
                  <div key={mo.id} className="flex flex-col">
                    <div className="flex gap-2"><span className="font-semibold">{mo.title}</span><span className="ml-auto text-dim">{new Date(mo.ts * 1000).toLocaleTimeString()}</span></div>
                    <div className="text-dim">{mo.marked_by} · score {mo.reaction_score.toFixed(2)} · {mo.replay_saved ? 'replay saved' : 'replay not saved (mock OBS)'}</div>
                  </div>
                ))}
              </div>
            </div>
          </>
        )}
      </section>
    </div>
  )
}
