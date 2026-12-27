# Architecture

High-level module map, evaluation boundaries, and runtime invariants for `nix-detour`.

## System Overview

```mermaid
flowchart LR
  Json["held-packages.json / nixpkgs-prs.json"] --> NixLib["Nix Lib (overlay.nix, prs.nix, watch.nix)"]
  NixLib --> Consumers["Consumer NixOS Flakes"]
  CLI["nix-detour CLI (scripts/nix-detour.sh)"] --> Json
  CLI --> Helpers["Subcommands (scripts/hold.sh, scripts/prs.sh, scripts/release-check.sh, scripts/worked.sh)"]
  Actions["GitHub Actions (hold-release/, pr-merged/, pr-pin/, update/)"] --> Helpers
  UI["Svelte 5 Dashboard (web/src/)"] --> Server["web/server.py (HTTP API + Static SPA)"]
  Server --> CLI
```

## Layout & Key Entry Points

| Path | Role | Key Entry Points |
|---|---|---|
| `flake.nix` | Flake interface exporting `lib.{mkHolds,mkPrs,watch}`, packages, NixOS module, and `checks`. | `flake.nix` |
| `overlay.nix`, `prs.nix`, `watch.nix` | Pure Nix library implementing held-package overlays, nixpkgs PR attribute extraction, and update-watch collectors. | `overlay.nix`, `prs.nix`, `watch.nix` |
| `scripts/` | Bash CLI dispatcher and subcommand helpers packaged with wrapped runtime dependencies in `package.nix`. | `scripts/nix-detour.sh`, `scripts/hold.sh`, `scripts/prs.sh`, `scripts/release-check.sh`, `scripts/worked.sh` |
| `web/src/` | Static SvelteKit 3 + Svelte 5 + `@kleinbem/web-config` dashboard for inspecting, filtering, importing, and releasing detours. | `web/src/routes/+page.svelte`, `web/src/utils.ts`, `web/src/components/` |
| `web/server.py`, `web/server_lib/` | Thin CLI entrypoint (`server.py`) and modular stdlib HTTP server (`server_lib/{validation,github,handler}.py`) serving the static SPA, local git/CLI proxy, and cached upstream PR status checks. | `web/server.py`, `web/server_lib/` |
| `package.nix`, `module.nix` | Builds `nix-detour` (CLI + web assets + `web-server`) with `fetchNpmDeps` (`fetcherVersion = 2`) and defines `services.nix-detour-web`. | `package.nix`, `module.nix` |
| `hold-release/`, `pr-merged/`, `pr-pin/`, `update/` | Reusable GitHub Actions automating hold release checks and nixpkgs PR status updates. | `hold-release/action.yml`, `pr-merged/action.yml`, `pr-pin/action.yml`, `update/action.yml` |
| `tests/` | Hermetic Nix evaluation and build tests (`tests/default.nix`), Python server unit/HTTP tests (`tests/test_server.py`), and web utility tests (`web/test/utils.test.ts`). | `tests/default.nix`, `tests/test_server.py`, `web/test/utils.test.ts` |

## Invariants

1. **Consumer-agnostic library:** `overlay.nix`, `prs.nix`, and `watch.nix` accept consumer JSON/attrsets explicitly and never hardcode fleet names.
2. **Evidence-based hold release:** A hold with `untilVersion` is only eligible for release when the unheld nixpkgs attribute exists and satisfies `compareVersions >= untilVersion`.
3. **URL scheme safety in UI:** `web/src/utils.ts` (`safeHttpUrl`) restricts imported/external links to `http:` and `https:` before rendering in `href` attributes.
4. **Loopback-safe web server:** `web/server.py` serves static assets strictly from `--static-dir` and delegates mutations through the wrapped `nix-detour` CLI.
