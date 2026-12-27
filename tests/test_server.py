"""Unit and loopback HTTP integration tests for nix-detour web/server.py."""

from __future__ import annotations

import http.client
import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
if str(WEB_DIR) not in sys.path:
    sys.path.insert(0, str(WEB_DIR))

from server_lib.github import PrStatusCache  # noqa: E402
from server_lib.handler import ServerConfig, make_handler  # noqa: E402
from server_lib.validation import (  # noqa: E402
    display_host,
    hold_add_argv,
    normalize_channel,
    pr_add_argv,
    read_json_dict,
    resolve_file,
    valid_name,
    valid_repo,
)


class ValidationTests(unittest.TestCase):
    def test_valid_name_and_repo_and_channel(self) -> None:
        self.assertTrue(valid_name("llama-cpp"))
        self.assertTrue(valid_name("gnomeExtensions.arcmenu"))
        self.assertFalse(valid_name("-flag"))
        self.assertFalse(valid_name("../etc"))
        self.assertFalse(valid_name(""))

        self.assertTrue(valid_repo("NixOS/nixpkgs"))
        self.assertFalse(valid_repo("NixOS"))
        self.assertFalse(valid_repo("../evil"))

        self.assertEqual(normalize_channel("nixos-unstable"), "nixos-unstable")
        self.assertEqual(
            normalize_channel("github:NixOS/nixpkgs/release-25.05"),
            "release-25.05",
        )
        self.assertIsNone(normalize_channel("github:NixOS/nixpkgs/../secret"))
        self.assertIsNone(normalize_channel(""))

    def test_display_host_formats_ipv4_ipv6_and_unspecified(self) -> None:
        self.assertEqual(display_host("0.0.0.0"), "127.0.0.1")  # noqa: S104
        self.assertEqual(display_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(display_host("::"), "[::1]")
        self.assertEqual(display_host("::1"), "[::1]")
        self.assertEqual(display_host("::ffff:0.0.0.0"), "127.0.0.1")

    def test_hold_add_argv_builds_and_validates(self) -> None:
        argv = hold_add_argv(
            "/bin/nix-detour",
            "hello",
            "fix",
            {
                "from": "current",
                "reason": "CVE fix",
                "untilVersion": "2.12.2",
                "tests": ["hello", "smoke"],
                "patches": ["local.patch", {"url": "https://example.org/a.patch"}],
                "override": "fixes/hello.nix",
            },
            "/var/lib/detour/held-packages.json",
        )
        self.assertEqual(argv[:6], ["/bin/nix-detour", "fix", "add", "--file", "/var/lib/detour/held-packages.json", "--from"])
        self.assertIn("--tests", argv)
        self.assertIn("hello,smoke", argv)
        self.assertEqual(argv[-2:], ["--", "hello"])

        with self.assertRaises(ValueError):
            hold_add_argv("/bin/nix-detour", "-bad", "hold", {}, "/var/lib/detour/h.json")
        with self.assertRaises(ValueError):
            hold_add_argv("/bin/nix-detour", "hello", "hold", {"from": "--evil"}, "/var/lib/detour/h.json")
        with self.assertRaises(ValueError):
            hold_add_argv("/bin/nix-detour", "hello", "hold", {"untilVersion": ">=2.0"}, "/var/lib/detour/h.json")

    def test_pr_add_argv_supports_auto_and_explicit_rev_lookup(self) -> None:
        auto_argv = pr_add_argv("/bin/nix-detour", "", {"pr": 42}, "/var/lib/detour/prs.json")
        self.assertIn("--auto", auto_argv)
        self.assertIn("42", auto_argv)

        sha = "a" * 40
        explicit = pr_add_argv(
            "/bin/nix-detour",
            "foo",
            {"pr": 42, "owner": "alice", "repo": "nixpkgs", "attrs": ["foo"]},
            "/var/lib/detour/prs.json",
            api_get=lambda _ep: {"head": {"sha": sha}},
        )
        self.assertIn("--rev", explicit)
        self.assertIn(sha, explicit)
        self.assertEqual(explicit[-2:], ["--", "foo"])

        with self.assertRaises(ValueError):
            pr_add_argv("/bin/nix-detour", "foo", {"pr": True}, "/var/lib/detour/prs.json")
        with self.assertRaises(ValueError):
            pr_add_argv(
                "/bin/nix-detour",
                "foo",
                {"pr": 42, "owner": "alice", "repo": "nixpkgs", "attrs": []},
                "/var/lib/detour/prs.json",
            )

    def test_resolve_file_and_read_json_dict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sub = root / "sub"
            sub.mkdir()
            root_holds = root / "held-packages.json"
            root_holds.write_text('{"hello": {"from": "stable"}}\n', encoding="utf-8")

            path, discovered = resolve_file("", "held-packages.json", git_root=str(root), cwd=str(sub))
            self.assertEqual(path, str(root_holds))
            self.assertTrue(discovered)

            data, err = read_json_dict(path)
            self.assertIsNone(err)
            self.assertIn("hello", data)

            bad = root / "bad.json"
            bad.write_text("[]", encoding="utf-8")
            data, err = read_json_dict(str(bad))
            self.assertEqual(data, {})
            self.assertIn("JSON object", err or "")


class PrStatusCacheTests(unittest.TestCase):
    def test_state_machine_and_ttl_caching(self) -> None:
        calls: list[str] = []
        now = [1000.0]

        def fake_api(endpoint: str) -> dict | None:
            calls.append(endpoint)
            if endpoint.endswith("/pulls/10"):
                return {
                    "state": "closed",
                    "merged": True,
                    "draft": False,
                    "merge_commit_sha": "abcdef1234567",
                    "title": "Update foo",
                    "html_url": "https://github.com/NixOS/nixpkgs/pull/10",
                }
            if "compare/nixos-unstable...abcdef1234567" in endpoint:
                return {"status": "behind"}
            if endpoint.endswith("/pulls/11"):
                return {"state": "open", "merged": False, "draft": True}
            return None

        cache = PrStatusCache(ttl=60, api_get=fake_api, clock=lambda: now[0])
        res = cache.fetch_pr_status(10)
        self.assertEqual(res["status"], "in-channel")
        self.assertTrue(res["inChannel"])
        self.assertEqual(len(calls), 2)

        # Cached hit within TTL makes zero additional API calls.
        res2 = cache.fetch_pr_status(10)
        self.assertEqual(res2, res)
        self.assertEqual(len(calls), 2)

        draft = cache.fetch_pr_status(11)
        self.assertEqual(draft["status"], "draft")

        missing = cache.fetch_pr_status(99)
        self.assertEqual(missing["status"], "unknown")
        self.assertEqual(len(cache.snapshot()), 3)

        # Advance past TTL -> snapshot expires.
        now[0] += 120.0
        self.assertEqual(cache.snapshot(), {})


class LoopbackHandlerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.static_dir = root / "static"
        self.data_dir = root / "data"
        self.static_dir.mkdir()
        self.data_dir.mkdir()
        (self.static_dir / "index.html").write_text("<!doctype html><title>detour</title>", encoding="utf-8")
        (self.data_dir / "held-packages.json").write_text(
            json.dumps({"hello": {"from": "stable"}}),
            encoding="utf-8",
        )
        (self.data_dir / "nixpkgs-prs.json").write_text("{bad json", encoding="utf-8")

        self.cli_stub = root / "nix-detour-stub"
        self.cli_stub.write_text("#!/bin/sh\necho ok:$*\n", encoding="utf-8")
        os.chmod(self.cli_stub, 0o700)

        cfg = ServerConfig(
            static_dir=str(self.static_dir),
            data_dir=str(self.data_dir),
            cli=str(self.cli_stub),
            allowed_hosts=("detour.home.arpa",),
        )
        cache = PrStatusCache(
            api_get=lambda ep: {"state": "open", "merged": False, "draft": False, "title": "PR"}
            if "/pulls/42" in ep
            else None
        )
        handler = make_handler(cfg, cache)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self._tmp.cleanup()

    def _req(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, http.client.HTTPMessage, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, resp.headers, resp.read()
        finally:
            conn.close()

    def test_host_rebinding_and_csrf_guards(self) -> None:
        status, _, _ = self._req("GET", "/api/data", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)

        # Allowed reverse-proxy host succeeds.
        status, _, _ = self._req("GET", "/api/data", headers={"Host": "detour.home.arpa"})
        self.assertEqual(status, 200)

        # Cross-origin POST is rejected.
        status, _, _ = self._req(
            "POST",
            "/api/release",
            body=b'{"name":"hello","kind":"hold"}',
            headers={
                "Host": f"127.0.0.1:{self.port}",
                "Origin": "https://evil.example",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 403)

        # Non-JSON Content-Type is rejected.
        status, _, _ = self._req(
            "POST",
            "/api/release",
            body=b'{"name":"hello","kind":"hold"}',
            headers={
                "Host": f"127.0.0.1:{self.port}",
                "Content-Type": "text/plain",
            },
        )
        self.assertEqual(status, 403)

    def test_api_data_pr_status_and_release_flow(self) -> None:
        status, headers, raw = self._req("GET", "/api/data")
        self.assertEqual(status, 200)
        self.assertIn("no-store", headers.get("Cache-Control", ""))
        payload = json.loads(raw)
        self.assertIn("hello", payload["holds"])
        self.assertIn("prs", payload["errors"])

        # Bad PR query -> 400
        status, _, _ = self._req("GET", "/api/pr-status?pr=abc")
        self.assertEqual(status, 400)

        # Valid PR query -> 200
        status, _, raw = self._req("GET", "/api/pr-status?pr=42")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["status"], "open")

        # Valid POST /api/release via reverse proxy HTTPS origin -> 200
        status, _, raw = self._req(
            "POST",
            "/api/release",
            body=b'{"name":"hello","kind":"hold"}',
            headers={
                "Host": "detour.home.arpa",
                "Origin": "https://detour.home.arpa",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["ok"])


if __name__ == "__main__":
    unittest.main()
