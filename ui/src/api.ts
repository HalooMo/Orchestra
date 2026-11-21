import type { OrchestraSettings } from './orchestra'

export type ChatRole = 'user' | 'assistant' | 'system' | 'error'

export type ChatMessage = {
  message_id: string
  role: ChatRole
  content: string
  created_at: string
  task_id?: string | null
  media_urls?: string[]
}

export type ChatSession = {
  session_id: string
  status: 'idle' | 'thinking' | 'error' | string
  active_task_id?: string | null
  messages: ChatMessage[]
  created_at: string
  updated_at: string
}

const DEFAULT_SETTINGS: OrchestraSettings = {
  mainUrl: 'http://127.0.0.1:8000',
  mainToken: '',
}

let cachedSettings: OrchestraSettings = { ...DEFAULT_SETTINGS }

export async function loadSettings(): Promise<OrchestraSettings> {
  if (window.orchestra?.getSettings) {
    cachedSettings = await window.orchestra.getSettings()
  }
  return { ...cachedSettings }
}

export async function saveSettings(
  patch: Partial<OrchestraSettings>,
): Promise<OrchestraSettings> {
  if (window.orchestra?.setSettings) {
    cachedSettings = await window.orchestra.setSettings(patch)
  } else {
    cachedSettings = { ...cachedSettings, ...patch }
  }
  return { ...cachedSettings }
}

export function getCachedSettings(): OrchestraSettings {
  return { ...cachedSettings }
}

function baseUrl(): string {
  return (cachedSettings.mainUrl || DEFAULT_SETTINGS.mainUrl).replace(/\/$/, '')
}

function authHeaders(): HeadersInit {
  const token = (cachedSettings.mainToken || '').trim()
  if (!token) return { 'Content-Type': 'application/json' }
  return {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${token}`,
  }
}

async function parseJson<T>(res: Response): Promise<T> {
  const text = await res.text()
  let data: unknown = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    throw new Error(`Invalid JSON (${res.status}): ${text.slice(0, 200)}`)
  }
  if (!res.ok) {
    const detail =
      data && typeof data === 'object' && 'detail' in data
        ? String((data as { detail: unknown }).detail)
        : text.slice(0, 200)
    throw new Error(detail || `HTTP ${res.status}`)
  }
  return data as T
}

async function apiFetch(path: string, init?: RequestInit): Promise<Response> {
  const url = `${baseUrl()}${path.startsWith('/') ? path : `/${path}`}`
  return fetch(url, init)
}

export async function fetchSession(): Promise<ChatSession> {
  const res = await apiFetch('/v1/chat/session', { headers: authHeaders() })
  const data = await parseJson<{ session: ChatSession }>(res)
  return data.session
}

export async function pollSession(sessionId: string): Promise<ChatSession> {
  const res = await apiFetch(`/v1/chat/sessions/${sessionId}`, {
    headers: authHeaders(),
  })
  const data = await parseJson<{ session: ChatSession }>(res)
  return data.session
}

export async function sendMessage(
  sessionId: string,
  text: string,
  mediaUrls?: string[],
): Promise<{ session: ChatSession }> {
  const res = await apiFetch(`/v1/chat/sessions/${sessionId}/messages`, {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify({
      text,
      media_urls: mediaUrls && mediaUrls.length ? mediaUrls : undefined,
    }),
  })
  return parseJson(res)
}

export type MediaUploadResult = {
  media_id: string
  filename: string
  url: string
  mime: string
  size: number
}

export async function uploadMedia(file: File): Promise<MediaUploadResult> {
  const token = (cachedSettings.mainToken || '').trim()
  const headers: HeadersInit = {}
  if (token) headers.Authorization = `Bearer ${token}`
  const form = new FormData()
  form.append('file', file)
  const res = await apiFetch('/v1/media', {
    method: 'POST',
    headers,
    body: form,
  })
  const data = await parseJson<{ status: string } & MediaUploadResult>(res)
  return {
    media_id: data.media_id,
    filename: data.filename,
    url: data.url,
    mime: data.mime,
    size: data.size,
  }
}

export async function startCaptureSession(): Promise<string> {
  const res = await apiFetch('/v1/capture/sessions', {
    method: 'POST',
    headers: authHeaders(),
  })
  const data = await parseJson<{ session: { id: string } }>(res)
  return data.session.id
}

async function postCaptureFile(path: string, file: File): Promise<void> {
  const token = (cachedSettings.mainToken || '').trim()
  const headers: HeadersInit = {}
  if (token) headers.Authorization = `Bearer ${token}`
  const form = new FormData()
  form.append('file', file)
  const res = await apiFetch(path, { method: 'POST', headers, body: form })
  await parseJson(res)
}

export async function uploadCaptureFrame(
  sessionId: string,
  file: File,
): Promise<void> {
  await postCaptureFile(`/v1/capture/sessions/${sessionId}/frames`, file)
}

export async function uploadCaptureAudio(
  sessionId: string,
  file: File,
): Promise<void> {
  await postCaptureFile(`/v1/capture/sessions/${sessionId}/audio`, file)
}

export async function stopCaptureSession(
  sessionId: string,
): Promise<{ summary: string }> {
  const res = await apiFetch(`/v1/capture/sessions/${sessionId}/stop`, {
    method: 'POST',
    headers: authHeaders(),
  })
  const data = await parseJson<{
    report: { summary: string }
  }>(res)
  return { summary: data.report.summary }
}

export async function fetchOrchestratorStatus(): Promise<{
  status: string
  queued_tasks?: number
}> {
  const res = await apiFetch('/v1/orchestrator/status', {
    headers: authHeaders(),
  })
  return parseJson(res)
}
