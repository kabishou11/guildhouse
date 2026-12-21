import type { RunEvent } from './types'

const TOKEN_KEY = 'guildhouse_token'

export class ApiError extends Error {
  status: number
  code?: string
  constructor(status: number, message: string, code?: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) || ''
  } catch {
    return ''
  }
}

export function setToken(token: string): void {
  try {
    localStorage.setItem(TOKEN_KEY, token.trim())
  } catch {
    /* private mode */
  }
}

export function clearToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY)
  } catch {
    /* ignore */
  }
}

function signalUnauthorized(): void {
  clearToken()
  window.dispatchEvent(new Event('gh:unauthorized'))
}

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const token = getToken()
  return { ...(token ? { Authorization: `Bearer ${token}` } : {}), ...extra }
}

interface RequestOpts {
  body?: unknown
  params?: Record<string, string | number | boolean | undefined | null>
  signal?: AbortSignal
}

export async function api<T>(path: string, opts: RequestOpts & { method?: string } = {}): Promise<T> {
  const url = new URL(path, window.location.origin)
  if (opts.params) {
    for (const [k, v] of Object.entries(opts.params)) {
      if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, String(v))
    }
  }
  let res: Response
  try {
    res = await fetch(url.toString(), {
      method: opts.method || 'GET',
      headers: authHeaders(opts.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: opts.signal,
    })
  } catch (err) {
    if ((err as Error).name === 'AbortError') throw err
    throw new ApiError(0, 'Cannot reach the Guildhouse server. Is it still running?')
  }
  if (res.status === 401) {
    signalUnauthorized()
    throw new ApiError(401, 'Your token is missing or no longer valid.', 'unauthorized')
  }
  if (!res.ok) {
    let message = `Request failed (${res.status})`
    let code: string | undefined
    try {
      const data = await res.json()
      message = data?.error?.message || (typeof data?.detail === 'string' ? data.detail : message)
      code = data?.error?.code
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message, code)
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export const get = <T,>(path: string, params?: RequestOpts['params']) => api<T>(path, { params })
export const post = <T,>(path: string, body?: unknown) => api<T>(path, { method: 'POST', body: body ?? {} })
export const patch = <T,>(path: string, body: unknown) => api<T>(path, { method: 'PATCH', body })

export async function verifyToken(token: string): Promise<boolean> {
  const res = await fetch('/api/v1/me', { headers: { Authorization: `Bearer ${token.trim()}` } })
  return res.ok
}

/** Parse an SSE byte stream of `id/event/data` blocks and invoke onEvent for each JSON payload. */
export async function streamSession(
  sessionId: string,
  afterSeq: number,
  onEvent: (event: RunEvent) => void,
  signal: AbortSignal,
  onOpen?: () => void,
): Promise<void> {
  const res = await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}/stream?after_seq=${afterSeq}`, {
    headers: authHeaders({ Accept: 'text/event-stream' }),
    signal,
  })
  if (res.status === 401) {
    signalUnauthorized()
    throw new ApiError(401, 'Unauthorized', 'unauthorized')
  }
  if (!res.ok || !res.body) throw new ApiError(res.status, `Stream failed (${res.status})`)
  onOpen?.()
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let idx: number
    while ((idx = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, idx)
      buffer = buffer.slice(idx + 2)
      const dataLines: string[] = []
      for (const rawLine of block.split('\n')) {
        const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine
        if (line.startsWith('data:')) dataLines.push(line.slice(5).trimStart())
      }
      if (!dataLines.length) continue
      try {
        onEvent(JSON.parse(dataLines.join('\n')) as RunEvent)
      } catch {
        /* ignore malformed frame */
      }
    }
  }
}

export async function downloadWithAuth(path: string, filename: string): Promise<void> {
  const res = await fetch(path, { headers: authHeaders() })
  if (!res.ok) throw new ApiError(res.status, `Download failed (${res.status})`)
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}
