import { useEffect, useMemo, useState } from 'react'
import { useEngine } from '../app/ws'
import { getToken } from '../app/ws'

// The post-session review: what made the room, what fell flat, when it read as a conversation,
// who worked together, and what to do next stream. Everything comes from /api/review/{id};
// the analysis is local rules over the stored log and the coaching model pass is a mock in Phase 1.

type Line = { handle: string; color: string; text: string; reply: boolean; to: string | null; kind: string | null }
type Exchange = { beat_id: string; t: number; at: string; cause: 'you' | 'game' | 'audience'; cause_text: string; score: number; voices: number; depth: number; cross: number; texture: string[]; key_moment: string | null; lines: Line[]; why?: string; you_answered: boolean }
type Tip = { kind: string; priority: number; title: string; detail: string; evidence: { at: string; text: string }[] }
type Bin = { i: number; t: number; at: string; messages: number; speech: number; scene: number; you: number; game: number; audience: number; conversational: number; best: number; key_moments: string[]; driver: 'you' | 'game' | 'audience' | 'quiet' }
type Review = {
  session_id: string
  title: string | null
  night: number | null
  duration_s: number
  state: string
  scorecard: { entertaining: number; entertaining_note: string; natural: number; lead: string; you_share: number; game_share: number; audience_share: number; bids: number; bids_missed: number; bids_picked_up: number; questions_talked_over: number; dead_air_s: number; dead_air_stretches: number; messages: number; exchanges: number; verdict: string }
  drivers: Record<'you' | 'game' | 'audience', { messages: number; share: number; exchanges: number; avg_score: number }> & { by_trigger: Record<string, { exchanges: number; avg_score: number }> }
  timeline: Bin[]
  highlights: Exchange[]
  flat: { missed_bids: { at: string; text: string; why: string }[]; talked_over: { at: string; text: string; gap_s: number; next: string }[]; unanswered_nudges: { at: string; text: string; what: string }[]; away: { at: string; text: string; gone: string; promised_min: number | null; over_by_s: number | null; nudges: number } | null; dead_air: { from: string; to: string; seconds: number; away: boolean }[]; repetition: { trigger: string; from: string; to: string; count: number; voices: number[] }[]; stalled_bits: Exchange[]; count: number }
  natural: { share: number; stacked_takes: number; asked_you: number; you_answered: number; spanish_said: number; spanish_answered: number; best: Stretch | null; worst: Stretch | null; note: string }
  chemistry: { pairs: { a_handle: string; b_handle: string; replies: number; together: number; topics: string[]; avg_score: number }[]; never_crossed: { a_handle: string; b_handle: string }[]; personas: { persona_id: string; handle: string; color: string; messages: number; share: number; led: number; avg_score: number; note: string; enabled: boolean }[] }
  remembers: { id: number; kind: string; text: string; owner: string | null; kept: boolean | null }[]
  tips: Tip[]
  trend: { now: Record<string, number>; previous: { session_id: string; title: string; night: number; entertaining: number; natural: number; you_share: number; bids_missed: number; questions_talked_over: number; dead_air_s: number }[]; delta: Record<string, number>; labels: Record<string, string> }
  model_pass?: { ran: boolean; mock?: boolean; usd?: number; note: string; reason?: string }
  method: string
}
type Stretch = { from: string; to: string; messages: number; conversational: number; exchanges: Exchange[]; summary: string }
type SessionRow = { id: string; title: string | null; started_at: number; state: string; messages: number; night?: number }

const DRIVER_COLOR: Record<string, string> = { you: '#ff6a3d', game: '#4f8cff', audience: '#3ecf8e', quiet: '#2a2f3a' }
const mmss = (v: number) => `${Math.floor(v / 60)}:${String(Math.floor(v % 60)).padStart(2, '0')}`

export default function ReviewScreen() {
  const status = useEngine((s) => s.status)
  const [rows, setRows] = useState<SessionRow[]>([])
  const [sid, setSid] = useState<string | null>(null)
  const [review, setReview] = useState<Review | null>(null)
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    void fetch('/api/sessions').then((r) => r.json()).then((rs: SessionRow[]) => {
      setRows(rs)
      if (!sid) {
        const ended = rs.find((r) => r.state === 'ended' && r.messages > 0) ?? rs[0]
        if (ended) setSid(ended.id)
      }
    })
  }, [status?.session.state, status?.session.id]) // eslint-disable-line react-hooks/exhaustive-deps

  const load = async (id: string) => {
    setBusy(true)
    try {
      const r = await fetch(`/api/review/${id}`)
      setReview(r.ok ? ((await r.json()) as Review) : null)
    } finally {
      setBusy(false)
    }
  }
  useEffect(() => {
    if (sid) void load(sid)
  }, [sid])

  const rebuild = async () => {
    if (!sid) return
    setBusy(true)
    const r = await fetch(`/api/review/${sid}/rebuild`, { method: 'POST', headers: { 'X-Chatterbox-Token': await getToken() } })
    if (r.ok) setReview((await r.json()) as Review)
    setBusy(false)
  }
  const copy = async () => {
    if (!sid) return
    const md = await (await fetch(`/api/review/${sid}?format=md`)).text()
    await navigator.clipboard?.writeText(md)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  const c = review?.scorecard
  const live = review?.state !== 'ended'
  const maxMsgs = useMemo(() => Math.max(1, ...(review?.timeline.map((b) => b.messages) ?? [1])), [review])

  return (
    <div className="p-5 grid grid-cols-1 lg:grid-cols-[300px_1fr] gap-4 min-h-0">
      <section className="flex flex-col gap-2">
        <h1 className="text-lg font-semibold">Review</h1>
        <div className="text-xs text-dim">What made the room, what fell flat, when it was a conversation, who worked together, and what to do next stream. Built from the stored log when a session ends.</div>
        <div className="rounded-xl bg-surface border border-line divide-y divide-line overflow-auto max-h-[60vh]">
          {rows.length === 0 && <div className="p-3 text-dim text-sm">No sessions yet.</div>}
          {rows.map((r) => (
            <button key={r.id} onClick={() => setSid(r.id)} className={`w-full text-left px-3 py-2 text-xs hover:bg-raised ${sid === r.id ? 'bg-raised' : ''}`}>
              <div className="flex items-center gap-2"><span className="font-semibold text-text">{r.title ?? r.id}</span>{r.night ? <span className="text-dim">night {r.night}</span> : null}<span className="ml-auto text-dim">{r.state}</span></div>
              <div className="text-dim mt-0.5">{new Date(r.started_at * 1000).toLocaleString()} · {r.messages} lines</div>
            </button>
          ))}
        </div>
        {review && (
          <div className="rounded-xl bg-surface border border-line p-3 text-xs flex flex-col gap-1.5">
            <div className="text-dim tracking-widest font-semibold">HOW THIS IS MEASURED</div>
            <div className="text-muted">{review.method}</div>
            <div className="text-muted">Entertaining: {c?.entertaining_note}</div>
            <div className={review.model_pass?.ran ? 'text-warn' : 'text-dim'}>Coaching model pass: {review.model_pass?.note ?? 'not run'}{review.model_pass?.usd ? ` · $${review.model_pass.usd.toFixed(4)} simulated` : ''}</div>
          </div>
        )}
      </section>

      <section className="flex flex-col gap-3 min-w-0">
        {!review || !c ? (
          <div className="text-dim text-sm">{busy ? 'Reading the night…' : 'Pick a session.'}</div>
        ) : (
          <>
            <div className="flex items-baseline gap-3 flex-wrap">
              <h2 className="text-lg font-semibold">{review.title ?? review.session_id}</h2>
              <span className="text-xs text-dim">night {review.night} · {mmss(review.duration_s)} · {c.messages} lines in {c.exchanges} exchanges{live ? ' · so far (live)' : ''}</span>
              <span className="flex-1" />
              <button onClick={() => void copy()} className="text-xs px-2 py-0.5 rounded border border-line text-muted">{copied ? 'copied' : 'copy as text'}</button>
              <button onClick={() => void rebuild()} disabled={busy} className="text-xs px-2 py-0.5 rounded border border-line text-muted">{busy ? '…' : 'rebuild'}</button>
            </div>
            <div className="rounded-xl bg-surface border border-line p-4 text-sm leading-relaxed">{c.verdict}</div>

            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <Stat label="entertaining" value={`${c.entertaining}`} sub="/ 100" />
              <Stat label="read as conversation" value={`${c.natural}%`} sub="of lines" />
              <Stat label="your bids picked up" value={`${c.bids_picked_up} of ${c.bids}`} sub={c.questions_talked_over ? `${c.questions_talked_over} talked over` : 'none talked over'} />
              <Stat label="dead air while you were there" value={c.dead_air_stretches ? `${c.dead_air_s}s` : 'none'} sub={c.dead_air_stretches ? `${c.dead_air_stretches} stretch${c.dead_air_stretches !== 1 ? 'es' : ''}` : ''} />
            </div>

            <div className="rounded-xl bg-surface border border-line p-3 flex flex-col gap-2">
              <div className="flex items-center gap-3 text-xs">
                <span className="text-dim tracking-widest font-semibold">WHO MADE THE ROOM</span>
                {(['you', 'game', 'audience'] as const).map((k) => (
                  <span key={k} className="flex items-center gap-1"><i className="inline-block w-2.5 h-2.5 rounded-sm" style={{ background: DRIVER_COLOR[k] }} />{k} {Math.round(review.drivers[k].share * 100)}% <span className="text-dim">(avg {review.drivers[k].avg_score.toFixed(2)})</span></span>
                ))}
              </div>
              <div className="flex h-2 rounded overflow-hidden">
                {(['you', 'game', 'audience'] as const).map((k) => (
                  <div key={k} style={{ width: `${review.drivers[k].share * 100}%`, background: DRIVER_COLOR[k] }} />
                ))}
              </div>
              <div className="flex items-end gap-[2px] h-16 mt-1" aria-label="timeline">
                {review.timeline.map((b) => (
                  <div key={b.i} className="flex-1 flex flex-col justify-end items-stretch" title={`${b.at}: ${b.messages} lines, ${b.conversational} in conversation, driver ${b.driver}${b.key_moments.length ? ', ' + b.key_moments.join(', ') : ''}`}>
                    {b.key_moments.length > 0 && <span className="text-[9px] text-accent text-center leading-none">★</span>}
                    <div style={{ height: `${Math.max(2, (b.messages / maxMsgs) * 48)}px`, background: DRIVER_COLOR[b.driver], opacity: b.messages ? 0.9 : 0.5 }} className="rounded-sm" />
                    <div style={{ height: `${(b.conversational / maxMsgs) * 48}px`, marginTop: -((b.conversational / maxMsgs) * 48), background: '#ffffff' }} className="rounded-sm opacity-30" />
                  </div>
                ))}
              </div>
              <div className="flex justify-between text-[10px] text-dim"><span>0:00</span><span>bars: lines per minute by driver · lighter: lines in a conversation · ★ key moment</span><span>{mmss(review.duration_s)}</span></div>
            </div>

            <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
              <Panel title="WHAT WORKED">
                {review.highlights.length === 0 && <div className="text-dim">nothing stood out</div>}
                {review.highlights.map((h) => (
                  <ExchangeCard key={h.beat_id} e={h} />
                ))}
              </Panel>
              <Panel title="WHAT FELL FLAT">
                {review.flat.count === 0 && review.flat.dead_air.length === 0 && <div className="text-dim">nothing fell flat tonight</div>}
                {review.flat.missed_bids.map((m, i) => (
                  <Flat key={`m${i}`} at={m.at} head={`you said “${m.text}” and got nothing`} why={m.why} />
                ))}
                {review.flat.talked_over.map((t, i) => (
                  <Flat key={`t${i}`} at={t.at} head={`you asked “${t.text}” and kept talking ${t.gap_s.toFixed(0)} s later`} why={`“${t.next}”`} />
                ))}
                {review.flat.away && (
                  <Flat at={review.flat.away.at} head={`“${review.flat.away.text}”: gone ${review.flat.away.gone}`} why={review.flat.away.over_by_s && review.flat.away.over_by_s >= 60 ? `${Math.floor(review.flat.away.over_by_s / 60)} min over what you said · the room filled in ${review.flat.away.nudges} time${review.flat.away.nudges !== 1 ? 's' : ''}` : 'about what you said'} />
                )}
                {review.flat.unanswered_nudges.map((u, i) => (
                  <Flat key={`u${i}`} at={u.at} head={`the room started something (${u.what}) and you did not answer`} why={`“${u.text}”`} />
                ))}
                {review.flat.repetition.map((r, i) => (
                  <Flat key={`r${i}`} at={`${r.from}–${r.to}`} head={`${r.count}x ${r.trigger} in a row`} why={`voices went ${r.voices.join(' → ')}`} />
                ))}
                {review.flat.dead_air.map((d, i) => (
                  <Flat key={`d${i}`} at={`${d.from}–${d.to}`} head={`${d.seconds} s of nothing`} why={d.away ? 'you were away' : 'nothing said, nothing happening'} dim={d.away} />
                ))}
              </Panel>
              <Panel title="WHEN IT FELT LIKE A CONVERSATION">
                <div className="text-muted">{Math.round(review.natural.share * 100)}% of lines were in an exchange where someone replied to someone or you answered the room. The room asked you {review.natural.asked_you} thing{review.natural.asked_you !== 1 ? 's' : ''}; you answered {review.natural.you_answered}. {review.natural.stacked_takes} stacked take{review.natural.stacked_takes !== 1 ? 's' : ''}.{review.natural.spanish_said ? ` Spanish: said ${review.natural.spanish_said}, answered in Spanish ${review.natural.spanish_answered}.` : ''}</div>
                {review.natural.best && (
                  <div className="mt-1">
                    <div className="text-ok font-semibold">{review.natural.best.conversational ? 'best' : 'liveliest (nothing threaded)'} {review.natural.best.from}–{review.natural.best.to}: <span className="font-normal text-text">{review.natural.best.summary}</span></div>
                    {review.natural.best.exchanges.slice(0, 1).map((e) => <ExchangeCard key={e.beat_id} e={e} compact />)}
                  </div>
                )}
                {review.natural.worst && (
                  <div className="mt-1">
                    <div className="text-warn font-semibold">flattest {review.natural.worst.from}–{review.natural.worst.to}: <span className="font-normal text-text">{review.natural.worst.summary}</span></div>
                  </div>
                )}
                <div className="text-dim mt-1">{review.natural.note}</div>
              </Panel>
              <Panel title="WHO WORKED TOGETHER">
                {review.chemistry.pairs.slice(0, 4).map((p, i) => (
                  <div key={i} className="flex gap-2"><span className="font-semibold">{p.a_handle} + {p.b_handle}</span><span className="text-dim">{p.replies} replies · {p.together} shared{p.topics.length ? ` · argued about ${p.topics.join(', ')}` : ''} · {p.avg_score.toFixed(2)} together</span></div>
                ))}
                {review.chemistry.never_crossed.slice(0, 3).map((n, i) => (
                  <div key={`n${i}`} className="text-dim">{n.a_handle} and {n.b_handle} never crossed paths</div>
                ))}
                <div className="mt-2 flex flex-col gap-1">
                  {review.chemistry.personas.map((p) => (
                    <div key={p.persona_id} className="flex items-center gap-2">
                      <span className="w-28 shrink-0 truncate font-semibold" style={{ color: p.color }}>{p.handle}</span>
                      <div className="w-20 shrink-0 h-1.5 bg-raised rounded"><div className="h-1.5 rounded" style={{ width: `${Math.min(100, p.share * 300)}%`, background: p.color }} /></div>
                      <span className="text-dim shrink-0 whitespace-nowrap">{p.messages} lines</span>
                      <span className="text-muted truncate">{p.note}</span>
                    </div>
                  ))}
                </div>
              </Panel>
            </div>

            <Panel title="NEXT STREAM">
              {review.tips.length === 0 && <div className="text-dim">nothing to change; do that again</div>}
              <ol className="flex flex-col gap-2 list-decimal pl-5">
                {review.tips.map((t) => (
                  <li key={t.kind + t.title}>
                    <span className="font-semibold">{t.title}.</span> <span className="text-muted">{t.detail}</span>
                    {t.evidence.length > 0 && (
                      <ul className="text-dim mt-0.5">
                        {t.evidence.map((e, i) => (
                          <li key={i}><span className="tabular-nums text-accent">{e.at}</span> {e.text}</li>
                        ))}
                      </ul>
                    )}
                  </li>
                ))}
              </ol>
            </Panel>

            <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
              <Panel title="WHAT THEY WILL REMEMBER">
                {review.remembers.length === 0 && <div className="text-dim">{live ? 'memory is written when the session ends' : 'nothing was kept from this night'}</div>}
                {review.remembers.map((m) => (
                  <div key={m.id} className="flex gap-2"><span className="text-dim w-20">{m.kind.replace('_', ' ')}</span><span>{m.text}</span>{m.kept === false && <span className="text-warn">not kept</span>}{m.kept === true && <span className="text-ok">kept</span>}{m.owner && <span className="text-dim">· {m.owner}</span>}</div>
                ))}
              </Panel>
              <Panel title="COMPARED WITH YOUR LAST STREAMS">
                {review.trend.previous.length === 0 ? (
                  <div className="text-dim">first reviewed night; the next one will be compared with this</div>
                ) : (
                  <table className="text-xs w-full">
                    <thead><tr className="text-dim text-left"><th className="font-normal">night</th><th className="font-normal">entertaining</th><th className="font-normal">natural</th><th className="font-normal">you</th><th className="font-normal">missed</th><th className="font-normal">talked over</th><th className="font-normal">dead air</th></tr></thead>
                    <tbody>
                      <tr className="font-semibold"><td>{review.night} (this)</td><td>{c.entertaining}</td><td>{c.natural}%</td><td>{Math.round(c.you_share * 100)}%</td><td>{c.bids_missed}</td><td>{c.questions_talked_over}</td><td>{c.dead_air_s}s</td></tr>
                      {review.trend.previous.map((p) => (
                        <tr key={p.session_id} className="text-muted"><td>{p.night}</td><td>{p.entertaining}</td><td>{p.natural}%</td><td>{p.you_share}%</td><td>{p.bids_missed}</td><td>{p.questions_talked_over}</td><td>{p.dead_air_s}s</td></tr>
                      ))}
                    </tbody>
                  </table>
                )}
                {Object.keys(review.trend.delta).length > 0 && (
                  <div className="text-dim mt-1">vs the average of the last {review.trend.previous.length}: {Object.entries(review.trend.delta).map(([k, v]) => `${k} ${v > 0 ? '+' : ''}${v}`).join(' · ')}</div>
                )}
              </Panel>
            </div>
          </>
        )}
      </section>
    </div>
  )
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-xl bg-surface border border-line p-3">
      <div className="text-[10px] text-dim tracking-widest uppercase">{label}</div>
      <div className="text-2xl font-semibold tabular-nums">{value} <span className="text-xs text-dim font-normal">{sub}</span></div>
    </div>
  )
}

function Panel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="rounded-xl bg-surface border border-line p-3 text-xs flex flex-col gap-1.5 min-w-0">
      <div className="text-dim tracking-widest font-semibold">{title}</div>
      {children}
    </div>
  )
}

function Flat({ at, head, why, dim }: { at: string; head: string; why: string; dim?: boolean }) {
  return (
    <div className={`flex gap-2 ${dim ? 'text-dim' : ''}`}>
      <span className="tabular-nums text-warn w-20 shrink-0">{at}</span>
      <div><div>{head}</div><div className="text-dim">{why}</div></div>
    </div>
  )
}

function ExchangeCard({ e, compact }: { e: Exchange; compact?: boolean }) {
  return (
    <div className="rounded-lg border border-line bg-raised/40 p-2 flex flex-col gap-1">
      <div className="flex gap-2 items-baseline">
        <span className="tabular-nums text-accent">{e.at}</span>
        <span className="text-muted truncate">{e.cause_text}</span>
        <span className="ml-auto text-dim">score {e.score.toFixed(2)}</span>
      </div>
      {!compact && e.why && <div className="text-dim">{e.why}</div>}
      {e.lines.map((l, i) => (
        <div key={i} className="truncate" style={{ borderLeft: `2px solid ${l.color}`, paddingLeft: 6 }}>
          <span className="font-semibold" style={{ color: l.color }}>{l.handle}</span>{l.to && <span className="text-dim"> ↳ {l.to}</span>}{l.kind && ['memory', 'stance', 'bit', 'callback'].includes(l.kind) && <span className="text-dim"> · {l.kind}</span>} <span>{l.text}</span>
        </div>
      ))}
    </div>
  )
}
