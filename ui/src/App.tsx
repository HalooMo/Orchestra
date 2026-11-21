import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type DragEvent,
  type KeyboardEvent,
} from 'react'
import {
  fetchOrchestratorStatus,
  fetchSession,
  loadSettings,
  pollSession,
  saveSettings,
  sendMessage,
  startCaptureSession,
  stopCaptureSession,
  uploadCaptureAudio,
  uploadCaptureFrame,
  uploadMedia,
  type ChatSession,
} from './api'
import {
  MAX_DROP_FILES,
  collectFilesFromDataTransfer,
  collectFilesFromOsPaths,
  extractOsPathsFromDataTransfer,
} from './dropFiles'
import type { OrchestraSettings } from './orchestra'
import { SettingsDialog } from './SettingsDialog'
import { startScreenRecord, type ScreenRecorder } from './screenRecord'
import './App.css'

const EMPTY_SETTINGS: OrchestraSettings = {
  mainUrl: 'http://127.0.0.1:8000',
  mainToken: '',
}

/** Warn if still thinking after this many ms (agent may be stuck / orch down). */
const THINKING_WARN_MS = 90_000
const POLL_THINKING_MS = 800
const POLL_IDLE_MS = 2000
/** Show banner only after this many consecutive poll failures. */
const POLL_FAIL_BANNER = 3

export default function App() {
  const [session, setSession] = useState<ChatSession | null>(null)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const [orchStatus, setOrchStatus] = useState<string>('…')
  const [settings, setSettings] = useState<OrchestraSettings>(EMPTY_SETTINGS)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [ready, setReady] = useState(false)
  const [thinkingSince, setThinkingSince] = useState<number | null>(null)
  const [pendingUrls, setPendingUrls] = useState<string[]>([])
  const [uploading, setUploading] = useState(false)
  const [dragOver, setDragOver] = useState(false)
  const bottomRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const pollFailRef = useRef(0)
  const dragDepthRef = useRef(0)
  const recorderRef = useRef<ScreenRecorder | null>(null)
  const captureIdRef = useRef<string | null>(null)
  const [recording, setRecording] = useState(false)
  const [recordBusy, setRecordBusy] = useState(false)
  const [captureReport, setCaptureReport] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const s = await fetchSession()
      setSession(s)
      setError(null)
      if (s.status === 'thinking') {
        setThinkingSince((prev) => prev ?? Date.now())
      } else {
        setThinkingSince(null)
      }
    } catch (err) {
      setSession(null)
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      const s = await loadSettings()
      if (cancelled) return
      setSettings(s)
      setReady(true)
      if (!window.orchestra) {
        setSettingsOpen(true)
        setError(
          'Open this app via Electron (npm run electron:dev), not the browser.',
        )
        return
      }
      await load()
    })()
    return () => {
      cancelled = true
    }
  }, [load])

  useEffect(() => {
    if (!ready || !window.orchestra) return
    let cancelled = false
    const tick = async () => {
      try {
        const st = await fetchOrchestratorStatus()
        if (!cancelled) setOrchStatus(st.status)
      } catch {
        if (!cancelled) setOrchStatus('unreachable')
      }
    }
    void tick()
    const id = window.setInterval(tick, 5000)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [ready, settings.mainUrl, settings.mainToken])

  // Always poll: thinking (fast) + idle (slower) so ui_desktop pushes appear
  // while the user is waiting (Telegram / timers / other connectors).
  const sessionId = session?.session_id
  const sessionStatus = session?.status
  useEffect(() => {
    if (!ready || !window.orchestra || !sessionId) return
    let cancelled = false
    const intervalMs =
      sessionStatus === 'thinking' ? POLL_THINKING_MS : POLL_IDLE_MS

    const tick = async () => {
      try {
        const next = await pollSession(sessionId)
        if (cancelled) return
        const hadFails = pollFailRef.current > 0
        pollFailRef.current = 0
        setSession(next)
        if (next.status === 'thinking') {
          setThinkingSince((prev) => prev ?? Date.now())
        } else {
          setThinkingSince(null)
        }
        if (hadFails) setError(null)
      } catch (err) {
        if (cancelled) return
        pollFailRef.current += 1
        if (pollFailRef.current >= POLL_FAIL_BANNER) {
          setError(err instanceof Error ? err.message : String(err))
        }
      }
    }

    void tick()
    const id = window.setInterval(tick, intervalMs)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [
    ready,
    sessionId,
    sessionStatus,
    settings.mainUrl,
    settings.mainToken,
  ])

  // Orchestrator down / long wait while thinking.
  useEffect(() => {
    if (session?.status !== 'thinking') return
    if (orchStatus === 'stopped' || orchStatus === 'disabled') {
      setError(
        `Orchestrator is ${orchStatus}. Start Main with the daemon (uvicorn admin.api:app) so tasks can complete.`,
      )
      return
    }
    if (orchStatus === 'unreachable') {
      setError('Main unreachable — check Main URL / token in Settings.')
      return
    }
    if (thinkingSince && Date.now() - thinkingSince > THINKING_WARN_MS) {
      setError(
        'Still waiting for a reply (90s+). The agent may be stuck on tools/LLM, or the orchestrator is not claiming tasks. Check Main logs.',
      )
    }
  }, [session?.status, orchStatus, thinkingSince])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [session?.messages.length, session?.status])

  const attachFiles = useCallback(async (files: File[]) => {
    if (!files.length) return
    const batch = files.slice(0, MAX_DROP_FILES)
    setUploading(true)
    setError(null)
    const urls: string[] = []
    const failures: string[] = []
    try {
      for (const file of batch) {
        try {
          const uploaded = await uploadMedia(file)
          urls.push(uploaded.url)
        } catch (err) {
          failures.push(
            `${file.name}: ${err instanceof Error ? err.message : String(err)}`,
          )
        }
      }
      if (urls.length) {
        setPendingUrls((prev) => [...prev, ...urls])
      }
      const notes: string[] = []
      if (failures.length) {
        notes.push(
          failures.length === 1
            ? failures[0]
            : `Some files failed (${failures.length}): ${failures[0]}`,
        )
      }
      if (files.length > MAX_DROP_FILES) {
        notes.push(
          `Max ${MAX_DROP_FILES} files per drop; extras skipped.`,
        )
      }
      if (notes.length) setError(notes.join(' · '))
    } finally {
      setUploading(false)
      if (fileRef.current) fileRef.current.value = ''
    }
  }, [])

  const onPickFile = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return
    await attachFiles(Array.from(fileList))
  }

  const onDragEnter = (e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    dragDepthRef.current += 1
    if (e.dataTransfer?.types?.includes('Files')) setDragOver(true)
  }

  const onDragLeave = (e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1)
    if (dragDepthRef.current === 0) setDragOver(false)
  }

  const onDragOver = (e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy'
  }

  const onDrop = async (e: DragEvent) => {
    e.preventDefault()
    e.stopPropagation()
    dragDepthRef.current = 0
    setDragOver(false)
    // Allowed while thinking (user asked not to block).
    if (!session || !window.orchestra) return

    const dt = e.dataTransfer
    const osPaths = extractOsPathsFromDataTransfer(dt)
    let files: File[] = []
    const notes: string[] = []

    if (osPaths.length && window.orchestra.collectDropPaths) {
      const collected = await collectFilesFromOsPaths(osPaths)
      files = collected.files
      if (collected.truncated) {
        notes.push(`Max ${MAX_DROP_FILES} files; extras skipped.`)
      }
      if (collected.errors.length) {
        notes.push(collected.errors[0])
      }
    } else {
      files = await collectFilesFromDataTransfer(dt)
    }

    if (!files.length) {
      setError(notes[0] || 'No files found in drop (empty folder?).')
      return
    }
    if (notes.length) setError(notes.join(' · '))
    await attachFiles(files)
  }

  const onSubmit = async () => {
    if (!session || sending || uploading) return
    const text = draft.trim()
    if (!text && pendingUrls.length === 0) return
    setSending(true)
    setError(null)
    try {
      const res = await sendMessage(
        session.session_id,
        text,
        pendingUrls.length ? pendingUrls : undefined,
      )
      setSession(res.session)
      setThinkingSince(Date.now())
      setDraft('')
      setPendingUrls([])
      textareaRef.current?.focus()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSending(false)
    }
  }

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void onSubmit()
    }
  }

  useEffect(() => {
    return () => {
      void recorderRef.current?.stop()
      recorderRef.current = null
    }
  }, [])

  const onToggleRecord = async () => {
    if (!window.orchestra || recordBusy) return
    setError(null)
    if (!recording) {
      setRecordBusy(true)
      try {
        const sid = await startCaptureSession()
        captureIdRef.current = sid
        recorderRef.current = await startScreenRecord({
          onFrame: (file) => uploadCaptureFrame(sid, file),
          onAudio: (file) => uploadCaptureAudio(sid, file),
        })
        setRecording(true)
        setCaptureReport(null)
      } catch (err) {
        captureIdRef.current = null
        setError(err instanceof Error ? err.message : String(err))
      } finally {
        setRecordBusy(false)
      }
      return
    }
    setRecordBusy(true)
    try {
      const rec = recorderRef.current
      const sid = captureIdRef.current
      recorderRef.current = null
      captureIdRef.current = null
      setRecording(false)
      if (rec) await rec.stop()
      if (!sid) {
        setError('Нет сессии записи.')
        return
      }
      const out = await stopCaptureSession(sid)
      setCaptureReport(out.summary)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setRecordBusy(false)
    }
  }

  const onSaveSettings = async (next: OrchestraSettings) => {
    const saved = await saveSettings(next)
    setSettings(saved)
    await load()
  }

  const busy = sending || uploading

  return (
    <div
      className={`shell${dragOver ? ' shell-dragover' : ''}`}
      onDragEnter={onDragEnter}
      onDragLeave={onDragLeave}
      onDragOver={onDragOver}
      onDrop={(e) => void onDrop(e)}
    >
      {dragOver && (
        <div className="drop-overlay" aria-hidden>
          <div className="drop-overlay-card">
            Drop files or a folder to attach
          </div>
        </div>
      )}
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">Orchestra</span>
          <span className="brand-sub">Agent</span>
        </div>
        <div className="meta">
          <span className={`pill status-${session?.status ?? 'idle'}`}>
            {session?.status ?? 'loading'}
          </span>
          <span className="pill muted">orch: {orchStatus}</span>
          <button
            type="button"
            className={`pill btn-record${recording ? ' btn-record-on' : ''}`}
            disabled={!window.orchestra || recordBusy}
            onClick={() => void onToggleRecord()}
          >
            {recordBusy
              ? '…'
              : recording
                ? 'Стоп и отчёт'
                : 'Запись экрана'}
          </button>
          <button
            type="button"
            className="pill btn-settings"
            onClick={() => setSettingsOpen(true)}
          >
            Settings
          </button>
        </div>
      </header>

      <main className="thread">
        {!ready && <p className="empty">Starting…</p>}
        {ready && !session && !error && <p className="empty">Connecting…</p>}
        {session && session.messages.length === 0 && (
          <p className="empty">
            <span className="empty-title">Hi — how can I help?</span>
            Write a message below to start chatting with the agent.
          </p>
        )}
        {session?.messages.map((m) => (
          <article key={m.message_id} className={`msg msg-${m.role}`}>
            <div className="msg-role">
              {m.role === 'user'
                ? 'You'
                : m.role === 'assistant'
                  ? 'Agent'
                  : m.role === 'error'
                    ? 'Error'
                    : m.role}
            </div>
            <div className="msg-body">{m.content}</div>
            {m.media_urls && m.media_urls.length > 0 && (
              <ul className="msg-media">
                {m.media_urls.map((u) => {
                  const name = u.split('/').pop() || u
                  const isImg = /\.(png|jpe?g|gif|webp|bmp)(\?|$)/i.test(u)
                  return (
                    <li key={u} className="msg-media-item">
                      {isImg ? (
                        <a href={u} target="_blank" rel="noreferrer">
                          <img src={u} alt={name} className="msg-media-thumb" />
                        </a>
                      ) : null}
                      <a
                        className="msg-media-link"
                        href={u}
                        target="_blank"
                        rel="noreferrer"
                        download={name}
                      >
                        {name}
                      </a>
                    </li>
                  )
                })}
              </ul>
            )}
          </article>
        ))}
        {session?.status === 'thinking' && (
          <div className="thinking">
            <span className="thinking-dots" aria-hidden>
              <span />
              <span />
              <span />
            </span>
            Agent is thinking…
          </div>
        )}
        <div ref={bottomRef} />
      </main>

      {error && <div className="banner-error">{error}</div>}
      {captureReport && (
        <pre className="capture-report">{captureReport}</pre>
      )}

      <footer className="composer">
        <div className="attach-list">
          {pendingUrls.map((u) => (
            <span key={u} className="attach-chip" title={u}>
              {u.split('/').pop()}
              <button
                type="button"
                className="attach-remove"
                disabled={busy}
                onClick={() =>
                  setPendingUrls((prev) => prev.filter((x) => x !== u))
                }
              >
                ×
              </button>
            </span>
          ))}
        </div>
        <div className="composer-box">
          <textarea
            ref={textareaRef}
            className="input"
            placeholder="Message the agent…"
            value={draft}
            disabled={!session || busy}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
            rows={2}
          />
        </div>
        <input
          ref={fileRef}
          type="file"
          className="file-input"
          accept="image/*,audio/*,video/*,.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.zip"
          multiple
          disabled={!session || busy}
          onChange={(e) => void onPickFile(e.target.files)}
        />
        <button
          type="button"
          className="attach"
          disabled={!session || busy}
          onClick={() => fileRef.current?.click()}
        >
          {uploading ? '…' : 'Attach'}
        </button>
        <button
          type="button"
          className="send"
          disabled={
            !session || busy || (!draft.trim() && pendingUrls.length === 0)
          }
          onClick={() => void onSubmit()}
        >
          Send
        </button>
        <p className="hint">
          Enter to send · Запись экрана, повторно Стоп и отчёт · Attach or drop
          files
        </p>
      </footer>

      <SettingsDialog
        open={settingsOpen}
        initial={settings}
        onClose={() => setSettingsOpen(false)}
        onSave={onSaveSettings}
      />
    </div>
  )
}
