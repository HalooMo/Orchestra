import { useEffect, useState } from 'react'
import type { OrchestraSettings } from './orchestra'

type Props = {
  open: boolean
  initial: OrchestraSettings
  onClose: () => void
  onSave: (next: OrchestraSettings) => Promise<void>
}

export function SettingsDialog({ open, initial, onClose, onSave }: Props) {
  const [mainUrl, setMainUrl] = useState(initial.mainUrl)
  const [mainToken, setMainToken] = useState(initial.mainToken)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    setMainUrl(initial.mainUrl)
    setMainToken(initial.mainToken)
    setError(null)
  }, [open, initial.mainUrl, initial.mainToken])

  if (!open) return null

  const submit = async () => {
    setSaving(true)
    setError(null)
    try {
      const url = mainUrl.trim().replace(/\/$/, '') || 'http://127.0.0.1:8000'
      await onSave({ mainUrl: url, mainToken: mainToken.trim() })
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="modal-backdrop" role="presentation" onClick={onClose}>
      <div
        className="modal"
        role="dialog"
        aria-labelledby="settings-title"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id="settings-title">Settings</h2>
        <label className="field">
          <span>Main URL</span>
          <input
            value={mainUrl}
            onChange={(e) => setMainUrl(e.target.value)}
            placeholder="http://127.0.0.1:8000"
            autoComplete="off"
          />
        </label>
        <label className="field">
          <span>Bearer token</span>
          <input
            type="password"
            value={mainToken}
            onChange={(e) => setMainToken(e.target.value)}
            placeholder="[orchestra].main_token (optional if Main has none)"
            autoComplete="off"
          />
        </label>
        {error && <p className="modal-error">{error}</p>}
        <div className="modal-actions">
          <button type="button" className="btn ghost" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn primary"
            disabled={saving}
            onClick={() => void submit()}
          >
            Save
          </button>
        </div>
      </div>
    </div>
  )
}
