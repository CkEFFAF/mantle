"""Live API check for the daily calendar feed, .ics import, goals and check-ins (D-06).

Logs in with MANTLE_E2E_USER / MANTLE_E2E_PASS, prints one line per check, removes what it made.
Usage: python3 clients/studio/e2e/api_check_daily.py
"""

import http.cookiejar
import json
import os
import urllib.error
import urllib.request

BASE = os.environ.get("MANTLE_E2E_BASE", "https://mantle.effaf.me")
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
csrf = ""


def call(method, path, body=None, *, raw=False, anonymous=False):
    global csrf
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if method != "GET" and csrf:
        headers["X-CSRF-Token"] = csrf
    request = urllib.request.Request(
        path if path.startswith("http") else BASE + path, data, headers, method=method
    )
    try:
        reply = (urllib.request.urlopen if anonymous else opener.open)(request, timeout=30)
        status, text, got = reply.status, reply.read().decode(), reply.headers
    except urllib.error.HTTPError as error:
        status, text, got = error.code, error.read().decode(), error.headers
    if got.get("X-CSRF-Token"):
        csrf = got["X-CSRF-Token"]
    if raw:
        return status, text, got
    return status, (json.loads(text) if text.strip().startswith(("{", "[")) else text)


def check(name, ok, detail=""):
    print(("通过" if ok else "失败"), name, detail)


status, login = call(
    "POST",
    "/v1/auth/login",
    {"login": os.environ["MANTLE_E2E_USER"], "password": os.environ["MANTLE_E2E_PASS"]},
)
csrf = login.get("csrf_token", "") if isinstance(login, dict) else ""
check("登录", status == 200)
status, _ = call("POST", "/v1/daily/calendar-feed")
check("没确认密码时不能生成订阅链接", status == 401, f"({status})")
status, _ = call("POST", "/v1/auth/step-up", {"password": os.environ["MANTLE_E2E_PASS"]})
check("确认密码", status == 204)
status, feed = call("POST", "/v1/daily/calendar-feed")
url = feed.get("url", "") if isinstance(feed, dict) else ""
check("生成订阅链接", status == 200 and ".ics" in url)
ics = "\r\n".join(
    [
        "BEGIN:VCALENDAR",
        "BEGIN:VEVENT",
        "UID:api-check-1",
        "SUMMARY:验收测试日程",
        "DTSTART:20261228T020000Z",
        "DTEND:20261228T030000Z",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
)
status, imported = call("POST", "/v1/daily/calendar/import", {"ics": ics, "tz": "Asia/Shanghai"})
check("导入 .ics", status == 201 and imported.get("imported") == 1, str(imported))
status, again = call("POST", "/v1/daily/calendar/import", {"ics": ics, "tz": "Asia/Shanghai"})
check("重复导入会跳过", again.get("skipped") == 1, str(again))
status, text, headers = call("GET", url, raw=True, anonymous=True)
check(
    "不登录也能用链接读日历",
    status == 200 and "验收测试日程" in text and "BEGIN:VCALENDAR" in text,
    headers.get("Content-Type", ""),
)
status, _, _ = call("GET", url.replace("mtl_cal_", "mtl_cal_x"), raw=True, anonymous=True)
check("错误的链接读不到", status == 404, f"({status})")
status, goal = call("POST", "/v1/daily/goals", {"title": "验收测试目标", "due": "2027-02-28"})
call("POST", f"/v1/daily/goals/{goal['id']}/milestones", {"title": "验收里程碑", "progress": 0.1})
status, goals = call("GET", "/v1/daily/goals?tz=Asia/Shanghai")
mine = next(g for g in goals if g["id"] == goal["id"])
check(
    "目标进度计算",
    mine["days_left"] is not None and mine["expected_progress"] is not None,
    f"还剩 {mine['days_left']} 天，应到 {mine['expected_progress']}，延误 {mine['late_days']}",
)
status, saved = call("PUT", "/v1/daily/checkins/2026-12-14", {"text": "验收：本周检查"})
check("每周检查", status == 200, "")
status, _ = call("PUT", "/v1/daily/checkins/2026-12-15", {"text": "x"})
check("只能按周一记", status == 422, f"({status})")
# Cleanup.
call("DELETE", "/v1/daily/calendar-feed")
status, _, _ = call("GET", url, raw=True, anonymous=True)
check("关闭订阅后链接失效", status == 404, f"({status})")
status, cal = call("GET", "/v1/daily/calendar?from=2026-12-28&to=2026-12-28&tz=Asia/Shanghai")
for event in cal.get("events", []):
    if event["title"] == "验收测试日程":
        call("DELETE", f"/v1/daily/events/{event['id']}")
call("DELETE", f"/v1/daily/goals/{goal['id']}")
print("测试数据已清理")
