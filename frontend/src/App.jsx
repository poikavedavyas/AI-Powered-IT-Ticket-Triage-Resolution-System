import { useEffect, useState } from 'react'
import {
  AUTH_UNAUTHORIZED_EVENT,
  fetchMe,
  fetchMttr,
  login,
  register,
  submitFeedback,
  triageTicket,
  updateTicketStatus,
} from './api'
import './App.css'

const INITIAL_FORM = {
  title: '502 Bad Gateway on SSO login',
  description: 'Users hitting 502 errors after SAML redirect in production.',
  symptoms: 'timeout upstream, auth failure',
  application: 'SSO',
  environment: 'prod',
}

export default function App() {
  const [token, setToken] = useState(() => localStorage.getItem('ita_token') || '')
  const [currentUser, setCurrentUser] = useState(null)
  const [authMode, setAuthMode] = useState('signin') // 'signin' | 'signup'
  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [authError, setAuthError] = useState('')
  const [authLoading, setAuthLoading] = useState(false)

  const [form, setForm] = useState(INITIAL_FORM)
  const [triageLoading, setTriageLoading] = useState(false)
  const [triageError, setTriageError] = useState('')
  const [result, setResult] = useState(null)

  const [feedbackStatus, setFeedbackStatus] = useState('')
  const [mttr, setMttr] = useState(null)

  const [ticketId, setTicketId] = useState('')

  const [ticketStatus, setTicketStatus] = useState('open')
  const [statusLoading, setStatusLoading] = useState(false)
  const [statusMessage, setStatusMessage] = useState('')

  const handleLogout = () => {
    localStorage.removeItem('ita_token')
    setToken('')
    setCurrentUser(null)
    setResult(null)
    setMttr(null)
  }

  const loadMttr = async (activeToken) => {
    try {
      const data = await fetchMttr(activeToken)
      setMttr(data.summary)
    } catch {
      // Keep UI usable even if metrics refresh fails
    }
  }

  useEffect(() => {
    const onUnauthorized = () => handleLogout()
    window.addEventListener(AUTH_UNAUTHORIZED_EVENT, onUnauthorized)
    return () => window.removeEventListener(AUTH_UNAUTHORIZED_EVENT, onUnauthorized)
  }, [])

  useEffect(() => {
    if (!token) return
    let active = true
    ;(async () => {
      try {
        const me = await fetchMe(token)
        if (!active) return
        setCurrentUser(me)
        await loadMttr(token)
      } catch {
        if (active) handleLogout()
      }
    })()
    return () => {
      active = false
    }
  }, [token])

  const handleAuthSubmit = async (e) => {
    e.preventDefault()
    setAuthError('')
    setAuthLoading(true)
    try {
      const data =
        authMode === 'signup'
          ? await register({ email, full_name: fullName, password })
          : await login(email, password)

      const accessToken = data.access_token || data.token
      if (!accessToken) throw new Error('No access token returned by server.')
      localStorage.setItem('ita_token', accessToken)
      setToken(accessToken)
    } catch (err) {
      setAuthError(err.message)
    } finally {
      setAuthLoading(false)
    }
  }

  const handleTriage = async (e) => {
    e.preventDefault()
    setTriageError('')
    setFeedbackStatus('')
    setTriageLoading(true)
    try {
      const generatedTicketId = `INC-${crypto.randomUUID()}`
      setTicketId(generatedTicketId)

      const data = await triageTicket(token, {
        ...form,
        ticket_id: generatedTicketId,
      })

      setTicketStatus('open')
      setStatusMessage('')
      setResult(data)

    } catch (err) {
      setTriageError(err.message)
    } finally {
      setTriageLoading(false)
    }
  }

  const handleStatusUpdate = async (newStatus) => {
    if (!result?.ticket_id) return

    setStatusLoading(true)
    setStatusMessage('')

    try {
      await updateTicketStatus(token, result.ticket_id, newStatus)

      setTicketStatus(newStatus)
      setStatusMessage(`Ticket status updated to ${newStatus}.`)

      await loadMttr(token)
    } catch (err) {
      setStatusMessage(`Error: ${err.message}`)
    } finally {
      setStatusLoading(false)
    }
  }

  const handleFeedback = async (label) => {
  if (!result?.audit_event_id) return

  setFeedbackStatus('Saving...')

    try {
      await submitFeedback(token, {
        event_id: result.audit_event_id,
        feedback_label: label,
      })

      setFeedbackStatus(`Saved feedback: ${label}`)
      await loadMttr(token)
    } catch (err) {
      setFeedbackStatus(`Error: ${err.message}`)
    }
  }

  if (!token) {
    return (
      <div className="login-shell">
        <form className="card login-card" onSubmit={handleAuthSubmit}>
          <h1>IT Ticket Assistant</h1>
          <div className="auth-tabs">
            <button
              type="button"
              className={authMode === 'signin' ? 'ghost active' : 'ghost'}
              onClick={() => {
                setAuthMode('signin')
                setAuthError('')
              }}
            >
              Sign In
            </button>
            <button
              type="button"
              className={authMode === 'signup' ? 'ghost active' : 'ghost'}
              onClick={() => {
                setAuthMode('signup')
                setAuthError('')
              }}
            >
              Sign Up
            </button>
          </div>
          <p className="muted">
            {authMode === 'signin'
              ? 'Sign in with your registered account.'
              : 'Create a new account stored in PostgreSQL.'}
          </p>
          {authMode === 'signup' && (
            <label>
              Full Name
              <input
                type="text"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                required
              />
            </label>
          )}
          <label>
            Email
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              minLength={8}
              required
            />
          </label>
          {authError && <div className="error">{authError}</div>}
          <button type="submit" disabled={authLoading}>
            {authLoading
              ? authMode === 'signup'
                ? 'Creating account...'
                : 'Signing in...'
              : authMode === 'signup'
                ? 'Create Account'
                : 'Sign In'}
          </button>
        </form>
      </div>
    )
  }

  const cls = result?.classification
  const rec = result?.recommendation

  return (
    <div className="app">
      <header className="topbar">
        <div>
          <h1>IT Ticket Assistant</h1>
          {currentUser && <small className="muted">{currentUser.email} ({currentUser.role})</small>}
        </div>
        <div className="topbar-right">
          
        {mttr && (
          <div className="metrics">
            <span>
              Total Resolved: <strong>{mttr.total_resolved_tickets}</strong>
            </span>

            <span>
              Measured: <strong>{mttr.measured_tickets}</strong>
            </span>

            <span>
              Average MTTR:{' '}
              <strong>{mttr.avg_resolution_minutes.toFixed(2)} min</strong>
            </span>

            <span>
              Unmeasured: <strong>{mttr.unmeasured_resolved_tickets}</strong>
            </span>

            <span className="muted">
              Average is calculated using tickets with valid creation and resolution timestamps.
            </span>
          </div>
        )}

          <button className="ghost" onClick={handleLogout}>Sign Out</button>
        </div>
      </header>

      <main className="grid">
        <section className="card">
          <h2>Submit Incident</h2>
          <form onSubmit={handleTriage} className="stack">
            <label>
              Title
              <input
                value={form.title}
                onChange={(e) => setForm({ ...form, title: e.target.value })}
                required
              />
            </label>
            <label>
              Description
              <textarea
                rows={4}
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                required
              />
            </label>
            <label>
              Symptoms
              <input
                value={form.symptoms}
                onChange={(e) => setForm({ ...form, symptoms: e.target.value })}
              />
            </label>
            <div className="row">
              <label>
                Application
                <input
                  value={form.application}
                  onChange={(e) => setForm({ ...form, application: e.target.value })}
                  required
                />
              </label>
              <label>
                Environment
                <select
                  value={form.environment}
                  onChange={(e) => setForm({ ...form, environment: e.target.value })}
                >
                  <option value="prod">prod</option>
                  <option value="staging">staging</option>
                  <option value="dev">dev</option>
                </select>
              </label>
            </div>
            {triageError && <div className="error">{triageError}</div>}
            <button type="submit" disabled={triageLoading}>
              {triageLoading ? 'Analyzing...' : 'Triage & Recommend'}
            </button>
          </form>
        </section>

        <section className="card">
          <h2>Triage & Recommendation</h2>
          {!result ? (
            <p className="muted">Submit a ticket on the left to view predictions, cited KB runbooks, and escalation status.</p>
          ) : (
            <div className="stack">
              <div className="meta-row">
                <span className={`badge ${cls?.needs_human_review ? 'warn' : 'ok'}`}>
                  {cls?.needs_human_review ? 'Escalated for Review' : 'Ready to Act'}
                </span>
                <span className="muted">
                  Audit ID: <strong>{result.audit_event_id}</strong> · {result.latency_ms} ms
                </span>
              </div>
              <div className="feedback-box">
                <h3>Ticket Lifecycle</h3>

                <p>
                  Ticket ID: <strong>{result.ticket_id}</strong>
                </p>

                <label>
                  Update Status
                  <select
                    value={ticketStatus}
                    onChange={(e) => handleStatusUpdate(e.target.value)}
                    disabled={statusLoading}
                  >
                    <option value="open">Open</option>
                    <option value="In Progress">In Progress</option>
                    <option value="Escalated">Escalated</option>
                    <option value="Resolved">Resolved</option>
                    <option value="Closed">Closed</option>
                  </select>
                </label>

                {statusLoading && <small>Updating status...</small>}

                {statusMessage && (
                  <small className="muted">{statusMessage}</small>
                )}
              </div>

              <div className="pred-grid">
                <div className="pred-box">
                  <span className="muted">Category</span>
                  <strong>{cls?.category?.label}</strong>
                  <small>{(cls?.category?.confidence * 100).toFixed(1)}% conf</small>
                </div>
                <div className="pred-box">
                  <span className="muted">Subcategory</span>
                  <strong>{cls?.subcategory?.label}</strong>
                  <small>{(cls?.subcategory?.confidence * 100).toFixed(1)}% conf</small>
                </div>
                <div className="pred-box">
                  <span className="muted">Priority</span>
                  <strong>{cls?.priority?.label}</strong>
                  <small>{(cls?.priority?.confidence * 100).toFixed(1)}% conf</small>
                </div>
              </div>

              <div>
                <h3>Recommended Steps</h3>
                <p className="muted">{rec?.summary}</p>
                <ol>
                  {(rec?.recommended_steps || []).map((step, idx) => (
                    <li key={idx}>{step}</li>
                  ))}
                </ol>
              </div>

              {rec?.evidence?.length > 0 && (
                <div>
                  <h3>Cited Evidence</h3>
                  <ul className="evidence-list">
                    {rec.evidence.map((ev) => (
                      <li key={ev.source_id}>
                        <strong>{ev.source_id}</strong> — {ev.title}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="feedback-box">
                <h3>Analyst Feedback</h3>
                <div className="row align-center">
                  <div className="btn-group">
                    <button type="button" onClick={() => handleFeedback('Useful')}>Useful</button>
                    <button type="button" className="ghost" onClick={() => handleFeedback('Incorrect')}>Incorrect</button>
                    <button type="button" className="ghost" onClick={() => handleFeedback('Unresolved')}>Unresolved</button>
                  </div>
                </div>
                {feedbackStatus && <small className="muted">{feedbackStatus}</small>}
              </div>
            </div>
          )}
        </section>
      </main>
    </div>
  )
}