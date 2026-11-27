/**
 * Secure API Client for Nymphaea Mind.
 *
 * - Relies exclusively on server-set HttpOnly SameSite=Lax cookies (credentials: 'same-origin').
 * - Holds the CSRF token strictly in module memory — NEVER in localStorage or sessionStorage.
 * - Never prints user objects, tokens, or PII to the browser console.
 */

let inMemoryCsrfToken = '';

export function setCsrfToken(token) {
  if (typeof token === 'string' && token.length > 0) {
    inMemoryCsrfToken = token;
  }
}

export function clearCsrfToken() {
  inMemoryCsrfToken = '';
}

async function request(path, { method = 'GET', body = null } = {}) {
  const headers = {
    Accept: 'application/json',
  };

  if (method === 'POST') {
    headers['Content-Type'] = 'application/json';
    if (!inMemoryCsrfToken) {
      await fetchSessionState();
    }
    headers['X-CSRF-Token'] = inMemoryCsrfToken;
  }

  const response = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers,
    body: body !== null ? JSON.stringify(body) : undefined,
  });

  let payload = {};
  const contentType = response.headers.get('Content-Type') || '';
  if (contentType.includes('application/json')) {
    payload = await response.json();
  }

  if (payload && typeof payload.csrfToken === 'string') {
    setCsrfToken(payload.csrfToken);
  }

  if (!response.ok) {
    const err = new Error(payload.error || payload.message || 'Request could not be completed.');
    err.status = response.status;
    throw err;
  }

  return payload;
}

export async function fetchSessionState() {
  const data = await request('/api/auth/csrf');
  return data;
}

export async function fetchPractice() {
  return request('/api/practice');
}

export async function fetchMonthAvailability({ serviceId, month, tz, excludeId }) {
  const params = new URLSearchParams({
    serviceId: String(serviceId),
    month,
    tz,
  });
  if (excludeId) params.set('excludeId', String(excludeId));
  return request(`/api/availability/month?${params.toString()}`);
}

export async function fetchDayAvailability({ serviceId, date, tz, excludeId }) {
  const params = new URLSearchParams({
    serviceId: String(serviceId),
    date,
    tz,
  });
  if (excludeId) params.set('excludeId', String(excludeId));
  return request(`/api/availability/day?${params.toString()}`);
}

export async function fetchNextAvailability({ serviceId, tz }) {
  const params = new URLSearchParams({
    serviceId: String(serviceId),
    tz,
  });
  return request(`/api/availability/next?${params.toString()}`);
}

export async function submitAppointmentRequest(payload) {
  return request('/api/appointment-requests', { method: 'POST', body: payload });
}

export async function submitGpayPayment(payload) {
  return request('/api/payment-submissions', { method: 'POST', body: payload });
}

export async function registerClient({ fullName, email, password }) {
  return request('/api/auth/register', {
    method: 'POST',
    body: { fullName, email, password },
  });
}

export async function loginAccount({ email, password }) {
  return request('/api/auth/login', {
    method: 'POST',
    body: { email, password },
  });
}

export async function logoutAccount() {
  const data = await request('/api/auth/logout', { method: 'POST', body: {} });
  clearCsrfToken();
  return data;
}

export async function setupPractitioner({ fullName, email, password }) {
  return request('/api/auth/setup-practitioner', {
    method: 'POST',
    body: { fullName, email, password },
  });
}

export async function bookDirectAppointment(payload) {
  return request('/api/appointments/book', { method: 'POST', body: payload });
}

export async function bookAppointment(payload) {
  return request('/api/appointments', { method: 'POST', body: payload });
}

export async function bookWithNewAccount(payload) {
  return request('/api/appointments/book-with-account', {
    method: 'POST',
    body: payload,
  });
}

export async function fetchClientAppointments() {
  return request('/api/client/appointments');
}

export async function rescheduleAppointment(id, { slotStartUtc, clientTimezone }) {
  return request(`/api/client/appointments/${encodeURIComponent(String(id))}/reschedule`, {
    method: 'POST',
    body: { slotStartUtc, clientTimezone },
  });
}

export async function cancelAppointment(id, { reason }) {
  return request(`/api/client/appointments/${encodeURIComponent(String(id))}/cancel`, {
    method: 'POST',
    body: { reason },
  });
}

export async function fetchPractitionerDashboard() {
  return request('/api/practitioner/dashboard');
}

export async function practitionerUpdateAppointment(id, payload) {
  return request(`/api/practitioner/appointments/${encodeURIComponent(String(id))}/status`, {
    method: 'POST',
    body: payload,
  });
}

export async function practitionerConfirmPayment(id, payload = {}) {
  return request(`/api/practitioner/appointments/${encodeURIComponent(String(id))}/confirm-payment`, {
    method: 'POST',
    body: payload,
  });
}

export async function practitionerUpdateTimeRequest(id, payload) {
  return request(`/api/practitioner/appointment-requests/${encodeURIComponent(String(id))}/status`, {
    method: 'POST',
    body: payload,
  });
}

export async function practitionerSaveGoogleCalendar(payload) {
  return request('/api/practitioner/google-calendar', { method: 'POST', body: payload });
}

export async function practitionerTestGoogleCalendar() {
  return request('/api/practitioner/google-calendar/test', { method: 'POST', body: {} });
}

export async function practitionerSyncGoogleCalendarNow() {
  return request('/api/practitioner/google-calendar/sync-now', { method: 'POST', body: {} });
}

export async function practitionerSaveAvailability(payload) {
  return request('/api/practitioner/availability', { method: 'POST', body: payload });
}

export async function practitionerAddBlock(payload) {
  return request('/api/practitioner/blocked-dates/add', { method: 'POST', body: payload });
}

export async function practitionerRemoveBlock(id) {
  return request('/api/practitioner/blocked-dates/remove', { method: 'POST', body: { id } });
}

export async function practitionerSaveService(payload) {
  return request('/api/practitioner/services/save', { method: 'POST', body: payload });
}

export async function practitionerSaveProfile(payload) {
  return request('/api/practitioner/profile', { method: 'POST', body: payload });
}
