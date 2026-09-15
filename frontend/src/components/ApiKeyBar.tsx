/**
 * API key entry.
 *
 * The server may or may not require a key: when `API_KEYS` is unset every
 * request succeeds without one. Rather than ask the server up front, this stays
 * out of the way until a request actually comes back 401, which is the only
 * moment the answer matters.
 */

import { useEffect, useRef, useState } from 'react'

import { UNAUTHORIZED_EVENT, getApiKey, setApiKey } from '../services/api'

export default function ApiKeyBar() {
  const [open, setOpen] = useState(false)
  const [key, setKey] = useState(getApiKey)
  const [rejected, setRejected] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  // Opened by any 401, from anywhere in the app.
  useEffect(() => {
    const onUnauthorized = () => {
      setRejected(true)
      setOpen(true)
    }
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
  }, [])

  useEffect(() => {
    if (open) inputRef.current?.focus()
  }, [open])

  const save = (event: React.FormEvent) => {
    event.preventDefault()
    setApiKey(key.trim())
    setRejected(false)
    setOpen(false)
    // Simplest correct way to re-run every in-flight page load with the new
    // key. A key change is rare, so the reload is not worth threading state
    // through every page to avoid.
    window.location.reload()
  }

  const clear = () => {
    setApiKey('')
    setKey('')
    setRejected(false)
    window.location.reload()
  }

  const stored = getApiKey()

  return (
    <div className="api-key">
      <button
        type="button"
        className={rejected ? 'small danger' : 'small ghost'}
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        title={stored ? 'Change the API key' : 'Set an API key'}
      >
        {rejected ? 'Key required' : stored ? 'API key set' : 'API key'}
      </button>

      {open && (
        <form className="api-key-popover" onSubmit={save}>
          <label htmlFor="api-key-input">API key</label>
          <input
            id="api-key-input"
            ref={inputRef}
            type="password"
            value={key}
            autoComplete="off"
            spellCheck={false}
            placeholder="Paste your key"
            onChange={(event) => setKey(event.target.value)}
          />
          {rejected && (
            <p className="api-key-hint error">
              The server rejected that key. Check it and try again.
            </p>
          )}
          <p className="api-key-hint">
            Sent as <code>X-API-Key</code>. Stored in this browser only. Leave
            blank if this server has no keys configured.
          </p>
          <div className="button-row">
            <button type="submit" className="primary small">
              Save
            </button>
            {stored && (
              <button type="button" className="small ghost" onClick={clear}>
                Clear
              </button>
            )}
          </div>
        </form>
      )}
    </div>
  )
}
