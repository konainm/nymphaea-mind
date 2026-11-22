import { fetchPractice, fetchSessionState, logoutAccount } from './api.js';
import { el, showToast, svgIcon } from './ui.js';
import { renderAboutView } from './views/about.js';
import { renderHomeView } from './views/home.js';
import { renderMindfulnessView } from './views/mindfulness.js';
import { renderPortalView } from './views/portal.js';
import { renderPractitionerView } from './views/practitioner.js';
import { renderScheduleView } from './views/schedule.js';

const ROUTES = {
  '/': { title: 'Nymphaea Mind — Private Therapy Practice & Scheduling', render: renderHomeView },
  '/about': { title: 'Meet Nilofer | Nymphaea Mind', render: renderAboutView },
  '/schedule': { title: 'Schedule Therapy | Nymphaea Mind', render: renderScheduleView },
  '/my-sessions': { title: 'My Sessions | Nymphaea Mind', render: renderPortalView },
  '/mindfulness': { title: 'Mindfulness Extras | Nymphaea Mind', render: renderMindfulnessView },
  '/practitioner': { title: 'Practitioner Portal | Nymphaea Mind', render: renderPractitionerView },
};

const appState = {
  practice: null,
  auth: {
    user: null,
    practitionerInitialized: false,
  },
  activeCleanup: null,
};

function normalizePath(pathname) {
  const clean = (pathname || '/').replace(/\/+$/, '') || '/';
  return ROUTES[clean] ? clean : '/';
}

function updateThemeIcon() {
  const iconHost = document.getElementById('theme-toggle-icon');
  if (!iconHost) return;
  const current = document.documentElement.getAttribute('data-theme') || 'light';
  iconHost.replaceChildren(svgIcon(current === 'dark' ? 'sun' : 'moon', 18));
}

function initThemeToggle() {
  updateThemeIcon();
  const btn = document.getElementById('theme-toggle');
  if (!btn) return;
  btn.addEventListener('click', () => {
    const current = document.documentElement.getAttribute('data-theme') || 'light';
    const next = current === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    try {
      window.localStorage.setItem('nymphaea_theme', next);
    } catch {
      // ignore storage errors
    }
    updateThemeIcon();
  });
}

function initMobileNav() {
  const toggle = document.getElementById('nav-toggle');
  const nav = document.getElementById('primary-nav');
  if (!toggle || !nav) return;
  toggle.addEventListener('click', () => {
    const isOpen = nav.classList.toggle('open');
    toggle.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
  });
}

function closeMobileNav() {
  const toggle = document.getElementById('nav-toggle');
  const nav = document.getElementById('primary-nav');
  if (nav) nav.classList.remove('open');
  if (toggle) toggle.setAttribute('aria-expanded', 'false');
}

function renderHeaderAuth() {
  const host = document.getElementById('header-auth-area');
  if (!host) return;
  host.replaceChildren();

  if (!appState.auth.user) return;

  const user = appState.auth.user;
  host.appendChild(
    el('span', { className: 'user-pill' }, [
      el('span', { className: 'user-pill-dot', 'aria-hidden': 'true' }),
      el('span', { text: user.role === 'practitioner' ? `${user.fullName} (Practitioner)` : user.fullName }),
    ])
  );
  host.appendChild(
    el('button', {
      type: 'button',
      className: 'btn btn-ghost btn-sm',
      text: 'Sign Out',
      onClick: handleLogout,
    })
  );
}

async function handleLogout() {
  try {
    await logoutAccount();
  } catch {
    // Even if request fails, clear local memory state and force fresh reload
  }
  appState.auth.user = null;
  // Security requirement: clear client-side memory state and trigger full page reload on logout
  window.location.href = '/';
}

function updateActiveNav(path) {
  const links = document.querySelectorAll('[data-nav]');
  for (const link of links) {
    const target = link.getAttribute('data-nav');
    if (link.classList.contains('nav-link')) {
      link.classList.toggle('active', target === path);
      if (target === path) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
  }
}

function updateFooterMetadata() {
  const yearEl = document.getElementById('footer-year');
  if (yearEl) yearEl.textContent = String(new Date().getFullYear());
  const linkedinEl = document.getElementById('footer-linkedin-link');
  if (linkedinEl && appState.practice?.profile?.linkedin_url) {
    linkedinEl.setAttribute('href', appState.practice.profile.linkedin_url);
  }
}

async function refreshPractice() {
  appState.practice = await fetchPractice();
  updateFooterMetadata();
}

function setAuthUser(user, practitionerInitialized = null) {
  appState.auth.user = user;
  if (typeof practitionerInitialized === 'boolean') {
    appState.auth.practitionerInitialized = practitionerInitialized;
  }
  renderHeaderAuth();
}

function renderRoute(pathname, routeParams = {}) {
  const path = normalizePath(pathname);
  const route = ROUTES[path];
  const root = document.getElementById('app-root');
  if (!root || !appState.practice) return;

  if (appState.activeCleanup) {
    appState.activeCleanup();
    appState.activeCleanup = null;
  }

  document.title = route.title;
  updateActiveNav(path);
  closeMobileNav();

  const view = route.render({
    practice: appState.practice,
    auth: appState.auth,
    routeParams,
    navigate,
    setAuthUser,
    refreshPractice,
    onLogout: handleLogout,
  });

  root.replaceChildren(view.node);
  root.classList.remove('loading-shell');
  root.classList.remove('container');

  if (typeof view.cleanup === 'function') {
    appState.activeCleanup = view.cleanup;
  }

  window.scrollTo({ top: 0, behavior: 'instant' });
  const main = document.getElementById('main-content');
  if (main) main.focus({ preventScroll: true });
}

function navigate(path, routeParams = {}) {
  const target = normalizePath(path);
  if (window.location.pathname !== target) {
    window.history.pushState({ path: target }, '', target);
  }
  renderRoute(target, routeParams);
}

function bindGlobalNavLinks() {
  document.addEventListener('click', (evt) => {
    const link = evt.target.closest('a[data-nav]');
    if (!link) return;
    if (evt.metaKey || evt.ctrlKey || evt.shiftKey || evt.altKey) return;
    evt.preventDefault();
    const target = link.getAttribute('data-nav');
    if (target) navigate(target);
  });

  window.addEventListener('popstate', () => {
    renderRoute(window.location.pathname);
  });
}

async function bootstrap() {
  initThemeToggle();
  initMobileNav();
  bindGlobalNavLinks();

  try {
    const [sessionData, practiceData] = await Promise.all([
      fetchSessionState(),
      fetchPractice(),
    ]);
    appState.auth.user = sessionData.user || null;
    appState.auth.practitionerInitialized = Boolean(sessionData.practitionerInitialized);
    appState.practice = practiceData;
    renderHeaderAuth();
    updateFooterMetadata();
    renderRoute(window.location.pathname);
  } catch (err) {
    const root = document.getElementById('app-root');
    if (root) {
      root.replaceChildren(
        el('div', { className: 'surface-card not-found-card' }, [
          el('h2', { text: 'Unable to reach Nymphaea Mind server' }),
          el('p', { text: err.message || 'Please make sure the backend server is running and refresh the page.' }),
          el('button', {
            type: 'button',
            className: 'btn btn-primary mt-sm',
            text: 'Retry',
            onClick: () => window.location.reload(),
          }),
        ])
      );
    }
    showToast('Could not connect to practice server.', 'error');
  }
}

bootstrap();
