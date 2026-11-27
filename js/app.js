import { fetchPractice, fetchSessionState } from './api.js?v=20261127d';
import { el, showToast, svgIcon } from './ui.js?v=20261127d';
import { renderAboutView } from './views/about.js?v=20261127d';
import { renderHomeView } from './views/home.js?v=20261127d';
import { renderMindfulnessView } from './views/mindfulness.js?v=20261127d';
import { renderScheduleView } from './views/schedule.js?v=20261127i';

const ROUTES = {
  '/': { title: 'Nymphaea Mind — Private Therapy Practice & Scheduling', render: renderHomeView },
  '/about': { title: 'Meet Nilofer | Nymphaea Mind', render: renderAboutView },
  '/schedule': { title: 'Schedule Therapy | Nymphaea Mind', render: renderScheduleView },
  '/mindfulness': { title: 'Mindfulness Extras | Nymphaea Mind', render: renderMindfulnessView },
};

const appState = {
  practice: null,
  activeCleanup: null,
};

function normalizePath(pathname) {
  const clean = (pathname || '/').replace(/\/+$/, '') || '/';
  return ROUTES[clean] ? clean : '/';
}

function updateThemeIcon() {
  const iconHost = document.getElementById('theme-toggle-icon');
  const current = document.documentElement.getAttribute('data-theme') || 'light';
  if (iconHost) {
    iconHost.replaceChildren(svgIcon(current === 'dark' ? 'sun' : 'moon', 18));
  }
  const metaTheme = document.getElementById('theme-color-meta');
  if (metaTheme) {
    metaTheme.setAttribute('content', current === 'dark' ? '#171213' : '#fbf7f0');
  }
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
  const header = document.getElementById('site-header');
  if (!toggle || !nav) return;
  toggle.addEventListener('click', () => {
    const isOpen = nav.classList.toggle('open');
    toggle.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
  });
  document.addEventListener('click', (evt) => {
    if (!nav.classList.contains('open')) return;
    if (header && !header.contains(evt.target)) {
      closeMobileNav();
    }
  });
  document.addEventListener('keydown', (evt) => {
    if (evt.key === 'Escape' && nav.classList.contains('open')) {
      closeMobileNav();
      toggle.focus();
    }
  });
}

function closeMobileNav() {
  const toggle = document.getElementById('nav-toggle');
  const nav = document.getElementById('primary-nav');
  if (nav) nav.classList.remove('open');
  if (toggle) toggle.setAttribute('aria-expanded', 'false');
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
    routeParams,
    navigate,
    refreshPractice,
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
    const [, practiceData] = await Promise.all([
      fetchSessionState(),
      fetchPractice(),
    ]);
    appState.practice = practiceData;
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
