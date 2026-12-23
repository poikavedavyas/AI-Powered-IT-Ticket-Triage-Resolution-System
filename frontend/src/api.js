const BASE = '/api'
const TOKEN_KEY = 'ita_token'

export const AUTH_UNAUTHORIZED_EVENT = 'ita:unauthorized'

async function request(path, { method = 'GET', token, body } = {}) {
  const headers = { 'Content-Type': 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`

  const res = await fetch(`${BASE}${path}`, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
  })

  const data = await res.json().catch(() => ({}))

  if (res.status === 401 && path !== '/auth/login' && path !== '/auth/register') {
    localStorage.removeItem(TOKEN_KEY)
    window.dispatchEvent(new CustomEvent(AUTH_UNAUTHORIZED_EVENT))
  }

  if (!res.ok) {
    const msg =
      typeof data.detail === 'string'
        ? data.detail
        : JSON.stringify(data.detail || `Request failed (${res.status})`)
    throw new Error(msg)
  }
  return data
}

export const register = ({ email, full_name, password }) =>
  request('/auth/register', {
    method: 'POST',
    body: { email, full_name, password },
  })

export const login = (email, password) =>
  request('/auth/login', { method: 'POST', body: { email, password } })

export const fetchMe = (token) =>
  request('/auth/me', { token })

export const triageTicket = (token, payload) =>
  request('/triage-and-recommend', { method: 'POST', token, body: payload })

export const submitFeedback = (
  token,
  { event_id, feedback_label, reviewer_notes = '', resolution_minutes, assisted_resolution_minutes }
) => {
  const minutes = assisted_resolution_minutes ?? resolution_minutes
  return request('/feedback', {
    method: 'POST',
    token,
    body: {
      event_id,
      feedback_label,
      reviewer_notes,
      assisted_resolution_minutes: minutes != null ? Number(minutes) : null,
    },
  })
}

export const fetchMttr = (token) =>
  request('/mttr', { token })