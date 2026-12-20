import { useEffect, useRef, useState } from 'react'
import { connect, useEngine } from './app/ws'
import Cast from './screens/Cast'
import DirectorPanel from './screens/DirectorPanel'
import SessionBar from './screens/SessionBar'
import Sessions from './screens/Sessions'
import MemoryScreen from './screens/Memory'
import ReviewScreen from './screens/Review'

const usd = (v: number | undefined, d = 2) => (v ?? 0).toFixed(d)

// Live screen: chat with persona colours and thread marks, engine events with Director notes,
// Director controls, scenario player and the budget panel reading straight from the ledger.
export default function App() {
  const { connected, authed, status, events, chat, send } = useEngine()
  const [text, setText] = useState('')
  const [screen, setScreen] = useState<'live' | 'cast' | 'sessions' | 'memory' | 'review'>('live')

  useEffect(() => {
    connect()
  }, [])

  // Keep the newest message in view, like a real chat (scroll the column only, never the page).
  const chatBox = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    const el = chatBox.current
    if (el) el.scrollTop = el.scrollHeight
  }, [chat])

  const say = (e: React.FormEvent) => {
    e.preventDefault()
    if (!text.trim()) return
    send({ type: 'say', text })
    setText('')
  }

  const b = status?.budget
  const monthPct = b ? Math.min(100, (b.spent_month_usd / Math.max(b.monthly_usd, 1e-9)) * 100) : 0
  const sessPct = b ? Math.min(100, (b.spent_session_usd / Math.max(b.session_usd, 1e-9)) * 100) : 0
  const tierColor = b?.tier === 'silent' ? 'text-warn' : b?.tier === 'lowcost' || b?.tier === 'lean' ? 'text-warn' : 'text-ok'

  return (
    <div className="min-h-full flex flex-col">
      <header className="flex items-center gap-4 px-5 py-3 border-b border-line bg-surface">
        <div className="flex items-center gap-2.5">
          <div className="w-7 h-7 rounded-lg bg-accent" aria-hidden="true" />
          <span className="font-bold tracking-wide">CHATTERBOX</span>
        </div>
        <span className={`text-xs px-2.5 py-1 rounded-full border border-line ${connected ? 'text-ok' : 'text-warn'}`}>
          {connected ? (authed ? 'engine connected' : 'connected, read-only') : 'reconnecting…'}
        </span>
        {status && (
          <span className="text-xs text-muted">
            v{status.version} · mode <b className="text-text">{status.mode}</b> · budget ${status.budget.monthly_usd}/mo · ${status.budget.session_usd}/session
            {status.network_guard && <span className="ml-2 text-ok">· network guard on</span>}
          </span>
        )}
        <nav className="flex gap-1 ml-4" aria-label="screens">
          {(['live', 'cast', 'sessions', 'memory', 'review'] as const).map((s) => (
            <button key={s} onClick={() => setScreen(s)} className={`text-xs px-3 py-1 rounded-full border ${screen === s ? 'border-accent text-accent' : 'border-line text-muted'}`} aria-current={screen === s ? 'page' : undefined}>
              {s === 'live' ? 'Live' : s === 'cast' ? 'Cast' : s === 'sessions' ? 'Sessions' : s === 'memory' ? 'Memory' : 'Review'}
            </button>
          ))}
        </nav>
        <span className="flex-1" />
        <SessionBar />
        <span className="text-xs text-dim ml-3">M7 review build</span>
      </header>

      {screen === 'cast' ? <Cast /> : screen === 'sessions' ? <Sessions /> : screen === 'memory' ? <MemoryScreen /> : screen === 'review' ? <ReviewScreen /> : (
      <main className="flex-1 grid grid-cols-1 lg:grid-cols-[1fr_1fr_320px] gap-4 p-5 min-h-0">
        <section className="flex flex-col gap-3 min-w-0">
          <h1 className="text-lg font-semibold">Chat</h1>
          <div ref={chatBox} className="flex-1 overflow-auto rounded-xl bg-surface border border-line p-3 flex flex-col gap-2" aria-live="polite">
            {chat.length === 0 && <div className="text-dim text-sm">Say something and the (mock) audience answers.</div>}
            {chat.map((m, i) => (
              <div key={i} className={`rounded-lg bg-raised border px-3 py-2 ${m.key_moment ? 'border-accent/60' : 'border-line'}`} style={{ borderLeftColor: m.color, borderLeftWidth: 3 }}>
                <div className="flex items-center gap-2 text-xs flex-wrap">
                  <span className="font-semibold" style={{ color: m.color }}>{m.handle}</span>
                  {m.addressed_handle && <span className="text-muted">↳ @{m.addressed_handle}</span>}
                  <span className="text-dim">{m.kind !== 'bank' ? m.kind : m.trigger}{m.lang !== 'en' ? ` · ${m.lang}` : ''}</span>
                  {m.key_moment && <span className="px-1.5 rounded bg-accent/15 text-accent">★ {m.key_moment.replace('_', ' ')}</span>}
                  {m.memory && <span className="px-1.5 rounded bg-ok/15 text-ok" title={m.memory.text}>↺ remembers{m.memory.night ? ` · night ${m.memory.night}` : ''}</span>}
                  {m.kind === 'stance' && <span className="px-1.5 rounded bg-warn/15 text-warn">⚡ {m.topic ? m.topic.replace('_', ' ') : 'stance'}</span>}
                  <span className={`px-1.5 rounded ${m.source.startsWith('llm') ? 'bg-ok/15 text-ok' : 'bg-warn/15 text-warn'}`}>
                    {m.source.startsWith('llm') ? `model · $${usd(m.usd, 6)}` : `banter · free${m.reason ? ` · ${m.reason}` : ''}`}
                  </span>
                  <span className="text-dim ml-auto tabular-nums">{new Date(m.ts * 1000).toLocaleTimeString()}</span>
                </div>
                <div className="text-sm mt-1">{m.text}</div>
              </div>
            ))}
          </div>
          <form onSubmit={say} className="flex gap-2">
            <label htmlFor="say" className="sr-only">Say something to chat</label>
            <input
              id="say"
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="Type what you'd say on mic… (stands in for speech-to-text in Phase 1)"
              className="flex-1 h-10 px-3 rounded-lg bg-raised border border-line outline-none focus:border-accent text-sm"
            />
            <button type="submit" disabled={!authed} className="h-10 px-4 rounded-lg bg-accent text-[#141413] text-sm font-semibold disabled:opacity-50">Say</button>
          </form>
        </section>

        <section className="flex flex-col gap-3 min-w-0">
          <h2 className="text-lg font-semibold">Engine events</h2>
          <div className="flex-1 overflow-auto rounded-xl bg-surface border border-line p-3 font-mono text-xs leading-6">
            {events.length === 0 && <div className="text-dim">Waiting for events…</div>}
            {events.map((ev, i) => (
              <div key={i} className="flex gap-3">
                <span className="text-dim tabular-nums">{new Date(ev.ts * 1000).toLocaleTimeString()}</span>
                <span className={ev.type.startsWith('speech') || ev.type.startsWith('scene') ? 'text-ok' : ev.type.startsWith('budget') || ev.type.startsWith('clip') ? 'text-warn' : ev.type.startsWith('provider') || ev.type.startsWith('director') || ev.type.startsWith('session') || ev.type.startsWith('memory') ? 'text-accent' : 'text-muted'}>{ev.type}</span>
                <span className={`truncate ${ev.type === 'director.note' ? 'text-text' : 'text-muted'}`}>{ev.type === 'director.note' ? String(ev.data.text) : JSON.stringify(ev.data)}</span>
              </div>
            ))}
          </div>
        </section>

        <aside className="flex flex-col gap-3 text-sm overflow-auto">
          <DirectorPanel />
          <h2 className="text-xs font-semibold tracking-widest text-dim mt-2">BUDGET · API SPEND</h2>
          <div className="rounded-xl bg-surface border border-line p-3 flex flex-col gap-2">
            <Meter label="This session" spent={b?.spent_session_usd} limit={b?.session_usd} pct={sessPct} />
            <Meter label="This month" spent={b?.spent_month_usd} limit={b?.monthly_usd} pct={monthPct} />
            <div className="flex justify-between text-xs pt-1">
              <span className="text-muted">Governor tier</span>
              <span className={`font-semibold uppercase ${tierColor}`}>{b?.tier ?? '…'}{b?.exhausted ? ' · exhausted' : ''}</span>
            </div>
            <div className="flex justify-between text-xs"><span className="text-muted">In flight (reserved)</span><span className="tabular-nums">${usd(b?.in_flight_usd, 4)}</span></div>
            <div className="flex justify-between text-xs">
              <span className="text-muted">Unknown outcome (held)</span>
              <span className={`tabular-nums ${b && b.unknown_rows > 0 ? 'text-warn' : ''}`}>${usd(b?.unknown_usd, 4)}{b && b.unknown_rows > 0 ? ` · ${b.unknown_rows} row${b.unknown_rows > 1 ? 's' : ''}` : ''}</span>
            </div>
            <div className="flex justify-between text-xs"><span className="text-muted">Calls held back by budget</span><span className="tabular-nums">{b?.denied_calls ?? 0}</span></div>
            <div className="flex justify-between text-xs"><span className="text-muted">Replies model / local</span><span className="tabular-nums">{status?.chat.provider_replies ?? 0} / {status?.chat.local_replies ?? 0}</span></div>
            <div className="text-xs text-dim pt-1">{b?.count_simulated ? 'Simulated (mock) spend counts, so the gate is exercised for real.' : 'Simulated spend is recorded but not counted.'}</div>
          </div>

          <h2 className="text-xs font-semibold tracking-widest text-dim mt-2">ELECTRICITY · ESTIMATE ONLY</h2>
          <div className="rounded-xl bg-surface border border-line p-3 flex flex-col gap-1">
            <div className="flex justify-between"><span className="text-muted">Local processing</span><span className="tabular-nums">~${usd(status?.electricity.est_usd_per_hour)}/h</span></div>
            <div className="text-xs text-dim">Not API spend. Never counted against a budget, never in the ledger.</div>
          </div>

          <h2 className="text-xs font-semibold tracking-widest text-dim mt-2">OBS · OVERLAY</h2>
          <div className="rounded-xl bg-surface border border-line p-3 flex flex-col gap-1.5 text-xs">
            <div className="flex items-center gap-2">
              <code className="font-mono text-text truncate flex-1">{status?.overlay.url ?? '…'}</code>
              <button onClick={() => void navigator.clipboard?.writeText(status?.overlay.url ?? '')} className="px-2 py-0.5 rounded border border-line text-muted">copy</button>
            </div>
            <div className="text-dim">Add as a Browser Source: URL above, width 1920, height 1080, transparent background. Options: <code>?position=bottom-right&amp;scale=1.3&amp;max=6&amp;ttl=20&amp;style=compact</code>.</div>
            <div className="flex justify-between pt-1"><span className="text-muted">OBS connection</span><span className={status?.obs.connected ? 'text-ok' : 'text-warn'}>{status?.obs.mode === 'mock' ? 'mock · not connected' : status?.obs.connected ? 'connected' : 'not connected'}</span></div>
            <div className="flex justify-between"><span className="text-muted">Replay saves requested</span><span className="tabular-nums">{status?.obs.requests_logged ?? 0} (logged only)</span></div>
            <div className="text-dim">{status?.obs.note}</div>
          </div>

          <h2 className="text-xs font-semibold tracking-widest text-dim mt-2">ROLES</h2>
          <div className="rounded-xl bg-surface border border-line divide-y divide-line">
            {status ? Object.entries(status.roles).map(([role, target]) => (
              <div key={role} className="flex justify-between px-3 py-1.5 text-xs">
                <span className="text-muted">{role}</span>
                <span className="font-mono">{target}</span>
              </div>
            )) : <div className="px-3 py-2 text-dim">…</div>}
          </div>
        </aside>
      </main>
      )}
    </div>
  )
}

function Meter({ label, spent, limit, pct }: { label: string; spent?: number; limit?: number; pct: number }) {
  const over = pct >= 100
  return (
    <div>
      <div className="flex justify-between">
        <span className="text-muted">{label}</span>
        <span className="tabular-nums">${usd(spent, 4)} <span className="text-dim">/ ${usd(limit)}</span></span>
      </div>
      <div className="h-1.5 mt-1 rounded bg-raised overflow-hidden" role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100} aria-label={label}>
        <div className={`h-full ${over ? 'bg-warn' : pct > 80 ? 'bg-warn' : 'bg-ok'}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}
