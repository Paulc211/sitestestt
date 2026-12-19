import { useEffect, useState } from 'react'
import { fetchScenarios, scenarioCommand, type ScenarioInfo } from '../app/api'
import { putConfig, useEngine } from '../app/ws'

// Director controls (live, no restart) and the scenario player. Scene events come from the
// scenario file: a scripted stand-in for vision, not a guess from the microphone.
export default function DirectorPanel() {
  const status = useEngine((s) => s.status)
  const authed = useEngine((s) => s.authed)
  const d = status?.director
  const sc = status?.scenario
  const [scenarios, setScenarios] = useState<ScenarioInfo[]>([])
  const [chosen, setChosen] = useState('gta_session')
  const [lang, setLang] = useState<number | null>(null)
  const [roast, setRoast] = useState<number | null>(null)
  const [pos, setPos] = useState(0)

  useEffect(() => {
    void fetchScenarios().then((list) => {
      setScenarios(list)
      if (list[0] && !list.some((s) => s.id === chosen)) setChosen(list[0].id)
    })
  }, [chosen])

  // Smooth progress between status refreshes.
  useEffect(() => {
    if (!sc) return
    setPos(sc.position_s)
    if (sc.state !== 'playing') return
    const t0 = Date.now()
    const id = setInterval(() => setPos(sc.position_s + ((Date.now() - t0) / 1000) * sc.speed), 500)
    return () => clearInterval(id)
  }, [sc])

  if (!d || !sc) return null
  const langV = lang ?? d.language_mix
  const roastV = roast ?? d.roast_level
  const pct = sc.duration_s ? Math.min(100, (pos / sc.duration_s) * 100) : 0
  const mm = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`

  return (
    <>
      <h2 className="text-xs font-semibold tracking-widest text-dim">DIRECTOR · LIVE</h2>
      <div className="rounded-xl bg-surface border border-line p-3 flex flex-col gap-2.5 text-xs">
        <div className="flex items-center justify-between">
          <span className="text-muted">Activity</span>
          <div className="flex gap-1" role="radiogroup" aria-label="activity">
            {(['low', 'medium', 'high'] as const).map((a) => (
              <button
                key={a}
                role="radio"
                aria-checked={d.activity === a}
                disabled={!authed}
                onClick={() => void putConfig({ director: { activity: a } })}
                className={`px-2 py-0.5 rounded-full border ${d.activity === a ? 'border-accent text-accent' : 'border-line text-muted'}`}
              >
                {a}
              </button>
            ))}
          </div>
        </div>
        <Slider label="Spanish" value={langV} hint={langV === 0 ? 'English only' : langV === 100 ? 'as Spanish as each persona goes' : `${langV}`} onChange={setLang} onCommit={(v) => { setLang(null); void putConfig({ director: { language_mix: v } }) }} disabled={!authed} />
        <Slider label="Roast" value={roastV} hint={roastV < 30 ? 'gentle' : roastV < 70 ? 'teasing' : 'no mercy'} onChange={setRoast} onCommit={(v) => { setRoast(null); void putConfig({ director: { roast_level: v } }) }} disabled={!authed} />
        <div className="border-t border-line pt-2 flex flex-col gap-1">
          <Row label="Pace" value={`${d.msgs_per_min} / ${d.pace_cap_per_min} msgs per min`} />
          <Bar label="Room heat" pct={d.heat * 100} tone={d.heat > 0.6 ? 'warn' : 'accent'} />
          <Bar label="Busyness" pct={d.busyness * 100} tone={d.busyness >= 1 ? 'warn' : 'ok'} />
          <Row label="Beats" value={String(d.beats)} />
          <Row label="Last key moment" value={d.last_moment ? d.last_moment.title : '—'} />
        </div>
      </div>

      <h2 className="text-xs font-semibold tracking-widest text-dim mt-2">SCENARIO · MIC + SCENE STAND-IN</h2>
      <div className="rounded-xl bg-surface border border-line p-3 flex flex-col gap-2 text-xs">
        <select value={chosen} onChange={(e) => setChosen(e.target.value)} className="bg-raised border border-line rounded px-2 py-1" aria-label="scenario" disabled={sc.state === 'playing' || sc.state === 'paused'}>
          {scenarios.map((s) => <option key={s.id} value={s.id}>{s.title} · {s.speech} lines, {s.scene} scene events</option>)}
        </select>
        <div className="flex items-center gap-1.5">
          {sc.state === 'playing' ? (
            <button disabled={!authed} onClick={() => void scenarioCommand('pause')} className="px-3 py-1 rounded-lg bg-accent text-[#141413] font-semibold">Pause</button>
          ) : sc.state === 'paused' ? (
            <button disabled={!authed} onClick={() => void scenarioCommand('resume')} className="px-3 py-1 rounded-lg bg-accent text-[#141413] font-semibold">Resume</button>
          ) : (
            <button disabled={!authed || !chosen} onClick={() => void scenarioCommand('play', { id: chosen, speed: sc.speed || 1 })} className="px-3 py-1 rounded-lg bg-accent text-[#141413] font-semibold">▶ Play</button>
          )}
          <button disabled={!authed || sc.state === 'stopped'} onClick={() => void scenarioCommand('stop')} className="px-3 py-1 rounded-lg border border-line text-muted disabled:opacity-40">Stop</button>
          <span className="flex-1" />
          {[1, 2, 5, 20].map((sp) => (
            <button key={sp} disabled={!authed} onClick={() => void scenarioCommand('speed', { speed: sp })} className={`px-1.5 py-0.5 rounded border ${sc.speed === sp ? 'border-accent text-accent' : 'border-line text-dim'}`} aria-label={`speed ${sp}x`}>{sp}×</button>
          ))}
        </div>
        <div>
          <div className="h-1.5 rounded bg-raised overflow-hidden"><div className="h-full bg-accent" style={{ width: `${pct}%` }} /></div>
          <div className="flex justify-between text-dim mt-1">
            <span>{sc.state}{sc.state === 'playing' && sc.speed !== 1 ? ` · ${sc.speed}× stream clock` : ''}</span>
            <span className="tabular-nums">{mm(pos)} / {sc.duration_s ? mm(sc.duration_s) : '–:––'}</span>
          </div>
        </div>
        <div className="text-dim">Scene events (crash, death, wanted level, location) are scripted in the scenario file. Vision is a later milestone.</div>
      </div>
    </>
  )
}

function Row({ label, value }: { label: string; value: string }) {
  return <div className="flex justify-between"><span className="text-muted">{label}</span><span className="tabular-nums text-right">{value}</span></div>
}

function Bar({ label, pct, tone }: { label: string; pct: number; tone: 'ok' | 'warn' | 'accent' }) {
  const color = tone === 'warn' ? 'bg-warn' : tone === 'ok' ? 'bg-ok' : 'bg-accent'
  return (
    <div>
      <div className="flex justify-between"><span className="text-muted">{label}</span><span className="tabular-nums">{Math.round(pct)}%</span></div>
      <div className="h-1.5 rounded bg-raised overflow-hidden mt-0.5"><div className={`h-full ${color}`} style={{ width: `${Math.min(100, pct)}%` }} /></div>
    </div>
  )
}

function Slider({ label, value, hint, onChange, onCommit, disabled }: { label: string; value: number; hint: string; onChange: (v: number) => void; onCommit: (v: number) => void; disabled: boolean }) {
  return (
    <label className="flex items-center gap-2">
      <span className="text-muted w-14">{label}</span>
      <input
        type="range" min={0} max={100} step={5} value={value} disabled={disabled} aria-label={label}
        onChange={(e) => onChange(Number(e.target.value))}
        onPointerUp={(e) => onCommit(Number((e.target as HTMLInputElement).value))}
        onKeyUp={(e) => onCommit(Number((e.target as HTMLInputElement).value))}
        className="flex-1 accent-[var(--color-accent)]"
      />
      <span className="tabular-nums w-8 text-right">{value}</span>
      <span className="text-dim w-24 truncate">{hint}</span>
    </label>
  )
}
