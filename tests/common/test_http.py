import time

from common.http import USER_AGENT, make_session


def test_session_config():
    s = make_session(min_interval=0.2, retries=3)
    assert s.headers["User-Agent"] == USER_AGENT
    retry = s.get_adapter("https://example.org").max_retries
    assert retry.total == 3 and 429 in retry.status_forcelist and 503 in retry.status_forcelist
    assert retry.respect_retry_after_header


def test_min_interval(monkeypatch):
    s = make_session(min_interval=0.15)
    calls = []

    def fake_send(self, request, **kwargs):  # replaces the network call
        calls.append(time.monotonic())

        class R:
            status_code = 200

        return R()

    monkeypatch.setattr("requests.Session.request", lambda self, m, u, **k: fake_send(self, None))
    # PoliteSession.request calls super().request -> patched
    s.request("GET", "https://example.org/a")
    s.request("GET", "https://example.org/b")
    assert calls[1] - calls[0] >= 0.14
