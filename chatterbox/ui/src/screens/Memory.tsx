import { useCallback, useEffect, useState } from 'react'
import { useEngine, getToken } from '../app/ws'

// What the audience remembers across nights: lore, promises, running jokes, disagreements, stats,
// and the relationships between personas (and with you). Browse, edit, forget, restore.
type Memory = {
  id: number
  kind: 'lore' | 'promise' | 'joke' | 'stance_clash' | 'stat'
  text: string
  topic: string | null
  persona_id: string | null
  participants: string[]
  origin_session: string | null
  night: number | null
  count: number
  strength: number
  times_used: number
  last_used_at: number | null
  forgotten: boolean
  data: Record<string, unknown>
}
type Summary = {
  night: number | null
  nights_remembered: number
  by_kind: Record<string, number>
  total: number
  forgotten: number
  references_this_session: number
  max_references_per_session: number
  recent: { ts: number; memory_id: number; kind: string; persona_id: string }[]
}
type Relationship = { a: string; b: string; dynamic: string; strength: number; interactions: number; shared_nights: number; note: string | null }

const KINDS: { key: Memory['kind'] | 'all'; label: string; blurb: string }[] = [
  { key: 'all', label: 'All', blurb: '' },
  { key: 'lore', label: 'Lore', blurb: 'episodes the room lived through, quoted as "remember when"' },
  { key: 'promise', label: 'Promises', blurb: 'things you said you would do' },
  { key: 'joke', label: 'Running jokes', blurb: 'motifs with an all-time count; brought up once they have come up twice' },
  { key: 'stance_clash', label: 'Disagreements', blurb: 'topics two personas argue about, with the rounds so far' },
  { key: 'stat', label: 'Stats', blurb: 'all-time counters the lines can cite' },
]

async function api(path: string, method: string, body?: unknown) {
  const r = await fetch(path, {
    method,
    headers: { 'content-type': 'application/json', 'X-Chatterbox-Token': await getToken() },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!r.ok) throw new Error(`${method} ${path}: ${r.status}`)
  return r.json()
}

export default function MemoryScreen() {
  const status = useEngine((s) => s.status)
  const cast = status?.cast ?? {}
  const [kind, setKind] = useState<Memory['kind'] | 'all'>('all')
  const [persona, setPersona] = useState<string>('')
  const [q, setQ] = useState('')
  const [showForgotten, setShowForgotten] = useState(false)
  const [rows, setRows] = useState<Memory[]>([])
  const [summary, setSummary] = useState<Summary | null>(null)
  const [rels, setRels] = useState<Relationship[]>([])
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null)
  const [confirmWipe, setConfirmWipe] = useState(false)

  const load = useCallback(async () => {
    const p = new URLSearchParams()
    if (kind !== 'all') p.set('kind', kind)
    if (persona) p.set('persona', persona)
    if (q.trim()) p.set('q', q.trim())
    if (showForgotten) p.set('forgotten', 'true')
    const [m, s, r] = await Promise.all([
      fetch(`/api/memory?${p}`).then((x) => x.json()),
      fetch('/api/memory/summary').then((x) => x.json()),
      fetch('/api/memory/relationships').then((x) => x.json()),
    ])
    setRows(m as Memory[])
    setSummary(s as Summary)
    setRels(r as Relationship[])
  }, [kind, persona, q, showForgotten])

  useEffect(() => {
    void load()
  }, [load])
  // Consolidation at session end and recalls during the night change what is here.
  const events = useEngine((s) => s.events)
  const lastMemoryEvent = [...events].reverse().find((e) => e.type.startsWith('memory.'))?.ts
  useEffect(() => {
    void load()
  }, [lastMemoryEvent, load])

  const handle = (pid: string | null) => (pid ? cast[pid]?.handle ?? pid : 'the room')
  const color = (pid: string | null) => (pid ? cast[pid]?.color ?? '#9aa3b5' : '#6f7a90')
  const forget = async (m: Memory, hard = false) => {
    await api(`/api/memory/${m.id}${hard ? '?hard=true' : ''}`, 'DELETE')
    await load()
  }
  const restore = async (m: Memory) => {
    await api(`/api/memory/${m.id}/restore`, 'POST')
    await load()
  }
  const saveEdit = async () => {
    if (!editing) return
    await api(`/api/memory/${editing.id}`, 'PUT', { text: editing.text })
    setEditing(null)
    await load()
  }
  const wipe = async () => {
    await api('/api/memory/forget', 'POST', { all: true })
    setConfirmWipe(false)
    await load()
  }

  const pairs = rels.filter((r) => r.b !== 'streamer')
  const withYou = rels.filter((r) => r.b === 'streamer').sort((a, b) => b.shared_nights - a.shared_nights || b.interactions - a.interactions)

  return (
    <div className="p-5 grid grid-cols-1 xl:grid-cols-[1fr_360px] gap-4 min-h-0">
      <section className="flex flex-col gap-3 min-w-0">
        <div className="flex items-baseline gap-3 flex-wrap">
          <h1 className="text-lg font-semibold">Memory</h1>
          {summary && (
            <span className="text-xs text-dim">
              {summary.nights_remembered} night{summary.nights_remembered === 1 ? '' : 's'} remembered · {summary.total} memories
              {summary.forgotten ? ` · ${summary.forgotten} forgotten` : ''} · brought up {summary.references_this_session}/{summary.max_references_per_session} times tonight
            </span>
          )}
        </div>
        <p className="text-xs text-dim max-w-3xl">
          Everything here was written by the local pass at the end of a night, from what you said, what happened on screen and what chat said to each other.
          A persona only brings a memory up through its own lines, a few times a night at most. Forgetting something removes it everywhere: it is never said again, even if a line was already planned.
        </p>
        <div className="flex flex-wrap gap-2 items-center">
          {KINDS.map((k) => (
            <button key={k.key} onClick={() => setKind(k.key)} title={k.blurb} className={`text-xs px-2.5 py-1 rounded-full border ${kind === k.key ? 'border-accent text-accent' : 'border-line text-muted'}`}>
              {k.label}{summary && k.key !== 'all' && summary.by_kind[k.key] ? ` ${summary.by_kind[k.key]}` : ''}
            </button>
          ))}
          <select value={persona} onChange={(e) => setPersona(e.target.value)} className="text-xs bg-raised border border-line rounded px-1.5 py-1" aria-label="persona">
            <option value="">anyone</option>
            {Object.entries(cast).map(([id, p]) => <option key={id} value={id}>{p.handle}</option>)}
          </select>
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="search" className="text-xs bg-raised border border-line rounded px-2 py-1 w-40" aria-label="search memories" />
          <label className="text-xs text-muted flex items-center gap-1"><input type="checkbox" checked={showForgotten} onChange={(e) => setShowForgotten(e.target.checked)} /> show forgotten</label>
          <span className="flex-1" />
          {confirmWipe ? (
            <span className="text-xs flex items-center gap-2 text-warn">forget everything? <button onClick={() => void wipe()} className="px-2 py-0.5 rounded border border-warn">yes, forget all</button><button onClick={() => setConfirmWipe(false)} className="px-2 py-0.5 rounded border border-line text-muted">cancel</button></span>
          ) : (
            <button onClick={() => setConfirmWipe(true)} className="text-xs px-2 py-1 rounded border border-line text-muted">forget all…</button>
          )}
        </div>
        {kind !== 'all' && <div className="text-xs text-dim">{KINDS.find((k) => k.key === kind)?.blurb}</div>}
        <div className="rounded-xl bg-surface border border-line divide-y divide-line">
          {rows.length === 0 && <div className="p-4 text-sm text-dim">Nothing remembered yet. End a session and the audience consolidates the night.</div>}
          {rows.map((m) => (
            <div key={m.id} className={`px-3 py-2 text-sm flex flex-col gap-1 ${m.forgotten ? 'opacity-50' : ''}`}>
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-[10px] uppercase tracking-wider px-1.5 py-0.5 rounded bg-raised border border-line text-muted">{m.kind.replace('_', ' ')}</span>
                {editing?.id === m.id ? (
                  <input value={editing.text} onChange={(e) => setEditing({ id: m.id, text: e.target.value })} onKeyDown={(e) => { if (e.key === 'Enter') void saveEdit(); if (e.key === 'Escape') setEditing(null) }} className="flex-1 min-w-[200px] bg-raised border border-accent rounded px-2 py-0.5 text-sm" aria-label="memory text" autoFocus />
                ) : (
                  <span className={`font-medium ${m.forgotten ? 'line-through' : ''}`}>{m.text}</span>
                )}
                {m.kind === 'joke' && <span className="text-xs text-accent">× {m.count}</span>}
                {m.kind === 'stance_clash' && <span className="text-xs text-accent">{m.count} round{m.count === 1 ? '' : 's'}</span>}
                {m.kind === 'stat' && <span className="text-xs text-accent">{m.count}</span>}
                {m.kind === 'promise' && m.data.kept !== undefined && m.data.kept !== null && <span className={`text-xs ${m.data.kept ? 'text-ok' : 'text-warn'}`}>{m.data.kept ? 'kept' : 'not kept'}</span>}
                <span className="ml-auto text-xs text-dim tabular-nums">{m.night ? `night ${m.night}` : ''}{m.kind === 'lore' && m.count > 1 ? ` · happened ${m.count}×` : ''}{m.times_used ? ` · brought up ${m.times_used}×` : ''}</span>
              </div>
              <div className="flex items-center gap-2 text-xs text-dim flex-wrap">
                {m.participants.length > 0 && (
                  <span className="flex items-center gap-1">
                    {m.kind === 'stance_clash' ? 'between' : 'there:'}
                    {m.participants.map((pid) => <span key={pid} style={{ color: color(pid) }}>{handle(pid)}</span>)}
                  </span>
                )}
                {m.persona_id && <span>owner <span style={{ color: color(m.persona_id) }}>{handle(m.persona_id)}</span></span>}
                {typeof m.data.quote === 'string' && <span className="italic truncate max-w-md">“{m.data.quote}”</span>}
                <span>strength {m.strength.toFixed(2)}</span>
                <span className="ml-auto flex gap-2">
                  {!m.forgotten && editing?.id !== m.id && <button onClick={() => setEditing({ id: m.id, text: m.text })} className="text-muted hover:text-text">edit</button>}
                  {editing?.id === m.id && <><button onClick={() => void saveEdit()} className="text-accent">save</button><button onClick={() => setEditing(null)} className="text-muted">cancel</button></>}
                  {!m.forgotten ? <button onClick={() => void forget(m)} className="text-warn">forget</button> : <><button onClick={() => void restore(m)} className="text-ok">restore</button><button onClick={() => void forget(m, true)} className="text-warn">delete for good</button></>}
                </span>
              </div>
            </div>
          ))}
        </div>
      </section>
      <aside className="flex flex-col gap-3 text-sm">
        <h2 className="text-xs font-semibold tracking-widest text-dim">WITH YOU</h2>
        <div className="rounded-xl bg-surface border border-line divide-y divide-line text-xs">
          {withYou.length === 0 && <div className="p-3 text-dim">No nights yet.</div>}
          {withYou.map((r) => (
            <div key={r.a} className="px-3 py-1.5 flex items-center gap-2">
              <span className="font-semibold" style={{ color: color(r.a) }}>{handle(r.a)}</span>
              <span className="text-muted">{r.dynamic}</span>
              <span className="ml-auto text-dim tabular-nums">{r.shared_nights} night{r.shared_nights === 1 ? '' : 's'} · {r.interactions} msgs</span>
            </div>
          ))}
        </div>
        <h2 className="text-xs font-semibold tracking-widest text-dim mt-2">BETWEEN THEM</h2>
        <div className="rounded-xl bg-surface border border-line divide-y divide-line text-xs">
          {pairs.length === 0 && <div className="p-3 text-dim">Relationships appear after the first night.</div>}
          {pairs.slice(0, 30).map((r) => (
            <div key={`${r.a}-${r.b}`} className="px-3 py-1.5 flex flex-col gap-0.5">
              <div className="flex items-center gap-1.5">
                <span className="font-semibold" style={{ color: color(r.a) }}>{handle(r.a)}</span>
                <span className="text-dim">→</span>
                <span className="font-semibold" style={{ color: color(r.b) }}>{handle(r.b)}</span>
                <span className="text-muted">· {r.dynamic}</span>
                <span className="ml-auto text-dim tabular-nums">{r.interactions} exchanges · {r.shared_nights} night{r.shared_nights === 1 ? '' : 's'}</span>
              </div>
              <div className="h-1 rounded bg-raised overflow-hidden" role="progressbar" aria-valuenow={Math.round(r.strength * 100)} aria-valuemin={0} aria-valuemax={100} aria-label={`${handle(r.a)} to ${handle(r.b)} strength`}>
                <div className="h-full bg-accent/70" style={{ width: `${Math.round(r.strength * 100)}%` }} />
              </div>
              {r.note && <div className="text-dim truncate">{r.note}</div>}
            </div>
          ))}
        </div>
        {summary && summary.recent.length > 0 && (
          <>
            <h2 className="text-xs font-semibold tracking-widest text-dim mt-2">BROUGHT UP TONIGHT</h2>
            <div className="rounded-xl bg-surface border border-line divide-y divide-line text-xs">
              {summary.recent.slice().reverse().map((r, i) => (
                <div key={i} className="px-3 py-1.5 flex gap-2"><span style={{ color: color(r.persona_id) }}>{handle(r.persona_id)}</span><span className="text-muted">{r.kind.replace('_', ' ')} #{r.memory_id}</span><span className="ml-auto text-dim">{new Date(r.ts * 1000).toLocaleTimeString()}</span></div>
              ))}
            </div>
          </>
        )}
      </aside>
    </div>
  )
}
