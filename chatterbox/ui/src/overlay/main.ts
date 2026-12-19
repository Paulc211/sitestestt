// CHATTERBOX overlay: a transparent page for an OBS Browser Source.
// Read-only: it opens the engine WebSocket, never authenticates, never writes. Options come from
// the engine config (overlay section) and can be overridden per source with query parameters:
//   /overlay?max=6&ttl=20&scale=1.3&position=bottom-right&style=compact&label=0
import './overlay.css'

type Msg = {
  id: number | null
  handle: string
  color: string
  text: string
  addressed_handle: string | null
  key_moment: string | null
  kind: string
  ts: number
}
type Opts = { max: number; ttl: number; scale: number; position: string; style: string; label: boolean }

const root = document.getElementById('overlay')!
const q = new URLSearchParams(location.search)
let opts: Opts = { max: 8, ttl: 30, scale: 1, position: 'bottom-left', style: 'cards', label: true }
const shown: { el: HTMLElement; at: number; timer: number }[] = []

function applyOpts(o: Partial<Opts>) {
  opts = { ...opts, ...o }
  if (q.has('max')) opts.max = Math.max(1, Math.min(30, Number(q.get('max'))))
  if (q.has('ttl')) opts.ttl = Math.max(3, Number(q.get('ttl')))
  if (q.has('scale')) opts.scale = Math.max(0.5, Math.min(3, Number(q.get('scale'))))
  if (q.has('position')) opts.position = q.get('position')!
  if (q.has('style')) opts.style = q.get('style')!
  if (q.has('label')) opts.label = q.get('label') !== '0'
  root.className = opts.position
  document.documentElement.style.setProperty('--scale', String(opts.scale))
  renderLabel()
}

function renderLabel() {
  root.querySelector('.label')?.remove()
  if (!opts.label) return
  const el = document.createElement('div')
  el.className = 'label'
  el.textContent = 'simulated audience'
  root.prepend(el)
}

function add(m: Msg) {
  const el = document.createElement('div')
  el.className = `msg${opts.style === 'compact' ? ' compact' : ''}${m.key_moment ? ' key' : ''}`
  el.style.setProperty('--c', m.color)
  const who = document.createElement('div')
  who.className = 'who'
  const h = document.createElement('span')
  h.className = 'handle'
  h.textContent = m.handle
  who.appendChild(h)
  if (m.addressed_handle) {
    const to = document.createElement('span')
    to.className = 'to'
    to.textContent = `↳ @${m.addressed_handle}`
    who.appendChild(to)
  }
  if (m.key_moment) {
    const tag = document.createElement('span')
    tag.className = 'tag'
    tag.textContent = `★ ${m.key_moment.replace('_', ' ')}`
    who.appendChild(tag)
  }
  const body = document.createElement('div')
  body.className = 'text'
  body.textContent = m.text // textContent, never innerHTML: chat text is data
  el.append(who, body)
  root.appendChild(el)
  const timer = window.setTimeout(() => fade(el), opts.ttl * 1000)
  shown.push({ el, at: Date.now(), timer })
  while (shown.length > opts.max) {
    const old = shown.shift()!
    clearTimeout(old.timer)
    old.el.remove()
  }
}

function fade(el: HTMLElement) {
  el.classList.add('fading')
  window.setTimeout(() => {
    el.remove()
    const i = shown.findIndex((s) => s.el === el)
    if (i >= 0) shown.splice(i, 1)
  }, 650)
}

function clearAll() {
  for (const s of shown) {
    clearTimeout(s.timer)
    s.el.remove()
  }
  shown.length = 0
}

let backoff = 500
function connect() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const ws = new WebSocket(`${proto}://${location.host}/ws`)
  ws.onopen = () => {
    backoff = 500
  }
  ws.onmessage = (ev) => {
    const e = JSON.parse(ev.data) as { type: string; data: Record<string, unknown>; ts: number }
    if (e.type === 'hello' || e.type === 'status') {
      const ov = (e.data as { overlay?: Record<string, unknown> }).overlay
      if (ov) applyOpts({ max: ov.max_messages as number, ttl: ov.message_ttl_s as number, scale: ov.font_scale as number, position: ov.position as string, style: ov.style as string, label: ov.show_label as boolean })
      return
    }
    if (e.type === 'chat.message') add({ ...(e.data as unknown as Msg), ts: e.ts })
    if (e.type === 'session.started' || e.type === 'session.ended') clearAll()
    if (e.type === 'config.changed') ws.send(JSON.stringify({ type: 'status' })) // re-read overlay options (a read)
  }
  ws.onclose = () => {
    setTimeout(connect, backoff)
    backoff = Math.min(backoff * 2, 8000)
  }
}

applyOpts({})
connect()
