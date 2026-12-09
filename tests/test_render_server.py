"""Browser tests that need a real HTTP server as an independent witness.

Why a server: a test that only looks at the page can be fooled. The first
version of the sandbox test checked that a fetch() to example.com failed. It
also failed WITHOUT the sandbox, because the browser's own cross-origin rules
blocked it (found by fault injection). Here the server's request log is the
oracle: if the sandbox lets a request through, the server sees it.
"""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.sync_api import sync_playwright

from ui_sentinel.render import RenderOptions, render_page

pytestmark = pytest.mark.browser


class RecordingServer:
    """Serves a few fixed pages on 127.0.0.1 and records every request it receives."""

    def __init__(self, pages: dict[str, str]):
        self.pages = pages
        self.requests: list[tuple[str, str, str]] = []  # (method, path, Host header)
        server = self

        class Handler(BaseHTTPRequestHandler):
            def _record_and_reply(self):
                server.requests.append((self.command, self.path, self.headers.get("Host", "")))
                body = server.pages.get(self.path, "").encode("utf-8")
                self.send_response(200 if self.path in server.pages else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = _record_and_reply
            do_POST = _record_and_reply

            def log_message(self, *args):  # keep test output quiet
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        launched = playwright.chromium.launch()
        yield launched
        launched.close()


def test_sandbox_blocks_third_party_hosts_and_non_get_requests(browser, tmp_path):
    # "localhost" plays the third party: same server, different host name, NOT in the allowlist below.
    page = """<!DOCTYPE html><html><body><p>page</p><script>
      fetch("/allowed-get");                                        // same host, GET: must arrive
      fetch("http://localhost:PORT/third-party").catch(() => {});   // other host: must be blocked
      fetch("/submit", {method: "POST", body: "order=1"}).catch(() => {});  // POST: must be blocked
    </script></body></html>"""
    with RecordingServer({}) as server:
        server.pages["/page.html"] = page.replace("PORT", str(server.port))
        server.pages["/allowed-get"] = "ok"
        render_page(browser, f"http://127.0.0.1:{server.port}/page.html", "desktop", tmp_path / "shot.png",
                    RenderOptions(allowed_hosts=("127.0.0.1",)))
        received = list(server.requests)

    paths = [(method, path) for method, path, _ in received]
    # Positive control: the server and the logging work, so "not received" below means something.
    assert ("GET", "/page.html") in paths
    assert ("GET", "/allowed-get") in paths
    # The sandbox's job.
    assert not any(path == "/third-party" for _, path in paths), received
    assert not any(method == "POST" for method, _ in paths), received


def test_argos_waits_for_aria_busy_content_before_capture(browser, tmp_path):
    # Content arrives 1.5 s after load and is marked aria-busy until then.
    # Playwright's networkidle (500 ms of no network) returns before that;
    # only Argos's waitForAriaBusy makes the render wait. Without Argos the
    # snapshot says "Loading...".
    page = """<!DOCTYPE html><html><body>
      <div data-testid="panel" aria-busy="true">Loading...</div>
      <script>
        setTimeout(() => {
          const panel = document.querySelector('[data-testid="panel"]');
          panel.textContent = "Loaded";
          panel.setAttribute("aria-busy", "false");
        }, 1500);
      </script></body></html>"""
    with RecordingServer({"/page.html": page}) as server:
        result = render_page(browser, f"http://127.0.0.1:{server.port}/page.html", "desktop", tmp_path / "shot.png")
    [panel] = [e for e in result.elements if e.key == "testid=panel"]
    assert panel.own_text == "Loaded"
