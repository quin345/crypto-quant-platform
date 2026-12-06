import json

import pytest

from portfolio.net.http import HttpBanned, HttpClient, HttpResponse, HttpTransportError


def resp(status, headers=None, text="{}"):
    return HttpResponse(status, headers or {}, text, 1)


def scripted(items):
    """Transport returning/raising items in order; records calls."""
    calls = []

    def t(method, url, headers, body, timeout):
        calls.append((method, url, dict(headers), body))
        it = items[min(len(calls) - 1, len(items) - 1)]
        if isinstance(it, Exception):
            raise it
        return it
    t.calls = calls
    return t


def client(kit, transport, clk=None, **kw):
    clk = clk or kit.FakeClock()
    args = dict(min_interval_ms=0, max_retries=3, timeout_s=5, transport=transport,
                sleep=clk.sleep, clock=clk.now)
    args.update(kw)
    return HttpClient(**args), clk


def test_429_retry_after_then_200(kit):
    t = scripted([resp(429, {"retry-after": "1"}), resp(200, text='{"ok":1}')])
    c, clk = client(kit, t)
    r = c.request("GET", "https://x.invalid/a")
    assert r.status == 200
    assert c.stats["retries"] == 1 and c.stats["http_429"] == 1 and c.stats["requests"] == 2
    assert sum(clk.sleeps) >= 1.0


def test_503_exhausts_retries_returns_last_response(kit):
    t = scripted([resp(503, text="boom")])
    c, clk = client(kit, t, max_retries=2)
    r = c.request("GET", "https://x.invalid/a")
    assert r.status == 503 and r.text == "boom"
    assert len(t.calls) == 3          # max_retries + 1 attempts
    assert c.stats["http_5xx"] == 3 and c.stats["retries"] == 2


def test_backoff_bounded_with_jitter(kit):
    t = scripted([resp(500)])
    c, clk = client(kit, t, max_retries=3, backoff_base_s=1.0, backoff_max_s=2.0)
    c.request("GET", "https://x.invalid/a")
    assert len(clk.sleeps) == 3
    for i, s in enumerate(clk.sleeps):
        cap = min(2.0, 2 ** i)
        assert 0.5 * cap <= s <= cap


def test_418_raises_banned_immediately(kit):
    t = scripted([resp(418)])
    c, _ = client(kit, t)
    with pytest.raises(HttpBanned):
        c.request("GET", "https://x.invalid/a")
    assert len(t.calls) == 1


def test_oserror_retried_then_transport_error(kit):
    t = scripted([OSError("connection reset")])
    c, _ = client(kit, t, max_retries=2)
    with pytest.raises(HttpTransportError):
        c.request("GET", "https://x.invalid/a")
    assert len(t.calls) == 3 and c.stats["transport_errors"] == 3


def test_oserror_then_success(kit):
    t = scripted([OSError("x"), resp(200)])
    c, _ = client(kit, t)
    assert c.request("GET", "https://x.invalid/a").status == 200


def test_4xx_not_retried(kit):
    t = scripted([resp(400, text='{"code":-1}')])
    c, _ = client(kit, t)
    assert c.request("GET", "https://x.invalid/a").status == 400
    assert len(t.calls) == 1


def test_pacing_with_fake_clock(kit):
    t = scripted([resp(200)])
    c, clk = client(kit, t, min_interval_ms=250)
    c.request("GET", "https://x.invalid/a")
    assert clk.sleeps == []           # first request is not delayed
    c.request("GET", "https://x.invalid/a")
    assert clk.sleeps == [pytest.approx(0.25)]
    clk.t += 10                       # long gap: no extra sleep
    c.request("GET", "https://x.invalid/a")
    assert len(clk.sleeps) == 1


def test_headers_query_and_json_body(kit):
    t = scripted([resp(200)])
    c, _ = client(kit, t)
    c.request("POST", "https://x.invalid/a?z=1", query=[("a", "1 2")], json_body={"k": [1]},
              headers={"X-Extra": "e"})
    method, url, hdrs, body = t.calls[0]
    assert url == "https://x.invalid/a?z=1&a=1+2"
    assert hdrs["User-Agent"] == "portfolio-dashboard/0.1" and hdrs["Accept"] == "application/json"
    assert hdrs["X-Extra"] == "e" and json.loads(body) == {"k": [1]}


def test_debug_log_has_no_query_or_headers(kit, caplog):
    t = scripted([resp(200)])
    c, _ = client(kit, t)
    with caplog.at_level("DEBUG", logger="portfolio.net.http"):
        c.request("GET", "https://x.invalid/p/ABCDEFGHIJKLMNOPQRSTUVWXYZ0123?signature=deadbeef",
                  headers={"X-MBX-APIKEY": "SECRETKEY"})
    text = caplog.text
    assert "signature" not in text and "SECRETKEY" not in text and "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123" not in text
    assert "/p/" in text


def test_default_transport_converts_http_error_to_response(monkeypatch):
    import io
    import urllib.error
    import urllib.request

    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {"Retry-After": "7"},
                                     io.BytesIO(b'{"msg":"no"}'))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    c = HttpClient(min_interval_ms=0, max_retries=0, timeout_s=1)
    r = c.request("GET", "https://x.invalid/a")
    assert (r.status, r.headers["retry-after"], r.text) == (403, "7", '{"msg":"no"}')


def test_default_transport_oserror_becomes_transport_error(monkeypatch):
    import urllib.error
    import urllib.request

    def fake_urlopen(req, timeout=None):
        raise urllib.error.URLError("refused")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    c = HttpClient(min_interval_ms=0, max_retries=0, timeout_s=1, sleep=lambda s: None)
    with pytest.raises(HttpTransportError):
        c.request("GET", "https://x.invalid/a")
