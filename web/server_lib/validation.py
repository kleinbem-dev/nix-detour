"""Pure validation, path resolution, JSON reading, and CLI argv builders."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
from collections.abc import Callable

RE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_+.-]*$")
RE_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
RE_CHANNEL = re.compile(r"^[A-Za-z0-9_./-]+$")

log = logging.getLogger("nix-detour")


def valid_name(val: object) -> bool:
    return isinstance(val, str) and bool(RE_NAME.fullmatch(val))


def valid_repo(val: object) -> bool:
    return isinstance(val, str) and bool(RE_REPO.fullmatch(val)) and ".." not in val.split("/")


def normalize_channel(val: object) -> str | None:
    if not isinstance(val, str) or not val:
        return None
    branch = val
    if val.startswith("github:"):
        parts = val[7:].split("/", 2)
        if len(parts) != 3 or not valid_repo(f"{parts[0]}/{parts[1]}"):
            return None
        branch = parts[2]
    return branch if RE_CHANNEL.fullmatch(branch) and ".." not in branch else None


def resolve_file(
    explicit_path: str,
    filename: str,
    *,
    data_dir: str = "",
    git_root: str | None = None,
    cwd: str | None = None,
) -> tuple[str, bool]:
    if explicit_path:
        return os.path.abspath(explicit_path), False
    if data_dir:
        return os.path.abspath(os.path.join(data_dir, filename)), False
    base = os.path.abspath(cwd or os.getcwd())
    cwd_candidate = os.path.join(base, filename)
    if os.path.exists(cwd_candidate):
        return cwd_candidate, False
    if git_root and git_root != base:
        root_candidate = os.path.join(git_root, filename)
        if os.path.exists(root_candidate):
            return root_candidate, True
    return cwd_candidate, False


def read_json_dict(path: str) -> tuple[dict, str | None]:
    if not os.path.exists(path):
        return {}, None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return (
            (data, None)
            if isinstance(data, dict)
            else ({}, f"{os.path.basename(path)} must contain a JSON object")
        )
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        log.warning("could not read %s: %s", path, e)
        return {}, f"{os.path.basename(path)}: {e}"


def display_host(bind: str) -> str:
    try:
        addr = ipaddress.ip_address(bind)
    except ValueError:
        return f"[{bind}]" if ":" in bind else (bind or "127.0.0.1")
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None and addr.ipv4_mapped.is_unspecified:
            return "127.0.0.1"
        return "[::1]" if addr.is_unspecified else f"[{bind}]"
    return "127.0.0.1" if addr.is_unspecified else bind


def hold_add_argv(cli: str, name: str, kind: str, entry: dict, target: str) -> list[str]:
    if not valid_name(name):
        raise ValueError(f"invalid package name {name!r}")
    default_from = "current" if kind == "fix" else "previous"
    src = entry.get("from", default_from)
    if isinstance(src, dict):
        src = src.get("rev", "")
    if not isinstance(src, str) or not src or src.startswith("-"):
        raise ValueError("from must be stable, current, previous, or a nixpkgs revision")

    until_ver = entry.get("untilVersion")
    if until_ver is not None and (
        not isinstance(until_ver, str) or until_ver.lstrip().startswith(("<", ">", "="))
    ):
        raise ValueError("untilVersion must be a bare version string (e.g. 2.31.0)")

    argv = [cli, "fix" if kind == "fix" else "hold", "add", "--file", target, "--from", src]
    for key, flag in (
        ("reason", "--reason"),
        ("link", "--link"),
        ("releaseWhen", "--release-when"),
        ("untilVersion", "--until-version"),
        ("override", "--override"),
    ):
        value = entry.get(key)
        if value:
            if not isinstance(value, str):
                raise ValueError(f"{key} must be a string")
            argv += [flag, value]

    tests = entry.get("tests") or []
    if tests:
        if not isinstance(tests, list) or not all(isinstance(t, str) and t for t in tests):
            raise ValueError("tests must be a list of test names")
        argv += ["--tests", ",".join(tests)]

    for patch in entry.get("patches") or []:
        if isinstance(patch, dict):
            patch = patch.get("url", "")
        if not isinstance(patch, str) or not patch:
            raise ValueError("a patch must be a URL or a file next to the holds file")
        argv += ["--patch", patch]

    return [*argv, "--", name]


def pr_add_argv(
    cli: str,
    name: str,
    entry: dict,
    target: str,
    *,
    api_get: Callable[[str], dict | None] | None = None,
) -> list[str]:
    pr = entry.get("pr")
    if isinstance(pr, bool) or not isinstance(pr, int) or pr <= 0:
        raise ValueError("pr must be a PR number")
    upstream = entry.get("upstream") or "NixOS/nixpkgs"
    if not valid_repo(upstream):
        raise ValueError("upstream must be OWNER/REPO")
    until_channel = entry.get("untilChannel")
    norm_channel = None
    if until_channel:
        norm_channel = normalize_channel(until_channel)
        if not norm_channel:
            raise ValueError("untilChannel is invalid")

    auto = bool(entry.get("auto")) or (not entry.get("owner") and not entry.get("repo"))
    argv = [cli, "pr", "add", "--file", target, "--pr", str(pr)]
    if upstream != "NixOS/nixpkgs":
        argv += ["--upstream", upstream]
    if norm_channel:
        argv += ["--channel", norm_channel]

    if auto:
        if name and not valid_name(name):
            raise ValueError(f"invalid entry name {name!r}")
        argv.append("--auto")
    else:
        if not valid_name(name):
            raise ValueError(f"invalid entry name {name!r}")
        owner, repo = entry.get("owner"), entry.get("repo")
        if not isinstance(owner, str) or not isinstance(repo, str) or not valid_repo(f"{owner}/{repo}"):
            raise ValueError("owner and repo name where the PR's branch is")
        argv += ["--repo", f"{owner}/{repo}"]

    attrs = entry.get("attrs") or []
    python_pkgs = entry.get("pythonPackages") or []
    if not auto:
        if (not isinstance(attrs, list) or not all(isinstance(a, str) and a for a in attrs)) or (
            not isinstance(python_pkgs, list) or not all(isinstance(p, str) and p for p in python_pkgs)
        ):
            raise ValueError("attrs and pythonPackages must be lists of package names")
        if not attrs and not python_pkgs:
            raise ValueError("attrs must list the packages to take from the PR")

    if isinstance(attrs, list) and attrs:
        argv += ["--attrs", ",".join(str(a) for a in attrs)]
    if isinstance(python_pkgs, list):
        for py in python_pkgs:
            if isinstance(py, str) and py:
                argv += ["--python", py]
    scope = entry.get("scope") or []
    if isinstance(scope, list) and scope:
        argv += ["--scope", ",".join(str(s) for s in scope)]
    if isinstance(entry.get("paths"), dict):
        for attr_name, rel_path in entry["paths"].items():
            argv += ["--path", f"{attr_name}={rel_path}"]
    if isinstance(entry.get("modules"), dict):
        for mod_name, rel_path in entry["modules"].items():
            argv += ["--module", f"{mod_name}={rel_path}"]

    rev = entry.get("rev") or ""
    if rev:
        if not isinstance(rev, str) or not re.fullmatch(r"[0-9a-f]{40}", rev):
            raise ValueError("rev must be a full 40-character commit SHA")
        argv += ["--rev", rev]
    elif not auto:
        data = (api_get(f"repos/{upstream}/pulls/{pr}") if api_get else None) or {}
        head_sha = (data.get("head") or {}).get("sha") or ""
        if not re.fullmatch(r"[0-9a-f]{40}", head_sha):
            raise ValueError(f"cannot find the head commit of {upstream}#{pr}")
        argv += ["--rev", head_sha]

    return [*argv, "--", name] if name else argv
