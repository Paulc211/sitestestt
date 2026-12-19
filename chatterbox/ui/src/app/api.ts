// Typed helpers for the cast endpoints.
import { getToken } from './ws'

export type PersonaPublic = {
  id: string
  handle: string
  name: string
  color: string
  archetype: string
  identity: string
  voice: { vocabulary: string; sentence_length: string; punctuation: string; emoji_budget: number; language_mix: number; caps: string }
  interests: Record<string, number>
  relationships: { to: string; kind: string; note: string }[]
  activity: number
  threshold: number
  examples: string[]
  catchphrases: string[]
  blacklist: string[]
  enabled: boolean
  bank_size: number
  bank_by_trigger: Record<string, number>
  languages: { en: number; es: number; mix: number }
  session: { last_spoke_at: number | null; messages: number }
}

export async function fetchCast(): Promise<PersonaPublic[]> {
  return (await fetch('/api/cast')).json()
}

export async function fetchSample(id: string, trigger: string, n = 5): Promise<string[]> {
  const r = await fetch(`/api/cast/${id}/sample?trigger=${encodeURIComponent(trigger)}&n=${n}`)
  return ((await r.json()) as { lines: string[] }).lines
}

export async function updatePersona(id: string, patch: { enabled?: boolean; activity?: number }): Promise<PersonaPublic> {
  const r = await fetch(`/api/cast/${id}`, {
    method: 'PUT',
    headers: { 'content-type': 'application/json', 'X-Chatterbox-Token': await getToken() },
    body: JSON.stringify(patch),
  })
  if (!r.ok) throw new Error(`cast update failed: ${r.status}`)
  return r.json()
}
