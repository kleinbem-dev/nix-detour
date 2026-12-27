"""GitHub PR status probing and TTL cache."""

from __future__ import annotations

import http.client
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable

from .validation import normalize_channel

MAX_CACHE_ENTRIES = 256
CACHE_TTL = 60

log = logging.getLogger("nix-detour")


def github_api_get(endpoint: str, *, gh_bin: str | None = None) -> dict | None:
    resolved_gh = gh_bin if gh_bin is not None else shutil.which("gh")
    if resolved_gh:
        try:
            res = subprocess.run(
                [resolved_gh, "api", endpoint],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                parsed = json.loads(res.stdout)
                if isinstance(parsed, dict):
                    return parsed
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
            log.debug("gh api failed for %s: %s", endpoint, e)

    try:
        req = urllib.request.Request(
            f"https://api.github.com/{endpoint}",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "nix-detour"},
        )
        token = os.environ.get("GITHUB_TOKEN")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        # Fixed https://api.github.com origin; endpoint components are validated by callers.
        with urllib.request.urlopen(req, timeout=5) as response:  # noqa: S310
            parsed = json.loads(response.read().decode("utf-8"))
            if isinstance(parsed, dict):
                return parsed
    except (
        OSError,
        http.client.HTTPException,
        urllib.error.URLError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ) as e:
        log.debug("GitHub API request failed for %s: %s", endpoint, e)
    return None


class PrStatusCache:
    def __init__(
        self,
        *,
        ttl: float = CACHE_TTL,
        max_entries: int = MAX_CACHE_ENTRIES,
        api_get: Callable[[str], dict | None] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.ttl = ttl
        self.max_entries = max_entries
        self._api_get = api_get or github_api_get
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, dict]] = {}

    def put(self, key: str, ts: float, value: dict) -> None:
        if self.max_entries <= 0:
            return
        with self._lock:
            if len(self._entries) >= self.max_entries and key not in self._entries:
                for k in [k for k, (t, _) in self._entries.items() if ts - t >= self.ttl]:
                    del self._entries[k]
                if len(self._entries) >= self.max_entries:
                    del self._entries[min(self._entries, key=lambda k: self._entries[k][0])]
            self._entries[key] = (ts, value)

    def snapshot(self) -> dict[str, dict]:
        now = self._clock()
        with self._lock:
            return {k: v[1] for k, v in self._entries.items() if now - v[0] < self.ttl}

    def fetch_pr_status(
        self,
        pr_number: int,
        upstream: str = "NixOS/nixpkgs",
        channel: str = "nixos-unstable",
    ) -> dict:
        norm_channel = normalize_channel(channel) or "nixos-unstable"
        cache_key = f"{upstream}:{pr_number}:{norm_channel}"
        now = self._clock()
        with self._lock:
            cached = self._entries.get(cache_key)
            if cached and now - cached[0] < self.ttl:
                return cached[1]

        default_url = f"https://github.com/{upstream}/pull/{pr_number}"
        pr_data = self._api_get(f"repos/{upstream}/pulls/{pr_number}")
        if not pr_data:
            result = {
                "pr": pr_number,
                "status": "unknown",
                "state": "unknown",
                "draft": False,
                "merged": False,
                "inChannel": False,
                "details": "GitHub API unavailable",
                "title": "",
                "url": default_url,
                "channel": norm_channel,
            }
            self.put(cache_key, now, result)
            return result

        state = str(pr_data.get("state") or "unknown")
        draft = bool(pr_data.get("draft", False))
        merged = bool(pr_data.get("merged", False))
        merge_commit = pr_data.get("merge_commit_sha")
        title = str(pr_data.get("title") or "")
        html_url = str(pr_data.get("html_url") or default_url)

        in_channel = False
        if merged:
            comp_status = None
            if isinstance(merge_commit, str) and re.fullmatch(r"[0-9a-f]{7,40}", merge_commit):
                comp = self._api_get(f"repos/{upstream}/compare/{norm_channel}...{merge_commit}")
                comp_status = comp.get("status") if comp else None
            if comp_status in ("behind", "identical"):
                status, in_channel, details = (
                    "in-channel",
                    True,
                    f"landed in {norm_channel} (ready to release)",
                )
            else:
                status, details = "merged", f"merged upstream (waiting for {norm_channel})"
        elif draft:
            status, details = "draft", "draft PR"
        elif state == "closed":
            status, details = "closed", "closed without merge"
        else:
            status, details = "open", "open upstream"

        result = {
            "pr": pr_number,
            "status": status,
            "state": state,
            "draft": draft,
            "merged": merged,
            "inChannel": in_channel,
            "details": details,
            "title": title,
            "url": html_url,
            "channel": norm_channel,
        }
        self.put(cache_key, now, result)
        return result
