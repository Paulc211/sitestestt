import { useEffect, useState } from 'react'
import { fetchCast, fetchSample, updatePersona, type PersonaPublic } from '../app/api'
import { useEngine } from '../app/ws'

// Cast screen: read each voice bible, preview lines per trigger, mute a persona, set how often it speaks.
// The bibles are data files in config/personas/; this screen edits only the per-user overrides.
export default function Cast() {
  const [cast, setCast] = useState<PersonaPublic[]>([])
  const [open, setOpen] = useState<string | null>(null)
  const events = useEngine((s) => s.events)

  useEffect(() => {
    void fetchCast().then(setCast)
  }, [])
  // Refresh counts when chat moves or a persona is toggled elsewhere.
  useEffect(() => {
    const last = events[events.length - 1]
    if (last && (last.type === 'chat.message' || last.type === 'cast.changed')) void fetchCast().then(setCast)
  }, [events])

  const patch = async (id: string, p: { enabled?: boolean; activity?: number }) => {
    const updated = await updatePersona(id, p)
    setCast((cs) => cs.map((c) => (c.id === id ? { ...c, ...updated, session: c.session } : c)))
  }

  return (
    <div className="p-5 flex flex-col gap-4 overflow-auto">
      <div className="flex items-baseline gap-3">
        <h1 className="text-lg font-semibold">Cast</h1>
        <span className="text-xs text-dim">
          {cast.filter((c) => c.enabled).length} of {cast.length} active · {cast.reduce((n, c) => n + c.bank_size, 0)} lines in the banks
        </span>
      </div>
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        {cast.map((p) => (
          <PersonaCard key={p.id} p={p} expanded={open === p.id} onToggle={() => setOpen(open === p.id ? null : p.id)} onPatch={(x) => patch(p.id, x)} />
        ))}
      </div>
    </div>
  )
}

type CardProps = { p: PersonaPublic; expanded: boolean; onToggle: () => void; onPatch: (x: { enabled?: boolean; activity?: number }) => void }

function PersonaCard({ p, expanded, onToggle, onPatch }: CardProps) {
  const [trigger, setTrigger] = useState('crash')
  const [lines, setLines] = useState<string[]>([])
  const triggers = Object.keys(p.bank_by_trigger)
  const es = p.languages.es + p.languages.mix

  useEffect(() => {
    if (expanded) void fetchSample(p.id, trigger, 5).then(setLines)
  }, [expanded, trigger, p.id])

  return (
    <section className={`rounded-xl bg-surface border border-line ${p.enabled ? '' : 'opacity-60'}`}>
      <header className="flex items-center gap-3 px-4 py-3 flex-wrap">
        <span className="w-9 h-9 rounded-full grid place-items-center font-bold text-[#141413]" style={{ background: p.color }} aria-hidden="true">
          {p.name[0]}
        </span>
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="font-semibold" style={{ color: p.color }}>{p.handle}</span>
            <span className="text-xs text-dim">{p.archetype}</span>
          </div>
          <div className="text-xs text-muted truncate">
            {p.bank_size} lines · {es > 0 ? `${Math.round((es / p.bank_size) * 100)}% Spanish/Spanglish` : 'English only'} · {p.session.messages} said this session{p.nights ? ` · ${p.nights} night${p.nights === 1 ? '' : 's'} attended` : ''}
          </div>
        </div>
        <span className="flex-1" />
        <label className="flex items-center gap-2 text-xs text-muted">
          <span>activity</span>
          <input type="range" min={0} max={1} step={0.05} value={p.activity} onChange={(e) => onPatch({ activity: Number(e.target.value) })} aria-label={`${p.handle} activity`} className="w-24 accent-[var(--color-accent)]" />
          <span className="tabular-nums w-8">{Math.round(p.activity * 100)}%</span>
        </label>
        <button onClick={() => onPatch({ enabled: !p.enabled })} className={`text-xs px-2.5 py-1 rounded-full border ${p.enabled ? 'border-line text-muted hover:text-warn' : 'border-warn text-warn'}`}>
          {p.enabled ? 'mute' : 'muted · unmute'}
        </button>
        <button onClick={onToggle} className="text-xs px-2.5 py-1 rounded-full border border-line text-muted" aria-expanded={expanded}>
          {expanded ? 'close' : 'voice bible'}
        </button>
      </header>
      {expanded && (
        <div className="border-t border-line px-4 py-3 grid grid-cols-1 lg:grid-cols-2 gap-4 text-sm">
          <div className="flex flex-col gap-3">
            <p className="text-muted leading-relaxed">{p.identity}</p>
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
              <dt className="text-dim">vocabulary</dt><dd>{p.voice.vocabulary}</dd>
              <dt className="text-dim">sentences</dt><dd>{p.voice.sentence_length} · {p.voice.punctuation}</dd>
              <dt className="text-dim">emoji budget</dt><dd>{p.voice.emoji_budget} · caps {p.voice.caps}</dd>
              <dt className="text-dim">language</dt><dd>{p.voice.language_mix}% Spanish by default</dd>
              <dt className="text-dim">threshold</dt><dd>{p.threshold}{p.threshold >= 0.6 ? ' (lurker: reacts only to big moments)' : ''}</dd>
              <dt className="text-dim">never says</dt><dd>{p.blacklist.join(', ') || '—'}</dd>
            </dl>
            <div>
              <div className="text-xs text-dim mb-1">relationships</div>
              <ul className="text-xs flex flex-col gap-0.5">
                {p.relationships.map((r) => {
                  const h = p.history?.[r.to]
                  return (
                    <li key={r.to}>
                      <span className="text-muted">{r.to}</span> · {r.kind} · <span className="text-dim">{r.note}</span>
                      {h && (h.interactions > 0 || h.shared_nights > 0) && <span className="text-accent"> · {h.interactions} exchanges over {h.shared_nights} night{h.shared_nights === 1 ? '' : 's'}</span>}
                    </li>
                  )
                })}
              </ul>
            </div>
            {p.opinions?.length > 0 && (
              <div>
                <div className="text-xs text-dim mb-1">opinions they hold for good</div>
                <ul className="text-xs flex flex-col gap-0.5">
                  {p.opinions.map((o) => (
                    <li key={o.topic}><span className="text-muted">{o.topic.replace('_', ' ')}</span> · <span className={o.side === 'for' ? 'text-ok' : 'text-warn'}>{o.side}</span> · “{o.stance}”</li>
                  ))}
                </ul>
              </div>
            )}
            <div>
              <div className="text-xs text-dim mb-1">interests</div>
              <div className="flex flex-wrap gap-1">
                {Object.entries(p.interests).sort((a, b) => b[1] - a[1]).map(([t, w]) => (
                  <span key={t} className="text-xs px-1.5 py-0.5 rounded bg-raised border border-line" style={{ opacity: 0.4 + w * 0.6 }}>{t} {Math.round(w * 100)}</span>
                ))}
              </div>
            </div>
          </div>
          <div className="flex flex-col gap-3">
            <div>
              <div className="text-xs text-dim mb-1">in their words</div>
              <ul className="flex flex-col gap-1">
                {p.examples.map((e) => <li key={e} className="rounded bg-raised border border-line px-2 py-1 text-xs">{e}</li>)}
              </ul>
            </div>
            <div>
              <div className="flex items-center gap-2 mb-1">
                <span className="text-xs text-dim">sample lines for</span>
                <select value={trigger} onChange={(e) => setTrigger(e.target.value)} className="text-xs bg-raised border border-line rounded px-1.5 py-0.5" aria-label="trigger">
                  {triggers.map((t) => <option key={t} value={t}>{t} ({p.bank_by_trigger[t]})</option>)}
                </select>
                <button onClick={() => void fetchSample(p.id, trigger, 5).then(setLines)} className="text-xs text-accent">reroll</button>
              </div>
              <ul className="flex flex-col gap-1">
                {lines.map((l) => <li key={l} className="rounded px-2 py-1 text-xs border border-line" style={{ borderLeftColor: p.color, borderLeftWidth: 3 }}>{l}</li>)}
              </ul>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}
