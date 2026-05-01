/* Organon theme controller
 * - Reads/writes "organon-theme" in localStorage
 * - Sets data-theme on <html>
 * - Propagates the theme to embedded Grafana iframes by appending
 *   &theme=light|dark to their src on first load and re-loading them
 *   when the user toggles. Uses a MutationObserver to catch iframes
 *   that are added dynamically by dynamic_tab.js.
 */
(function () {
  var STORAGE_KEY = 'organon-theme';

  function currentTheme() {
    var saved = null;
    try { saved = localStorage.getItem(STORAGE_KEY); } catch (e) {}
    if (saved === 'light' || saved === 'dark') return saved;
    // Default to dark when nothing saved and no explicit OS preference for light.
    return (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches)
      ? 'light' : 'dark';
  }

  function ensureThemeOnUrl(src, theme) {
    if (!src) return src;
    try {
      var url = new URL(src, window.location.href);
      if (url.searchParams.get('theme') === theme) return null;
      url.searchParams.set('theme', theme);
      return url.pathname + url.search + (url.hash || '');
    } catch (e) {
      // Manual fallback for relative paths
      var sep = src.indexOf('?') >= 0 ? '&' : '?';
      if (src.indexOf('theme=' + theme) >= 0) return null;
      // Strip any existing theme=...
      src = src.replace(/([?&])theme=(light|dark)(&?)/, function (m, p1, p2, p3) {
        return p3 ? p1 : (p1 === '?' ? '?' : '');
      }).replace(/[?&]$/, '');
      return src + sep + 'theme=' + theme;
    }
  }

  function syncFrame(f, theme) {
    if (!f) return;
    var src = f.getAttribute('src');
    if (!src) return;
    if (src.indexOf('/grafana/') < 0) return;
    var newSrc = ensureThemeOnUrl(src, theme);
    if (newSrc) f.setAttribute('src', newSrc);
  }

  function syncAll(theme) {
    document.querySelectorAll('iframe').forEach(function (f) { syncFrame(f, theme); });
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    try { localStorage.setItem(STORAGE_KEY, theme); } catch (e) {}
    syncAll(theme);
    var btn = document.querySelector('.theme-toggle');
    if (btn) btn.setAttribute('aria-label', 'Switch to ' + (theme === 'dark' ? 'light' : 'dark') + ' theme');
  }

  function toggle() {
    var t = (document.documentElement.getAttribute('data-theme') === 'dark') ? 'light' : 'dark';
    applyTheme(t);
  }

  applyTheme(currentTheme());

  document.addEventListener('DOMContentLoaded', function () {
    var btn = document.querySelector('.theme-toggle');
    if (btn) btn.addEventListener('click', toggle);
    syncAll(currentTheme());

    // Watch for iframes added later (dynamic_tab.js inserts them when a tab is opened)
    var obs = new MutationObserver(function (mutations) {
      var theme = currentTheme();
      mutations.forEach(function (m) {
        m.addedNodes && m.addedNodes.forEach(function (n) {
          if (!n) return;
          if (n.tagName === 'IFRAME') {
            syncFrame(n, theme);
          } else if (n.querySelectorAll) {
            n.querySelectorAll('iframe').forEach(function (f) { syncFrame(f, theme); });
          }
        });
      });
    });
    obs.observe(document.body, { childList: true, subtree: true });

    // Also intercept setAttribute('src', ...) on iframe elements so any
    // last-second src change still gets the theme appended.
    var origSetAttr = HTMLIFrameElement.prototype.setAttribute;
    HTMLIFrameElement.prototype.setAttribute = function (name, value) {
      if (name === 'src' && typeof value === 'string' && value.indexOf('/grafana/') >= 0) {
        var t = currentTheme();
        var fixed = ensureThemeOnUrl(value, t);
        if (fixed) value = fixed;
      }
      return origSetAttr.call(this, name, value);
    };
  });

  window.organonTheme = { get: currentTheme, set: applyTheme, toggle: toggle };
})();
