import { useEffect, useState } from 'react'
import { postAction, useEngine } from '../app/ws'

// Session controls in the header: Start / Pause / Resume / End, elapsed live time, Mark clip.
export default function SessionBar() {
  const status = useEngine((s) => s.status)
  const authed = useEngine((s) => s.authed)
  const s = status?.session
  const [now, setNow] = useState(Date.now())
  const [since, setSince] = useState(Date.now())
  const [clipNote, setClipNote] = useState<string | null>(null)
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])
  useEffect(() => setSince(Date.now()), [status]) // a fresh status carries a fresh elapsed_s
  if (!s) return null
  // Tick the live timer locally between status refreshes.
  const elapsed = s.state === 'live' ? s.elapsed_s + Math.max(0, (now - since) / 1000) : s.elapsed_s
  const mmss = (v: number) => `${Math.floor(v / 60)}:${String(Math.floor(v % 60)).padStart(2, '0')}`
  const chip = s.state === 'live' ? 'text-ok border-ok/40' : s.state === 'paused' ? 'text-warn border-warn/40' : 'text-dim border-line'
  const clip = async () => {
    const r = (await postAction('/api/clip')) as { obs: { mock: boolean; saved: boolean } }
    setClipNote(r.obs.mock ? 'clip marked · replay save requested from mock OBS (logged only, nothing saved)' : r.obs.saved ? 'clip marked · replay saved' : 'clip marked · OBS did not save')
    setTimeout(() => setClipNote(null), 6000)
  }
  return (
    <div className="flex items-center gap-2 text-xs">
      <span className={`px-2.5 py-1 rounded-full border ${chip}`} title={s.title ?? ''}>
        {s.state === 'none' ? 'no session' : `${s.state}${s.recovered ? ' · recovered' : ''} · ${mmss(elapsed)}`}
      </span>
      {s.state === 'none' && <button disabled={!authed} onClick={() => void postAction('/api/session/start')} className="px-3 py-1 rounded-full bg-accent text-[#141413] font-semibold disabled:opacity-50">Start session</button>}
      {s.state === 'live' && <button disabled={!authed} onClick={() => void postAction('/api/session/pause')} className="px-3 py-1 rounded-full border border-line text-muted">Pause</button>}
      {s.state === 'paused' && <button disabled={!authed} onClick={() => void postAction('/api/session/resume')} className="px-3 py-1 rounded-full bg-accent text-[#141413] font-semibold">Resume</button>}
      {(s.state === 'live' || s.state === 'paused') && (
        <>
          <button disabled={!authed} onClick={() => { if (confirm('End this session? The log and moments are kept; the per-session budget resets.')) void postAction('/api/session/end') }} className="px-3 py-1 rounded-full border border-line text-muted">End</button>
          <button disabled={!authed || s.state !== 'live'} onClick={() => void clip()} className="px-3 py-1 rounded-full border border-accent text-accent disabled:opacity-40" title="Mark a clip-worthy moment. Phase 1: the OBS replay save is mocked (logged only).">✂ Mark clip</button>
        </>
      )}
      {clipNote && <span className="text-warn">{clipNote}</span>}
    </div>
  )
}
