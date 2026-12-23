import axios, { AxiosError, type AxiosAdapter, type InternalAxiosRequestConfig } from 'axios'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { client, setAccessToken, setSessionExpiredHandler } from '@/api/http'

const ok = (config: InternalAxiosRequestConfig, data: unknown) => ({ data, status: 200, statusText: 'OK', headers: {}, config })
const unauthorized = (config: InternalAxiosRequestConfig) => {
  const res = { data: { status: 401 }, status: 401, statusText: '', headers: {}, config }
  return new AxiosError('401', 'ERR', config, null, res as never)
}
const tick = (ms: number) => new Promise((r) => setTimeout(r, ms))

afterEach(() => vi.restoreAllMocks())

describe('http client token refresh (review findings)', () => {
  it('does not refresh twice when a slow request fails with the old token after a refresh', async () => {
    let refreshCalls = 0
    vi.spyOn(axios, 'post').mockImplementation(async () => {
      refreshCalls++
      await tick(5)
      return { data: { access: `new-${refreshCalls}` } } as never
    })
    setAccessToken('old')
    const adapter: AxiosAdapter = async (config) => {
      const auth = String(config.headers.get('Authorization'))
      if (auth === 'Bearer old') {
        await tick(config.url === '/slow' ? 30 : 1) // slow request was in flight with the old token
        throw unauthorized(config)
      }
      return ok(config, { url: config.url })
    }
    client.defaults.adapter = adapter
    await Promise.all([client.get('/fast'), client.get('/slow')])
    expect(refreshCalls).toBe(1)
  })

  it('calls the session-expired handler once when the refresh fails for several requests', async () => {
    vi.spyOn(axios, 'post').mockImplementation(async () => {
      await tick(5)
      throw new Error('401')
    })
    const expired = vi.fn<() => void>()
    setSessionExpiredHandler(expired)
    setAccessToken('old')
    client.defaults.adapter = async (config) => {
      throw unauthorized(config)
    }
    await Promise.allSettled([client.get('/a'), client.get('/b'), client.get('/c')])
    expect(expired).toHaveBeenCalledTimes(1)
  })

  it('serializes arrays as repeated keys', () => {
    expect(client.getUri({ url: '/api/v1/resources', params: { kind: ['vm', 'server'] } })).toBe(
      '/api/v1/resources?kind=vm&kind=server',
    )
  })
})

describe('token refresh across tabs (phase 6 review)', () => {
  it('takes the cross-tab lock, so a second tab waits and sends the newer cookie', async () => {
    const order: string[] = []
    let held: Promise<unknown> = Promise.resolve()
    const request = vi.fn<(name: string, fn: () => Promise<unknown>) => Promise<unknown>>(async (name, fn) => {
      const run = held.then(async () => {
        order.push(`start ${name}`)
        const out = await fn()
        order.push('end')
        return out
      })
      held = run.catch(() => undefined)
      return run
    })
    vi.stubGlobal('navigator', { ...navigator, locks: { request } })
    vi.spyOn(axios, 'post').mockImplementation(async () => {
      await tick(5)
      return { data: { access: 'fresh' } } as never
    })
    const { refreshAccessToken } = await import('@/api/http')
    expect(await refreshAccessToken()).toBe('fresh')
    expect(request).toHaveBeenCalledWith('xcmdb-auth-refresh', expect.any(Function))
    expect(order).toEqual(['start xcmdb-auth-refresh', 'end'])
    vi.unstubAllGlobals()
  })
})
