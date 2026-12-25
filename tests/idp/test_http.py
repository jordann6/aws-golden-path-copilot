"""The two real HTTP clients, against a server on this machine."""
import threading
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from copilot.idp import pull_request, status
from copilot.idp.outcome import Refused
from copilot.idp.safe import Secret
from copilot.idp.status import StatusClient


@pytest.fixture
def server(monkeypatch):
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            if "redirect" in self.path:
                self.send_response(302)
                self.send_header("Location", "/stolen")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", "500")  # more than is sent
            self.end_headers()
            self.wfile.write(b"{}")

        do_POST = do_GET

        def log_message(self, *args):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{http.server_port}", hits
    http.shutdown()


@pytest.mark.parametrize("method, body", [("GET", None), ("POST", {})])
def test_github_redirects_are_not_followed(server, monkeypatch, method, body):
    url, hits = server
    monkeypatch.setattr(pull_request, "API", url)
    assert pull_request.http(method, "/redirect", Secret("t"), body, "x")[0] == 302
    assert hits == ["/redirect"]


def test_status_redirects_are_not_followed(server):
    url, hits = server
    assert status.http_get(f"{url}/redirect", Secret("t"))[0] == 302
    assert hits == ["/redirect"]


def test_a_reply_that_is_cut_off_is_a_refusal(server, monkeypatch):
    url, _ = server
    monkeypatch.setattr(pull_request, "API", url)
    with pytest.raises(OSError):
        pull_request.http("GET", "/short", Secret("t"), None, "x")
    with pytest.raises(Refused):
        StatusClient(url, "t").service("team-data", "gcp", "short")


def test_the_local_status_address_never_uses_a_proxy(server, monkeypatch):
    url, hits = server
    monkeypatch.setenv("http_proxy", url)
    with pytest.raises(Refused):
        StatusClient("http://localhost:1", "t").service("team-data", "gcp", "x")
    with pytest.raises(OSError):
        status.http_get("HTTP://localhost:1/x", Secret("t"))
    assert hits == []


@pytest.mark.parametrize("token", ["SECRETTOKEN\nx", "SECRETTOKEN\r", "SECRETTOKEN x", "SECRETTOKEN\u00e9"])
def test_an_unusable_token_is_refused_without_showing_it(token):
    with pytest.raises(Refused) as e:
        StatusClient("https://status.example.invalid", token)
    assert "SECRETTOKEN" not in "".join(traceback.format_exception(e.value))


def test_a_secret_does_not_show_itself():
    secret = Secret("SECRETTOKEN")
    assert "SECRETTOKEN" not in f"{secret} {secret!r} {[secret]}"
    assert not hasattr(secret, "__dict__")
