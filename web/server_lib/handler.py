"""HTTP request handler factory for the nix-detour local web dashboard."""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import threading
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field

from .github import PrStatusCache, github_api_get
from .validation import (
    hold_add_argv,
    normalize_channel,
    pr_add_argv,
    read_json_dict,
    resolve_file,
    valid_name,
    valid_repo,
)

MAX_BODY_BYTES = 1_048_576


@dataclass(frozen=True)
class ServerConfig:
    static_dir: str
    data_dir: str = ""
    holds: str = ""
    prs: str = ""
    cli: str | None = None
    allowed_hosts: tuple[str, ...] = field(default_factory=tuple)
    git_root: str | None = None


def make_handler(
    config: ServerConfig,
    cache: PrStatusCache | None = None,
    *,
    api_get: Callable[[str], dict | None] | None = None,
) -> type[http.server.SimpleHTTPRequestHandler]:
    pr_cache = cache or PrStatusCache(api_get=api_get or github_api_get)
    lookup_api = api_get or github_api_get
    file_lock = threading.Lock()
    cli_lock = threading.Lock()

    class DetourHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=config.static_dir, **kwargs)

        def end_headers(self):
            if hasattr(self, "path"):
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path in ("", "/", "/index.html") or parsed.path.startswith("/api/"):
                    self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
                    self.send_header("Pragma", "no-cache")
                    self.send_header("Expires", "0")
            super().end_headers()

        def _forbidden(self, post: bool) -> bool:
            allowed = {h.lower() for h in config.allowed_hosts}
            port = self.server.server_port
            names = {"127.0.0.1", "localhost", "[::1]"}
            local = {f"{n}:{port}" for n in names} | (names if port == 80 else set())
            hosts = local | allowed
            if self.headers.get("Host", "").lower() not in hosts:
                return True
            if not post:
                return False
            origins = {f"http://{h}" for h in hosts} | {f"https://{h}" for h in allowed}
            origin = self.headers.get("Origin")
            if origin and origin.lower() not in origins:
                return True
            return (
                self.headers.get("Content-Type", "").split(";")[0].strip().lower()
                != "application/json"
            )

        def _send_empty(self, status: int) -> None:
            self.send_response(status)
            self.end_headers()

        def _send_json(self, status: int, obj: object, send_body: bool = True) -> None:
            data = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if send_body:
                self.wfile.write(data)

        def _run_cli(self, argv: list[str], target: str, timeout: int) -> None:
            try:
                with cli_lock:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    res = subprocess.run(
                        argv,
                        cwd=os.path.dirname(target),
                        capture_output=True,
                        text=True,
                        timeout=timeout,
                        check=False,
                    )
            except subprocess.TimeoutExpired:
                self._send_json(500, {"ok": False, "error": "nix-detour timed out"})
                return
            except OSError as e:
                self._send_json(500, {"ok": False, "error": f"could not update {target}: {e}"})
                return
            if res.returncode != 0:
                self._send_json(
                    400,
                    {
                        "ok": False,
                        "error": res.stderr.strip() or f"nix-detour exited with {res.returncode}",
                    },
                )
                return
            self._send_json(200, {"ok": True, "message": res.stdout.strip()})

        def _handle_api_get(self, send_body: bool = True) -> bool:
            parsed_url = urllib.parse.urlparse(self.path)
            if parsed_url.path == "/api/data":
                holds_file, holds_disc = resolve_file(
                    config.holds,
                    "held-packages.json",
                    data_dir=config.data_dir,
                    git_root=config.git_root,
                )
                prs_file, prs_disc = resolve_file(
                    config.prs,
                    "nixpkgs-prs.json",
                    data_dir=config.data_dir,
                    git_root=config.git_root,
                )
                with file_lock:
                    holds, holds_err = read_json_dict(holds_file)
                    prs, prs_err = read_json_dict(prs_file)
                errors = {k: v for k, v in (("holds", holds_err), ("prs", prs_err)) if v}
                source_info = {
                    "holdsFile": holds_file if os.path.exists(holds_file) else None,
                    "prsFile": prs_file if os.path.exists(prs_file) else None,
                    "dataDir": os.path.dirname(holds_file),
                    "holdsDiscovered": holds_disc,
                    "prsDiscovered": prs_disc,
                }
                self._send_json(
                    200,
                    {"holds": holds, "prs": prs, "source": source_info, "errors": errors},
                    send_body=send_body,
                )
                return True

            if parsed_url.path == "/api/pr-status":
                qs = urllib.parse.parse_qs(parsed_url.query)
                pr_val = qs.get("pr", [""])[0]
                upstream = qs.get("upstream", ["NixOS/nixpkgs"])[0]
                norm_channel = normalize_channel(qs.get("channel", ["nixos-unstable"])[0])
                if (
                    not (pr_val.isascii() and pr_val.isdigit())
                    or int(pr_val) <= 0
                    or not valid_repo(upstream)
                    or not norm_channel
                ):
                    self._send_json(
                        400,
                        {"error": "invalid pr, upstream, or channel parameter"},
                        send_body=send_body,
                    )
                    return True
                self._send_json(
                    200,
                    pr_cache.fetch_pr_status(int(pr_val), upstream, norm_channel),
                    send_body=send_body,
                )
                return True

            if parsed_url.path == "/api/pr-statuses":
                self._send_json(200, pr_cache.snapshot(), send_body=send_body)
                return True
            return False

        def do_GET(self):
            if self._forbidden(post=False):
                return self._send_empty(403)
            if not self._handle_api_get(send_body=True):
                super().do_GET()

        def do_HEAD(self):
            if self._forbidden(post=False):
                return self._send_empty(403)
            if not self._handle_api_get(send_body=False):
                super().do_HEAD()

        def do_POST(self):
            if self._forbidden(post=True):
                return self._send_empty(403)
            if self.path not in ("/api/detour", "/api/release"):
                return self._send_empty(404)

            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if length < 0:
                self._send_json(400, {"ok": False, "error": "invalid Content-Length"})
                return
            if length > MAX_BODY_BYTES:
                self._send_json(413, {"ok": False, "error": "request body too large"})
                return

            body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": "invalid JSON body"})
                return
            if not isinstance(payload, dict):
                self._send_json(400, {"ok": False, "error": "JSON body must be an object"})
                return
            if not config.cli:
                self._send_json(
                    501,
                    {"ok": False, "error": "nix-detour CLI unavailable; run `nix-detour web`"},
                )
                return

            if self.path == "/api/detour":
                raw_name = payload.get("name")
                name = "" if raw_name is None else raw_name
                kind = payload.get("kind")
                entry = payload.get("entry")
                if (
                    kind not in ("hold", "fix", "pr")
                    or not isinstance(name, str)
                    or not isinstance(entry, dict)
                ):
                    self._send_json(400, {"ok": False, "error": "invalid detour payload"})
                    return
                if kind != "pr" and not name:
                    self._send_json(400, {"ok": False, "error": "name is required"})
                    return
                target, _ = resolve_file(
                    config.prs if kind == "pr" else config.holds,
                    "nixpkgs-prs.json" if kind == "pr" else "held-packages.json",
                    data_dir=config.data_dir,
                    git_root=config.git_root,
                )
                try:
                    argv = (
                        pr_add_argv(config.cli, name, entry, target, api_get=lookup_api)
                        if kind == "pr"
                        else hold_add_argv(config.cli, name, kind, entry, target)
                    )
                except ValueError as e:
                    self._send_json(400, {"ok": False, "error": str(e)})
                    return
                self._run_cli(argv, target, timeout=900)
                return

            name, kind = payload.get("name"), payload.get("kind")
            if not valid_name(name):
                self._send_json(400, {"ok": False, "error": "invalid package name"})
                return
            if kind == "pr":
                target, _ = resolve_file(
                    config.prs,
                    "nixpkgs-prs.json",
                    data_dir=config.data_dir,
                    git_root=config.git_root,
                )
                argv = [config.cli, "pr", "remove", "--file", target, "--", name]
            elif kind in ("hold", "fix"):
                target, _ = resolve_file(
                    config.holds,
                    "held-packages.json",
                    data_dir=config.data_dir,
                    git_root=config.git_root,
                )
                argv = [config.cli, "hold", "remove", "--file", target, "--", name]
            else:
                self._send_json(400, {"ok": False, "error": "kind must be hold, fix, or pr"})
                return
            self._run_cli(argv, target, timeout=30)

    return DetourHandler
