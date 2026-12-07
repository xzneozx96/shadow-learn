import { describe, expect, it } from 'vitest'
import { activeServerKeys, usesAccountKey } from '@/features/settings/api/config'

const base = {
  llm_provider: 'openrouter',
  speak_provider: 'google',
  stt_provider: 'deepgram',
  tts_provider: 'minimax',
  server_keys: { alibaba: true, deepgram: true, minimax: true },
} as const

describe('which keys the server setup uses', () => {
  it('uses every account key with the default providers, or when the config is unknown', () => {
    expect(usesAccountKey(base, 'openrouter')).toBe(true)
    expect(usesAccountKey(base, 'google')).toBe(true)
    expect(usesAccountKey(null, 'google')).toBe(true)
    expect(activeServerKeys(base)).toEqual(['deepgram', 'minimax'])
  })

  it('drops the Google key and lists the Alibaba key when Speak runs on Alibaba', () => {
    const config = { ...base, speak_provider: 'alibaba' } as const
    expect(usesAccountKey(config, 'google')).toBe(false)
    expect(usesAccountKey(config, 'openrouter')).toBe(true)
    expect(usesAccountKey(config, 'azure_speech')).toBe(true)
    expect(activeServerKeys(config)).toEqual(['alibaba', 'deepgram', 'minimax'])
  })
})
