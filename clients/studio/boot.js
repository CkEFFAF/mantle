// Session gate for the studio: unauthenticated visitors go to the existing sign-in page.
(function () {
  // The app reuses this answer instead of asking again.
  window.MANTLE_SESSION = fetch('/v1/auth/session', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
    .then(function (r) { return r.ok ? r.json() : null })
    .then(function (s) {
      if (!s || s.mfa_pending || s.pending) location.replace('/login')
      else return s
    })
    .catch(function () { /* offline: keep the cached UI; API calls will report errors */ })
})()
