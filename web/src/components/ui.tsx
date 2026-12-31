import { useState, type FormEvent, type ReactNode } from 'react'
import { ApiError } from '../api'
import type { Severity, Status } from '../types'

// Drawn on a 20-unit grid with one stroke width.
const ICONS = {
  incidents: 'M2 10h3l2-6 3.5 12L13 7l1.5 3H18',
  lab: 'M8 2.5h4M9 2.5v5L4 15.5a1.4 1.4 0 0 0 1.2 2h9.6a1.4 1.4 0 0 0 1.2-2L11 7.5v-5M6.3 12h7.4',
  accuracy: 'M3 3v14h14M7 13l3-4 2.5 2.5L17 6',
  settings: 'M3 6h7M14 6h3M3 14h3M10 14h7M12 4a2 2 0 1 1 0 4 2 2 0 0 1 0-4M8 12a2 2 0 1 1 0 4 2 2 0 0 1 0-4',
  open: 'M8 4l6 6-6 6',
  back: 'M12 4l-6 6 6 6',
  check: 'M4 10.5l4 4 8-9',
  cross: 'M5 5l10 10M15 5L5 15',
  copy: 'M7 7h9v9H7zM4 13V4h9',
  overview: 'M3.5 4h13v12h-13zM3.5 8.5h13M8.5 8.5V16',
  users: 'M7.5 9.5a3 3 0 1 0 0-6 3 3 0 0 0 0 6M2 17c0-3 2.4-4.8 5.5-4.8S13 14 13 17M13 3.8a3 3 0 0 1 0 5.4M15 12.6c1.9.6 3 2.2 3 4.4',
  workspaces: 'M3 3h5.5v5.5H3zM11.5 3H17v5.5h-5.5zM3 11.5h5.5V17H3zM11.5 11.5H17V17h-5.5z',
  history: 'M10 3a7 7 0 1 1-6.6 4.7M3 3.5v4.3h4.3M10 6.5V10l2.5 2',
  admin: 'M10 2.5l6 2.2v4.6c0 4-2.5 6.8-6 8.2-3.5-1.4-6-4.2-6-8.2V4.7zM7.3 10l2 2 3.5-4',
  search: 'M9 3.5a5.5 5.5 0 1 1 0 11 5.5 5.5 0 0 1 0-11M13 13l4 4',
}
export function Icon({ name }: { name: keyof typeof ICONS }) {
  return (
    <svg className="icon" viewBox="0 0 20 20" aria-hidden="true">
      <path d={ICONS[name]} />
    </svg>
  )
}

/** Severity by shape as well as colour: one, two or three strokes. */
export function SeverityMark({ severity }: { severity: Severity }) {
  const strokes = { minor: 1, major: 2, critical: 3 }[severity]
  return (
    <span className={`severity ${severity}`}>
      <svg viewBox="0 0 14 14" aria-hidden="true">
        {[0, 1, 2].map((i) => (
          <path key={i} d={`M${2.5 + i * 4.5} ${i < strokes ? 1.5 : 10}V12.5`} className={i < strokes ? 'on' : ''} />
        ))}
      </svg>
      {{ minor: 'Minor', major: 'Major', critical: 'Critical' }[severity]}
    </span>
  )
}

export function StatusMark({ status }: { status: Status }) {
  return (
    <span className={`status ${status}`}>
      <svg viewBox="0 0 12 12" aria-hidden="true">
        <circle cx="6" cy="6" r="4.5" />
        {status === 'acknowledged' && <path className="fill" d="M6 1.5a4.5 4.5 0 0 1 0 9z" />}
        {status === 'resolved' && <path d="M3.8 6.2l1.6 1.6 2.9-3.4" />}
      </svg>
      {{ open: 'Open', acknowledged: 'Acknowledged', resolved: 'Resolved' }[status]}
    </span>
  )
}

const errorText = (e: unknown) =>
  e instanceof ApiError ? e.message : 'The app can’t be reached. Check your connection and try again.'

/** Something didn't load or didn't save, what to do about it, and nothing when all is well. */
export function ErrorNote({ error, retry }: { error: unknown; retry?: () => void }) {
  if (!error) return null
  return (
    <p className="error-note" role="alert">
      {errorText(error)}
      {retry && (
        <button type="button" className="link" onClick={retry}>
          Try again
        </button>
      )}
    </p>
  )
}

export function Loading({ rows = 4, label }: { rows?: number; label: string }) {
  return (
    <div className="loading" role="status" aria-label={label}>
      {Array.from({ length: rows }, (_, i) => (
        <span key={i} />
      ))}
    </div>
  )
}

export function Empty({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="empty">
      <h2>{title}</h2>
      {children}
    </div>
  )
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  )
}

/** Asks once more in place, for what can't be undone. */
export function Sure({ ask, sure, busy, go }: { ask: string; sure: string; busy: boolean; go: () => void }) {
  const [asked, setAsked] = useState(false)
  if (!asked)
    return (
      <button type="button" className="link" onClick={() => setAsked(true)}>
        {ask}
      </button>
    )
  return (
    <span className="sure">
      <button type="button" className="danger" autoFocus disabled={busy} onClick={go}>
        {sure}
      </button>
      <button type="button" className="link" onClick={() => setAsked(false)}>
        Keep
      </button>
    </span>
  )
}

export const OwnPassword = ({ autoFocus }: { autoFocus?: boolean }) => (
  <Field label="Your password" hint="To be sure it’s you.">
    <input name="password" type="password" autoComplete="current-password" required maxLength={256} autoFocus={autoFocus} />
  </Field>
)

/** Asks for the password again, in place, before what only its owner should do. */
export function WithPassword({ ask, sure, look = 'danger', go, error }: { ask: string; sure: string; look?: 'danger' | 'primary'; go: (password: string) => Promise<unknown>; error: unknown }) {
  const [asked, setAsked] = useState(false)
  const [busy, setBusy] = useState(false)
  if (!asked)
    return (
      <div>
        <button type="button" onClick={() => setAsked(true)}>
          {ask}
        </button>
      </div>
    )
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    setBusy(true)
    go(String(new FormData(e.currentTarget).get('password')))
      .then(() => setAsked(false), () => {}) // The error is shown below.
      .finally(() => setBusy(false))
  }
  return (
    <form onSubmit={submit}>
      <OwnPassword autoFocus />
      <ErrorNote error={error} />
      <div className="actions">
        <button type="submit" className={look} disabled={busy}>
          {sure}
        </button>
        <button type="button" className="link" onClick={() => setAsked(false)}>
          Cancel
        </button>
      </div>
    </form>
  )
}

/** For what the server shows once and never again. */
export function Secret({ text, note }: { text: string; note: string }) {
  const [copied, setCopied] = useState<boolean | null>(null)
  return (
    <div className="secret" role="status">
      <p>{note}</p>
      <pre>{text}</pre>
      <button type="button" onClick={() => void navigator.clipboard.writeText(text).then(() => setCopied(true), () => setCopied(false))}>
        <Icon name={copied ? 'check' : 'copy'} /> {copied ? 'Copied' : 'Copy'}
      </button>
      {copied === false && <p>Copying didn’t work. Select the text and copy it yourself.</p>}
    </div>
  )
}
