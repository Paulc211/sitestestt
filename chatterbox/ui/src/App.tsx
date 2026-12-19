import { useEffect, useState } from 'react'
import { connect, useEngine } from './app/ws'

// M1: proves the plumbing. Live status from the engine, the event stream, and the typed "Say" box
// that stands in for the microphone until real speech-to-text arrives in Phase 2.
export default function App() {
  const { connected, status, events, send } = useEngine()
  const [text, setText] = useState('')

  useEffect(() => {
    connect()
  }, [])

  const say = (e: React.FormEvent) => {
    e.preventDefault()
    if (!text.trim()) return
    send({ type: 'say', text })
    setText('')
  }

  return (
    <div className="min-h-full flex flex-col">
      <header className="flex items-center gap-4 px-5 py-3 border-b border-line bg-surface">
        <div className="flex items-center gap-2.5">
          <div className="w-7 h-7 rounded-lg bg-accent" aria-hidden="true" />
          <span className="font-bold tracking-wide">CHATTERBOX</span>
        </div>
        <span className={`text-xs px-2.5 py-1 rounded-full border border-line ${connected ? 'text-ok' : 'text-warn'}`}>
          {connected ? 'engine connected' : 'reconnecting…'}
        </span>
        {status && (
          <span className="text-xs text-muted">
            v{status.version} · mode <b className="text-text">{status.mode}</b> · budget ${status.budget.monthly_usd}/mo · ${status.budget.session_usd}/session
          </span>
        )}
        <span className="flex-1" />
        <span className="text-xs text-dim">M1 plumbing build</span>
      </header>

      <main className="flex-1 grid grid-cols-1 lg:grid-cols-[1fr_320px] gap-4 p-5 min-h-0">
        <section className="flex flex-col gap-3 min-w-0">
          <h1 className="text-lg font-semibold">Engine events</h1>
          <div className="flex-1 overflow-auto rounded-xl bg-surface border border-line p-3 font-mono text-xs leading-6" aria-live="polite">
            {events.length === 0 && <div className="text-dim">Waiting for events…</div>}
            {events.map((ev, i) => (
              <div key={i} className="flex gap-3">
                <span className="text-dim tabular-nums">{new Date(ev.ts * 1000).toLocaleTimeString()}</span>
                <span className={ev.type.startsWith('speech') ? 'text-ok' : ev.type.startsWith('config') ? 'text-warn' : 'text-accent'}>{ev.type}</span>
                <span className="text-muted truncate">{JSON.stringify(ev.data)}</span>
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
            <button type="submit" className="h-10 px-4 rounded-lg bg-accent text-[#141413] text-sm font-semibold">Say</button>
          </form>
        </section>

        <aside className="flex flex-col gap-3 text-sm">
          <h2 className="text-xs font-semibold tracking-widest text-dim">ROLES</h2>
          <div className="rounded-xl bg-surface border border-line divide-y divide-line">
            {status ? Object.entries(status.roles).map(([role, target]) => (
              <div key={role} className="flex justify-between px-3 py-2">
                <span className="text-muted">{role}</span>
                <span className="font-mono text-xs">{target}</span>
              </div>
            )) : <div className="px-3 py-2 text-dim">…</div>}
          </div>
          <h2 className="text-xs font-semibold tracking-widest text-dim mt-2">COST</h2>
          <div className="rounded-xl bg-surface border border-line p-3 flex flex-col gap-1">
            <div className="flex justify-between"><span className="text-muted">This session</span><span className="tabular-nums">${status?.budget.spent_session_usd.toFixed(2) ?? '0.00'}</span></div>
            <div className="flex justify-between"><span className="text-muted">This month</span><span className="tabular-nums">${status?.budget.spent_month_usd.toFixed(2) ?? '0.00'}</span></div>
            <div className="text-xs text-dim pt-1">API spend only. Electricity is shown separately and never budgeted.</div>
          </div>
        </aside>
      </main>
    </div>
  )
}
