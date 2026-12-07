/**
 * GitHub Pages SPA route redirector (external script to preserve strict CSP).
 *
 * When a visitor opens a deep link such as /nymphaea-mind/schedule directly on
 * GitHub Pages, GitHub serves 404.html. If the requested path ends in one of
 * the known SPA routes, redirect cleanly to the site root with ?p=<route> so
 * index.html boots the SPA and restores the route via history.replaceState.
 */
(function () {
  var KNOWN_ROUTES = ['/about', '/schedule', '/mindfulness'];
  var pathname = window.location.pathname || '/';
  var clean = pathname.replace(/\/+$/, '') || '/';

  for (var i = 0; i < KNOWN_ROUTES.length; i += 1) {
    var route = KNOWN_ROUTES[i];
    if (clean === route || clean.endsWith(route)) {
      var base = clean.slice(0, clean.length - route.length) || '/';
      if (!base.endsWith('/')) base += '/';
      var target = base + '?p=' + encodeURIComponent(route);
      window.location.replace(target);
      return;
    }
  }
})();
