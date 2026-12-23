import axios, { type AxiosError, type AxiosRequestConfig } from 'axios'

/**
 * One axios instance for the whole app.
 * - access token lives in memory only (never localStorage)
 * - refresh token is an httpOnly cookie the browser sends to /api/v1/auth/refresh
 * - a 401 triggers one refresh, then the request is retried; concurrent 401s share it
 */
export const client = axios.create({
  baseURL: '/',
  withCredentials: true,
  // DRF expects repeated keys: ?kind=vm&kind=server (not kind[]=vm)
  paramsSerializer: { indexes: null },
})

let accessToken: string | null = null
let refreshing: Promise<string | null> | null = null
let onSessionExpired: (() => void) | null = null
let expiredNotified = false

export function setAccessToken(token: string | null) {
  accessToken = token
  if (token) expiredNotified = false
}

export function getAccessToken() {
  return accessToken
}

export function setSessionExpiredHandler(fn: () => void) {
  onSessionExpired = fn
}

/**
 * Refresh rotates the cookie and the old one is refused afterwards, so two tabs refreshing at once
 * would log one of them out. The Web Locks API makes the tabs take turns: the second one waits,
 * then sends the cookie the first one just received.
 */
function oneTabAtATime<T>(fn: () => Promise<T>): Promise<T> {
  const locks = typeof navigator !== 'undefined' ? navigator.locks : undefined
  return locks?.request ? locks.request('xcmdb-auth-refresh', fn) : fn()
}

export async function refreshAccessToken(): Promise<string | null> {
  if (!refreshing) {
    refreshing = oneTabAtATime(() => axios.post<{ access: string }>('/api/v1/auth/refresh', null, { withCredentials: true }))
      .then((res) => {
        accessToken = res.data.access
        return accessToken
      })
      .catch(() => {
        accessToken = null
        return null
      })
      .finally(() => {
        refreshing = null
      })
  }
  return refreshing
}

type TrackedConfig = AxiosRequestConfig & { _retried?: boolean; _sentToken?: string | null }

client.interceptors.request.use((config) => {
  ;(config as TrackedConfig)._sentToken = accessToken
  if (accessToken) config.headers.set('Authorization', `Bearer ${accessToken}`)
  return config
})

client.interceptors.response.use(undefined, async (error: AxiosError) => {
  const original = error.config as TrackedConfig | undefined
  const isAuthCall = original?.url?.includes('/api/v1/auth/')
  if (error.response?.status === 401 && original && !original._retried && !isAuthCall) {
    original._retried = true
    // A slow request may fail with the old token after another request already refreshed it:
    // retry with the new token instead of refreshing again.
    const token =
      accessToken && accessToken !== original._sentToken ? accessToken : await refreshAccessToken()
    if (token) return client(original)
    if (!expiredNotified) {
      expiredNotified = true
      onSessionExpired?.()
    }
  }
  return Promise.reject(error)
})

/** RFC 9457 problem details returned by the backend. */
export interface Problem {
  type: string
  title: string
  status: number
  detail: string
  errors?: Record<string, string[]>
}

export function problemOf(error: unknown): Problem | null {
  const data = (error as AxiosError<Problem>)?.response?.data
  return data && typeof data === 'object' && 'status' in data ? data : null
}

export function problemMessage(error: unknown, fallback = '發生錯誤，請稍後再試'): string {
  const p = problemOf(error)
  if (!p) return fallback
  if (p.errors) {
    const first = Object.values(p.errors).flat()[0]
    if (first) return String(first)
  }
  return p.detail || p.title || fallback
}

// Orval mutator
export const http = <T>(config: AxiosRequestConfig, options?: AxiosRequestConfig): Promise<T> =>
  client({ ...config, ...options }).then((res) => res.data as T)

export type ErrorType<E> = AxiosError<E>
export type BodyType<B> = B
