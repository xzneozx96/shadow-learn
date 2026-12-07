import type { ReactNode } from 'react'
import type { ServerConfig } from '@/features/settings/api/config'
import type { ProviderKeyState } from '@/features/settings/api/keys'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { Settings } from '@/features/settings/ui/Settings'
import { apiFetch } from '@/shared/lib/api'

vi.mock('@/app/Layout', () => ({ Layout: ({ children }: { children: ReactNode }) => children }))
vi.mock('@/app/providers/AuthContext', () => ({ useAuth: () => ({ db: null }) }))
vi.mock('@/app/providers/I18nContext', async () => {
  const { getTranslation } = await import('@/shared/lib/i18n')
  return { useI18n: () => ({ locale: 'en', setLocale: vi.fn(), t: getTranslation('en') }) }
})
vi.mock('@/shared/lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/shared/lib/api')>()
  return { ...actual, apiFetch: vi.fn() }
})

let server: Record<string, ProviderKeyState>
let config: ServerConfig | null

function state(provider: ProviderKeyState['provider']): ProviderKeyState {
  return server[provider]
}

function fakeApiFetch(path: string, init?: RequestInit): Promise<Response> {
  const method = init?.method ?? 'GET'
  if (path === '/api/keys' && method === 'GET')
    return Promise.resolve(Response.json(Object.values(server)))
  if (path === '/api/config' && method === 'GET')
    return config ? Promise.resolve(Response.json(config)) : Promise.resolve(new Response(null, { status: 500 }))
  const provider = path.split('/').pop() as ProviderKeyState['provider']
  if (method === 'PUT') {
    const { value, region } = JSON.parse(init!.body as string)
    server[provider] = { provider, source: 'user', last4: value.slice(-4), region }
    return Promise.resolve(Response.json(server[provider]))
  }
  if (method === 'DELETE') {
    server[provider] = { provider, source: provider === 'openrouter' ? 'env' : 'none', last4: null, region: null }
    return Promise.resolve(new Response(null, { status: 204 }))
  }
  return Promise.reject(new Error(`unexpected ${method} ${path}`))
}

function row(provider: string) {
  return within(screen.getByTestId(`provider-key-${provider}`))
}

async function renderSettings() {
  render(<Settings />)
  await screen.findByTestId('provider-key-azure_speech')
}

beforeEach(() => {
  server = {
    openrouter: { provider: 'openrouter', source: 'env', last4: null, region: null },
    azure_speech: { provider: 'azure_speech', source: 'none', last4: null, region: null },
    google: { provider: 'google', source: 'none', last4: null, region: null },
  }
  config = null
  vi.mocked(apiFetch).mockReset().mockImplementation(fakeApiFetch)
})

describe('settings with server-only providers', () => {
  it('hides the OpenRouter key and shows Alibaba and Minimax as server keys when the server uses them', async () => {
    config = {
      llm_provider: 'alibaba',
      speak_provider: 'alibaba',
      stt_provider: 'alibaba',
      tts_provider: 'minimax',
      server_keys: { alibaba: true, deepgram: false, minimax: false },
    }
    await renderSettings()

    await screen.findByTestId('server-key-alibaba')
    expect(screen.queryByTestId('provider-key-openrouter')).not.toBeInTheDocument()
    expect(screen.queryByTestId('provider-key-google')).not.toBeInTheDocument()
    expect(screen.getByTestId('provider-key-azure_speech')).toBeInTheDocument()
    expect(within(screen.getByTestId('server-key-alibaba')).getByText('Using shared key')).toBeInTheDocument()
    expect(within(screen.getByTestId('server-key-minimax')).getByText('Not configured')).toBeInTheDocument()
    expect(screen.queryByTestId('server-key-deepgram')).not.toBeInTheDocument()
    expect(within(screen.getByTestId('server-key-alibaba')).queryByRole('textbox')).not.toBeInTheDocument()
  })

  it('keeps the OpenRouter key when the server uses OpenRouter', async () => {
    config = {
      llm_provider: 'openrouter',
      speak_provider: 'google',
      stt_provider: 'deepgram',
      tts_provider: 'azure',
      server_keys: { alibaba: false, deepgram: true, minimax: false },
    }
    await renderSettings()

    await screen.findByTestId('server-key-deepgram')
    expect(screen.getByTestId('provider-key-openrouter')).toBeInTheDocument()
    expect(screen.getByTestId('provider-key-google')).toBeInTheDocument()
    expect(screen.queryByTestId('server-key-alibaba')).not.toBeInTheDocument()
  })
})

describe('settings provider keys card', () => {
  it('shows each provider state from the server', async () => {
    await renderSettings()

    expect(row('openrouter').getByText('Using shared key')).toBeInTheDocument()
    expect(row('azure_speech').getByText('Not configured')).toBeInTheDocument()
    expect(row('google').getByText('Not configured')).toBeInTheDocument()
  })

  it('offers to save again when the server can no longer read a saved key', async () => {
    server.openrouter = { provider: 'openrouter', source: 'user', last4: null, region: null }
    await renderSettings()

    expect(row('openrouter').getByText('Saved key can no longer be read. Save it again.')).toBeInTheDocument()
    expect(row('openrouter').getByRole('button', { name: 'Save' })).toBeInTheDocument()
  })

  it('saves a key and shows only its last four characters', async () => {
    await renderSettings()

    await userEvent.type(row('openrouter').getByPlaceholderText('Paste a new key'), 'sk-or-secret-ab12')
    await userEvent.click(row('openrouter').getByRole('button', { name: 'Save' }))

    expect(await row('openrouter').findByText('Using your key ...ab12')).toBeInTheDocument()
    expect(screen.queryByText(/sk-or-secret/)).not.toBeInTheDocument()
    expect(apiFetch).toHaveBeenCalledWith('/api/keys/openrouter', expect.objectContaining({
      method: 'PUT',
      body: JSON.stringify({ value: 'sk-or-secret-ab12', region: null }),
    }))
    expect(row('openrouter').getByPlaceholderText('Paste a new key')).toHaveValue('')
  })

  it('sends the region with an Azure Speech key', async () => {
    await renderSettings()

    await userEvent.type(row('azure_speech').getByPlaceholderText('Paste a new key'), 'azure-key-cd34')
    await userEvent.type(row('azure_speech').getByLabelText('Azure Speech Region'), 'eastus')
    await userEvent.click(row('azure_speech').getByRole('button', { name: 'Save' }))

    expect(await row('azure_speech').findByText('Using your key ...cd34')).toBeInTheDocument()
    expect(state('azure_speech').region).toBe('eastus')
  })

  it('removes a saved key and falls back to the shared key', async () => {
    server.openrouter = { provider: 'openrouter', source: 'user', last4: 'ab12', region: null }
    await renderSettings()

    await userEvent.click(row('openrouter').getByRole('button', { name: 'Remove' }))

    await waitFor(() => expect(row('openrouter').getByText('Using shared key')).toBeInTheDocument())
    expect(apiFetch).toHaveBeenCalledWith('/api/keys/openrouter', { method: 'DELETE' })
    expect(row('openrouter').queryByRole('button', { name: 'Remove' })).not.toBeInTheDocument()
  })

  it('offers Remove only for a key the user saved', async () => {
    await renderSettings()

    expect(screen.queryByRole('button', { name: 'Remove' })).not.toBeInTheDocument()
  })
})
