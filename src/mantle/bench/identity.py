"""Loopback identity measurements for a disposable benchmark account."""

import json
from collections.abc import Callable
from datetime import timedelta
from http.client import HTTPConnection
from http.cookies import CookieError, SimpleCookie
from time import perf_counter
from uuid import UUID

from mantle.core.clock import SystemClock

from .http_reads import loopback_connection, p95

IDENTITY_OPERATIONS = (
    "auth.login",
    "auth.account.profile",
    "auth.account.update",
    "auth.pat.profile",
)
_CSRF = "X-CSRF-Token"


class _Client:
    def __init__(self, connection: HTTPConnection) -> None:
        self.connection = connection
        self.cookies: SimpleCookie = SimpleCookie()
        self.csrf = ""

    def request(
        self,
        method: str,
        path: str,
        expected: int,
        body: dict[str, object] | None = None,
        *,
        bearer: str | None = None,
    ) -> tuple[float, dict[str, object]]:
        headers = {"Accept": "application/json"}
        if bearer is not None:
            headers["Authorization"] = f"Bearer {bearer}"
        else:
            headers["Cookie"] = "; ".join(
                f"{name}={cookie.coded_value}" for name, cookie in self.cookies.items()
            )
            if self.csrf:
                headers[_CSRF] = self.csrf
        data = json.dumps(body).encode("utf-8") if body is not None else None
        if data is not None:
            headers["Content-Type"] = "application/json"

        start = perf_counter()
        self.connection.request(method, path, body=data, headers=headers)
        with self.connection.getresponse() as response:
            payload = response.read()
            elapsed = (perf_counter() - start) * 1000
            if response.status != expected:
                raise ValueError(f"Identity benchmark {method} returned HTTP {response.status}")
            try:
                for cookie in response.headers.get_all("Set-Cookie", []):
                    self.cookies.load(cookie)
                self.csrf = response.headers.get(_CSRF, self.csrf)
                decoded = json.loads(payload) if payload else {}
            except (CookieError, UnicodeError, ValueError):
                raise ValueError("Identity benchmark received an invalid HTTP reply") from None
        if not isinstance(decoded, dict):
            raise ValueError("Identity benchmark expected a JSON object")
        return elapsed, decoded


def _text(reply: dict[str, object], key: str) -> str:
    value = reply.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"Identity benchmark reply is missing {key}")
    return value


def _identifier(reply: dict[str, object], key: str) -> UUID:
    try:
        return UUID(_text(reply, key))
    except ValueError:
        raise ValueError(f"Identity benchmark reply has an invalid {key}") from None


def _time(samples: int, sample: Callable[[], float]) -> float:
    sample()
    return p95([sample() for _ in range(samples)])


def measure_identity(base_url: str, samples: int, login: str, password: str) -> dict[str, float]:
    if samples < 1:
        raise ValueError("Sample count must be positive")
    connection = loopback_connection(base_url)
    browser = _Client(connection)
    try:
        return _measure(browser, samples, login, password)
    finally:
        connection.close()


def _measure(browser: _Client, samples: int, login: str, password: str) -> dict[str, float]:
    def sign_in() -> float:
        elapsed, reply = browser.request(
            "POST", "/v1/auth/login", 200, {"login": login, "password": password}
        )
        browser.csrf = _text(reply, "csrf_token")
        if reply.get("mfa_required") is not False:
            raise ValueError("Identity benchmark requires an account with MFA disabled")
        return elapsed

    try:
        timings = {"auth.login": _time(samples, sign_in)}
        _, profile = browser.request("GET", "/v1/me", 200)
        user_id = _identifier(profile, "user_id")
        timings["auth.account.profile"] = _time(
            samples, lambda: browser.request("GET", "/v1/me", 200)[0]
        )
        locale = profile.get("locale")
        other = "fr" if locale == "en" else "en"

        def update() -> float:
            nonlocal other
            elapsed, _ = browser.request("PATCH", "/v1/me", 200, {"locale": other})
            other = "en" if other == "fr" else "fr"
            return elapsed

        try:
            timings["auth.account.update"] = _time(samples, update)
        finally:
            browser.request("PATCH", "/v1/me", 200, {"locale": locale})

        browser.request("POST", "/v1/auth/step-up", 204, {"password": password})
        _, issued = browser.request(
            "POST",
            "/v1/tokens",
            201,
            {
                "name": "Mantle identity benchmark",
                "expires_at": (SystemClock().now() + timedelta(hours=1)).isoformat(),
                "grants": [{"scope_pattern": f"user:{user_id}", "ops": ["account.read"]}],
            },
        )
        token_id = _identifier(issued, "id")
        try:
            token = _text(issued, "token")
            timings["auth.pat.profile"] = _time(
                samples, lambda: browser.request("GET", "/v1/me", 200, bearer=token)[0]
            )
        finally:
            browser.request("DELETE", f"/v1/tokens/{token_id}", 204)
        return timings
    finally:
        if browser.csrf:
            browser.request("POST", "/v1/auth/logout", 204)
