import http.client
import io
import json
import socket
import ssl
import threading
import unittest
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from repo_maintainer.github_connection import GitHubConnection, NoRedirect
from repo_maintainer.models import SafetyError


class GitHubReadRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.github = GitHubConnection()
        self.github.credential = Mock(return_value="synthetic-local-only")
        self.url = "https://github.com/example/project"
        self.sha = "a" * 40

    def test_branch_read_recovers_once_after_actual_loopback_disconnect(self):
        seen = []
        body = json.dumps({"commit": {"sha": self.sha}}).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("Authorization")))
                if len(seen) == 1:
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            port = server.server_port
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            direct = build_opener(ProxyHandler({}), NoRedirect())

            def local_only(request, *, timeout):
                self.assertTrue(request.full_url.startswith("https://api.github.com/"))
                forwarded = Request(f"http://127.0.0.1:{port}" + request.selector,
                                    headers=dict(request.header_items()), method=request.get_method())
                return direct.open(forwarded, timeout=timeout)

            try:
                with patch("repo_maintainer.github_connection.build_opener") as builder:
                    builder.return_value.open.side_effect = local_only
                    self.assertEqual(self.github.branch_head(self.url, "fix/one"), self.sha)
            finally:
                server.shutdown()
                thread.join(3)
        self.assertEqual(seen, [("/repos/example/project/branches/fix%2Fone", "Bearer synthetic-local-only")] * 2)
        self.github.credential.assert_called_once()

    def test_immediate_connection_failures_share_remaining_time_and_only_retry_once(self):
        with patch("repo_maintainer.github_connection.build_opener") as builder, \
             patch("repo_maintainer.github_connection.time.monotonic") as clock:
            tick = [4.0]
            clock.side_effect = lambda: tick[0]
            budgets = []

            def reset(request, *, timeout):
                budgets.append(timeout)
                tick[0] += 7
                raise URLError(ConnectionResetError("private-error"))

            builder.return_value.open.side_effect = reset
            with self.assertRaisesRegex(SafetyError, "连接") as caught:
                self.github.workflow_runs(self.url, "main", self.sha)
            self.assertNotIn("private-error", str(caught.exception))
            self.assertEqual(budgets, [20, 13])
        self.github.credential.assert_called_once()

    def test_fully_timed_out_first_get_can_recover_on_second_live_loopback_connection(self):
        seen = []
        release = threading.Event()
        body = json.dumps({"commit": {"sha": self.sha}}).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                if len(seen) == 1:
                    release.wait(4)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            port = server.server_port
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            direct = build_opener(ProxyHandler({}), NoRedirect())

            def local(request, *, timeout):
                forwarded = Request(f"http://127.0.0.1:{port}" + request.selector,
                                    headers=dict(request.header_items()), method=request.get_method())
                return direct.open(forwarded, timeout=timeout)

            try:
                with patch("repo_maintainer.github_connection.API_TIMEOUT", 0.5), \
                     patch("repo_maintainer.github_connection.build_opener") as builder:
                    builder.return_value.open.side_effect = local
                    self.assertEqual(self.github.branch_head(self.url, "fix/one"), self.sha)
            finally:
                release.set()
                server.shutdown()
                thread.join(3)
        self.assertEqual(seen, ["/repos/example/project/branches/fix%2Fone"] * 2)
        self.github.credential.assert_called_once()

    def test_expired_budget_or_slow_credential_prevents_another_http_request(self):
        for during_credential in (False, True):
            with self.subTest(during_credential=during_credential), \
                 patch("repo_maintainer.github_connection.build_opener") as builder, \
                 patch("repo_maintainer.github_connection.time.monotonic") as clock:
                tick = [5.0]
                clock.side_effect = lambda: tick[0]

                def credential(**_):
                    if during_credential:
                        tick[0] += 21
                    return "synthetic"

                def timeout(*_, **__):
                    tick[0] += 31
                    raise URLError(TimeoutError("private-timeout"))

                self.github.credential.side_effect = credential
                builder.return_value.open.side_effect = timeout
                with self.assertRaisesRegex(SafetyError, "超时"):
                    self.github.account()
                self.assertEqual(builder.return_value.open.call_count, 0 if during_credential else 1)

    def test_slow_response_body_cannot_refresh_the_deadline(self):
        tick = [0.0]

        class StreamingResponse(http.client.HTTPResponse):
            def __init__(self):
                self.fp = None
                self.length = None
                self.chunks = 0

            def read1(self, _size):
                self.chunks += 1
                tick[0] += 8
                return b" "

            def close(self):
                pass

        response = StreamingResponse()
        with patch("repo_maintainer.github_connection.build_opener") as builder, \
             patch("repo_maintainer.github_connection.time.monotonic", side_effect=lambda: tick[0]):
            builder.return_value.open.return_value = response
            with self.assertRaisesRegex(SafetyError, "第 2 次，读取响应体"):
                self.github.account()
            self.assertEqual(response.chunks, 4)
            self.assertEqual(builder.return_value.open.call_count, 2)

    def test_timeout_retry_shares_one_absolute_limit_labels_both_guard_endpoints_and_hides_names(self):
        for operation, call in [
                ("分支 HEAD", lambda: self.github.branch_head("https://github.com/private/repo", "secret")),
                ("工作流运行列表", lambda: self.github.workflow_runs("https://github.com/private/repo", "secret", self.sha))]:
            with self.subTest(operation=operation), patch("repo_maintainer.github_connection.build_opener") as builder, \
                    patch("repo_maintainer.github_connection.time.monotonic") as clock:
                tick, windows = [0.0], []
                clock.side_effect = lambda: tick[0]

                def timeout(_request, *, timeout):
                    windows.append(timeout)
                    tick[0] += timeout
                    raise TimeoutError("private failure")

                builder.return_value.open.side_effect = timeout
                with self.assertRaisesRegex(SafetyError, operation + "，第 2 次，连接或等待响应头") as caught:
                    call()
                self.assertEqual(windows, [20, 10])
                self.assertEqual(tick[0], 30)
                for private in ("private", "secret", self.sha):
                    self.assertNotIn(private, str(caught.exception))

    def test_each_guard_reads_again_and_changed_head_after_timeout_rejects_authorization(self):
        from repo_maintainer.maintenance_monitor import MaintenanceMonitor
        monitor = object.__new__(MaintenanceMonitor)
        monitor.records = {"id": {"enabled": True, "spec": {"github_url": self.url, "branch": "main"}}}
        monitor.hub = SimpleNamespace(github=self.github)
        response = lambda sha: io.BytesIO(json.dumps({"commit": {"sha": sha}}).encode())
        with patch("repo_maintainer.github_connection.build_opener") as builder:
            builder.return_value.open.side_effect = [response(self.sha), TimeoutError(), response("b" * 40)]
            monitor.guard("id", self.sha)
            with self.assertRaisesRegex(SafetyError, "分支有新提交"):
                monitor.guard("id", self.sha)
            self.assertEqual(builder.return_value.open.call_count, 3)
            self.assertEqual(self.github.credential.call_count, 2)

    def test_early_eof_at_body_read_with_time_remaining_reissues_only_the_read(self):
        class Interrupted(io.BytesIO):
            def read(self, _size):
                raise http.client.IncompleteRead(b"private-partial")

        with patch("repo_maintainer.github_connection.build_opener") as builder:
            first = Interrupted()
            builder.return_value.open.side_effect = [first, io.BytesIO(b'{"workflow_runs":[]}')]
            self.assertEqual(self.github.workflow_runs(self.url, "main", self.sha), [])
            calls = builder.return_value.open.call_args_list
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0].args[0].full_url, calls[1].args[0].full_url)
            self.assertIsNot(calls[0].args[0], calls[1].args[0])
            self.assertTrue(first.closed)

    def test_http_failures_and_permanent_transport_or_content_errors_are_not_retried(self):
        cases = []
        for code, fields, category in [(401, {}, "授权"), (403, {}, "权限"), (429, {}, "限流"),
                                       (403, {"X-RateLimit-Remaining": "0"}, "限流"),
                                       (403, {"Retry-After": "30"}, "限流"), (502, {}, "502")]:
            headers = Message()
            for key, value in fields.items():
                headers[key] = value
            cases.append((HTTPError("private-url", code, "private-error", headers, io.BytesIO()), category))
        cases.extend([(URLError(ssl.SSLCertVerificationError("private-cert")), "连接"),
                      (URLError(socket.gaierror(socket.EAI_NONAME, "private-name")), "连接"),
                      (io.BytesIO(b"private-invalid-json"), "JSON"),
                      (io.BytesIO(b"x" * (512 * 1024 + 1)), "上限")])
        for first, message in cases:
            with self.subTest(message=message, first=type(first).__name__), \
                 patch("repo_maintainer.github_connection.build_opener") as builder:
                builder.return_value.open.side_effect = [first, io.BytesIO(b'{"login":"example"}')]
                with self.assertRaisesRegex(SafetyError, message) as caught:
                    self.github.account()
                self.assertNotIn("private", str(caught.exception))
                self.assertEqual(builder.return_value.open.call_count, 1)

    def test_writes_and_explicit_or_implicit_non_get_requests_are_never_replayed(self):
        for method, payload in [(None, {"draft": True}), ("PATCH", {"state": "closed"}), ("POST", None),
                                ("GET", {"unexpected": True})]:
            with self.subTest(method=method, has_body=payload is not None), \
                 patch("repo_maintainer.github_connection.build_opener") as builder:
                builder.return_value.open.side_effect = http.client.RemoteDisconnected("private-write")
                with self.assertRaises(SafetyError) as caught:
                    self.github._request("/synthetic", method=method, payload=payload)
                self.assertNotIn("private-write", str(caught.exception))
                self.assertEqual(builder.return_value.open.call_count, 1)
