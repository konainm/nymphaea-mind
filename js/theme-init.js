(function initTheme() {
  try {
    var saved = window.localStorage.getItem('nymphaea_theme');
    var preferred = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    var theme = (saved === 'dark' || saved === 'light') ? saved : preferred;
    document.documentElement.setAttribute('data-theme', theme);
  } catch (err) {
    document.documentElement.setAttribute('data-theme', 'light');
  }
})();
