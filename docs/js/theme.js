// Quantum Titanium — centralized theme switcher, shared by every page.
// Call applyInitialTheme() synchronously in <head> (inline, before paint) to
// avoid a flash of the wrong theme; call wireThemeToggle() once the
// #theme-toggle button exists in the DOM.
(function (global) {
  function initialTheme() {
    try {
      var saved = localStorage.getItem('sixc-theme');
      if (saved) return saved;
    } catch (e) {}
    return (matchMedia('(prefers-color-scheme: dark)').matches) ? 'dark' : 'light';
  }

  function applyInitialTheme() {
    try { document.documentElement.dataset.theme = initialTheme(); } catch (e) {}
  }

  function wireThemeToggle() {
    var btn = document.getElementById('theme-toggle');
    if (!btn) return;
    function apply(theme) {
      document.documentElement.dataset.theme = theme;
      btn.setAttribute('aria-pressed', String(theme === 'dark'));
      btn.setAttribute('aria-label', theme === 'dark' ? 'Cambiar a modo claro' : 'Cambiar a modo oscuro');
    }
    apply(document.documentElement.dataset.theme || 'light');
    btn.addEventListener('click', function () {
      var next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      try { localStorage.setItem('sixc-theme', next); } catch (e) {}
      apply(next);
    });
  }

  global.SixcTheme = { applyInitialTheme: applyInitialTheme, wireThemeToggle: wireThemeToggle };
})(window);
