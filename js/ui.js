/**
 * Safe DOM builders, accessible modal/toast primitives, SVG icon factory,
 * and timezone date formatters.
 *
 * Security: Strictly uses document.createElement / textContent / createElementNS.
 * NEVER uses innerHTML, outerHTML, insertAdjacentHTML, or native alert/confirm/prompt.
 */

export const COMMON_TIMEZONES = [
  'America/New_York',
  'America/Chicago',
  'America/Denver',
  'America/Los_Angeles',
  'America/Toronto',
  'America/Vancouver',
  'Europe/London',
  'Europe/Paris',
  'Europe/Berlin',
  'Asia/Dubai',
  'Asia/Kolkata',
  'Asia/Karachi',
  'Asia/Singapore',
  'Australia/Sydney',
  'UTC',
];

export const WEEKDAY_NAMES = [
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
  'Sunday',
];

export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'className') {
      node.className = String(value);
    } else if (key === 'text') {
      node.textContent = String(value);
    } else if (key === 'value' && ('value' in node)) {
      node.value = String(value);
    } else if (key === 'checked' && ('checked' in node)) {
      node.checked = Boolean(value);
    } else if (key === 'disabled' && ('disabled' in node)) {
      node.disabled = Boolean(value);
    } else if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === 'dataset' && typeof value === 'object') {
      for (const [dk, dv] of Object.entries(value)) {
        if (dv !== undefined && dv !== null) {
          node.dataset[dk] = String(dv);
        }
      }
    } else {
      node.setAttribute(key, value === true ? '' : String(value));
    }
  }

  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === null || child === undefined || child === false) continue;
    if (typeof child === 'string' || typeof child === 'number') {
      node.appendChild(document.createTextNode(String(child)));
    } else if (child instanceof Node) {
      node.appendChild(child);
    }
  }
  return node;
}

const SVG_NS = 'http://www.w3.org/2000/svg';

export function svgIcon(name, size = 18) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('width', String(size));
  svg.setAttribute('height', String(size));
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.8');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');

  const addPath = (d) => {
    const p = document.createElementNS(SVG_NS, 'path');
    p.setAttribute('d', d);
    svg.appendChild(p);
  };
  const addCircle = (cx, cy, r) => {
    const c = document.createElementNS(SVG_NS, 'circle');
    c.setAttribute('cx', String(cx));
    c.setAttribute('cy', String(cy));
    c.setAttribute('r', String(r));
    svg.appendChild(c);
  };

  if (name === 'sun') {
    addCircle(12, 12, 4);
    addPath('M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41');
  } else if (name === 'moon') {
    addPath('M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z');
  } else if (name === 'check') {
    addPath('M20 6L9 17l-5-5');
  } else if (name === 'calendar') {
    addPath('M8 2v4M16 2v4M3 10h18M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z');
  } else if (name === 'lock') {
    addPath('M7 11V7a5 5 0 0 1 10 0v4M5 11h14a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2z');
  } else if (name === 'video') {
    addPath('M23 7l-7 5 7 5V7zM14 5H3a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2z');
  } else if (name === 'external') {
    addPath('M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6M15 3h6v6M10 14L21 3');
  }
  return svg;
}

export function showToast(message, type = 'info') {
  const region = document.getElementById('toast-region');
  if (!region) return;
  const toast = el('div', {
    className: type === 'error' ? 'toast toast-error' : 'toast',
    role: 'status',
    text: message,
  });
  region.appendChild(toast);
  window.setTimeout(() => {
    toast.remove();
  }, 4200);
}

let activeModalCleanup = null;

export function openModal({ title, bodyNode, footerNodes = [] }) {
  const backdrop = document.getElementById('modal-backdrop');
  const titleEl = document.getElementById('modal-title');
  const bodyEl = document.getElementById('modal-body');
  const footerEl = document.getElementById('modal-footer');
  const closeBtn = document.getElementById('modal-close');
  if (!backdrop || !titleEl || !bodyEl || !footerEl) return;

  titleEl.textContent = title;
  bodyEl.replaceChildren();
  if (bodyNode) bodyEl.appendChild(bodyNode);

  footerEl.replaceChildren();
  for (const node of footerNodes) {
    if (node) footerEl.appendChild(node);
  }

  backdrop.classList.remove('hidden');

  const onKeyDown = (evt) => {
    if (evt.key === 'Escape') closeModal();
  };
  const onBackdropClick = (evt) => {
    if (evt.target === backdrop) closeModal();
  };
  const onCloseClick = () => closeModal();

  document.addEventListener('keydown', onKeyDown);
  backdrop.addEventListener('click', onBackdropClick);
  if (closeBtn) closeBtn.addEventListener('click', onCloseClick);

  activeModalCleanup = () => {
    document.removeEventListener('keydown', onKeyDown);
    backdrop.removeEventListener('click', onBackdropClick);
    if (closeBtn) closeBtn.removeEventListener('click', onCloseClick);
  };

  if (closeBtn) closeBtn.focus();
}

export function closeModal() {
  const backdrop = document.getElementById('modal-backdrop');
  if (backdrop) backdrop.classList.add('hidden');
  if (activeModalCleanup) {
    activeModalCleanup();
    activeModalCleanup = null;
  }
}

export function getBrowserTimezone(fallback = 'America/New_York') {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return tz || fallback;
  } catch {
    return fallback;
  }
}

export function timezoneOptions(currentTz) {
  const set = new Set(COMMON_TIMEZONES);
  if (currentTz) set.add(currentTz);
  return Array.from(set);
}

export function formatSlotDateTime(isoUtc, tz) {
  try {
    const dt = new Date(isoUtc);
    const datePart = new Intl.DateTimeFormat('en-US', {
      timeZone: tz,
      weekday: 'long',
      month: 'long',
      day: 'numeric',
      year: 'numeric',
    }).format(dt);
    const timePart = new Intl.DateTimeFormat('en-US', {
      timeZone: tz,
      hour: 'numeric',
      minute: '2-digit',
      timeZoneName: 'short',
    }).format(dt);
    return { datePart, timePart, full: `${datePart} · ${timePart}` };
  } catch {
    return { datePart: isoUtc, timePart: '', full: isoUtc };
  }
}

export function formatShortDate(isoDate) {
  const [y, m, d] = isoDate.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d, 12, 0, 0));
  return new Intl.DateTimeFormat('en-US', {
    timeZone: 'UTC',
    weekday: 'short',
    month: 'short',
    day: 'numeric',
  }).format(dt);
}

export function formatModality(modality) {
  return modality === 'in_person' ? 'In-Person Office' : 'Telehealth Video';
}

export function buildGoogleCalendarUrl(appt, practitionerName = 'Nilofer') {
  const toGCalStamp = (iso) =>
    new Date(iso)
      .toISOString()
      .replace(/[-:]/g, '')
      .replace(/\.\d{3}Z$/, 'Z');
  const params = new URLSearchParams({
    action: 'TEMPLATE',
    text: `Nymphaea Mind: ${appt.serviceName} with ${practitionerName}`,
    dates: `${toGCalStamp(appt.slotStartUtc)}/${toGCalStamp(appt.slotEndUtc)}`,
    details: `Therapy session at Nymphaea Mind (${formatModality(appt.modality)}). Reference: ${appt.referenceCode}.`,
    location: formatModality(appt.modality),
  });
  return `https://calendar.google.com/calendar/render?${params.toString()}`;
}

export function evaluatePasswordStrength(pw) {
  if (!pw) return { level: '', label: 'Use at least 12 characters (passphrases welcome).' };
  if (pw.length < 12) {
    return {
      level: 'weak',
      label: `${12 - pw.length} more character${12 - pw.length === 1 ? '' : 's'} needed (minimum 12).`,
    };
  }
  const unique = new Set(pw).size;
  if (pw.length >= 16 && unique >= 8) {
    return { level: 'strong', label: 'Strong passphrase.' };
  }
  return { level: 'fair', label: 'Good passphrase (16+ characters makes it even stronger).' };
}
