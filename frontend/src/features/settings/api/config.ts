import { apiFetch, responseError } from '@/shared/lib/api'

export type ServerKeyProvider = 'alibaba' | 'deepgram' | 'minimax'

export interface ServerConfig {
  llm_provider: 'openrouter' | 'alibaba'
  speak_provider: 'google' | 'alibaba'
  stt_provider: string
  tts_provider: string
  server_keys: Record<ServerKeyProvider, boolean>
}

export async function getServerConfig(): Promise<ServerConfig> {
  const res = await apiFetch('/api/config')
  if (!res.ok)
    throw await responseError(res, `Server error: ${res.status}`)
  return res.json()
}

/** Whether an account's own key for this provider would be used by the server's current setup. */
export function usesAccountKey(config: ServerConfig | null, provider: 'openrouter' | 'azure_speech' | 'google'): boolean {
  if (provider === 'openrouter')
    return config?.llm_provider !== 'alibaba'
  if (provider === 'google')
    return config?.speak_provider !== 'alibaba'
  return true
}

/** The server-only keys the active providers need, in display order. */
export function activeServerKeys(config: ServerConfig): ServerKeyProvider[] {
  const active: ServerKeyProvider[] = []
  if (config.llm_provider === 'alibaba' || config.stt_provider === 'alibaba' || config.speak_provider === 'alibaba')
    active.push('alibaba')
  if (config.stt_provider === 'deepgram')
    active.push('deepgram')
  if (config.tts_provider === 'minimax')
    active.push('minimax')
  return active
}
