#!/usr/bin/env python3
"""Entrypoint for the nix-detour local web dashboard HTTP server."""

from __future__ import annotations

import argparse
import http.server
import logging
import os
import shutil
import socket
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from server_lib.github import (  # noqa: E402
    CACHE_TTL,
    MAX_CACHE_ENTRIES,
    PrStatusCache,
    github_api_get,
)
from server_lib.handler import MAX_BODY_BYTES, ServerConfig, make_handler  # noqa: E402
from server_lib.validation import (  # noqa: E402
    RE_CHANNEL,
    RE_NAME,
    RE_REPO,
    display_host,
    hold_add_argv,
    normalize_channel,
    pr_add_argv,
    read_json_dict,
    resolve_file,
    valid_name,
    valid_repo,
)

_display_host = display_host

__all__ = [
    "CACHE_TTL",
    "MAX_BODY_BYTES",
    "MAX_CACHE_ENTRIES",
    "RE_CHANNEL",
    "RE_NAME",
    "RE_REPO",
    "PrStatusCache",
    "ServerConfig",
    "build_parser",
    "detect_git_root",
    "display_host",
    "github_api_get",
    "hold_add_argv",
    "main",
    "make_handler",
    "normalize_channel",
    "pr_add_argv",
    "read_json_dict",
    "resolve_cli",
    "resolve_file",
    "valid_name",
    "valid_repo",
]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nix-detour web",
        description="nix-detour web dashboard server",
    )
    parser.add_argument("port_pos", nargs="?", type=str, help="Optional port (positional)")
    parser.add_argument("static_dir_pos", nargs="?", type=str, help="Optional static dir (positional)")
    parser.add_argument("--port", "-p", type=int, default=8080, help="Port to listen on (default: 8080)")
    parser.add_argument("--static-dir", type=str, default="", help="Directory with built web static assets")
    parser.add_argument(
        "--data-dir",
        type=str,
        default="",
        help="Directory containing held-packages.json and nixpkgs-prs.json",
    )
    parser.add_argument("--holds", type=str, default="", help="Path to held-packages.json")
    parser.add_argument("--prs", type=str, default="", help="Path to nixpkgs-prs.json")
    parser.add_argument("--cli", type=str, default="", help="Path to nix-detour CLI (default: from PATH)")
    parser.add_argument("--bind", type=str, default="127.0.0.1", help="Address to listen on (default: 127.0.0.1)")
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        metavar="HOST",
        help="Extra Host header to accept, such as the name a reverse proxy serves the dashboard at (repeatable)",
    )
    return parser


def resolve_cli(explicit: str) -> str | None:
    if not explicit:
        return shutil.which("nix-detour")
    if os.path.sep in explicit or explicit.startswith("."):
        return os.path.abspath(explicit)
    return shutil.which(explicit) or os.path.abspath(explicit)


def detect_git_root() -> str | None:
    git_bin = shutil.which("git")
    if not git_bin:
        return None
    try:
        res = subprocess.run(
            [git_bin, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return os.path.abspath(res.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def main(argv: list[str] | None = None) -> int:
    args, _ = build_parser().parse_known_args(argv)
    port = (
        int(args.port_pos)
        if args.port_pos and args.port_pos.isascii() and args.port_pos.isdigit()
        else args.port
    )
    static_dir = args.static_dir_pos or args.static_dir or os.path.join(_HERE, "build")
    config = ServerConfig(
        static_dir=static_dir,
        data_dir=args.data_dir,
        holds=args.holds,
        prs=args.prs,
        cli=resolve_cli(args.cli),
        allowed_hosts=tuple(args.allowed_host),
        git_root=detect_git_root(),
    )

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    class _Server(http.server.ThreadingHTTPServer):
        address_family = socket.AF_INET6 if ":" in args.bind else socket.AF_INET

    handler_cls = make_handler(config)
    server = _Server((args.bind, port), handler_cls)
    host = display_host(args.bind)
    print(f"Serving nix-detour dashboard at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
