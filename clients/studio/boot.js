// Session gate for the studio: unauthenticated visitors go to the existing sign-in page.
(function () {
  fetch('/v1/auth/session', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
    .then(function (r) { return r.ok ? r.json() : null })
    .then(function (s) {
      if (!s || s.mfa_pending || s.pending) location.replace('/login')
      else window.MANTLE_SESSION = s
    })
    .catch(function () { /* offline: keep the cached UI; API calls will report errors */ })
})()
