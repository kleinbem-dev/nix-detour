# nix-detour

Nix flake library, CLI (`nix-detour`), GitHub Actions (`hold-release`, `pr-merged`, `pr-pin`, `update`), and static Svelte 5 web dashboard for managing temporary package holds, local fixes, and nixpkgs PR overlays until upstream catches up.

## Layout

| Path | What lives here |
|---|---|
| `flake.nix` | Exports `lib.{mkHolds,mkPrs,watch}`, `nixosModules.{web,default}`, `packages.{nix-detour,web,web-server}`, `apps`, `checks`, and `nixfmt-tree`. |
| `overlay.nix`, `prs.nix`, `watch.nix` | Pure Nix evaluation core: held-package overlay, PR package extraction, and watch-target evaluation. |
| `package.nix`, `module.nix` | Nixpkgs-ready derivation (`stdenvNoCC`, `fetchNpmDeps`, `versionCheckHook`) and `services.nix-detour-web` NixOS module. |
| `scripts/` | CLI entry point (`nix-detour.sh`) and subcommands (`hold.sh`, `prs.sh`, `release-check.sh`, `worked.sh`, `update.sh`, `generations.sh`, `verify.nix`, etc.). |
| `web/` | Svelte 5 + `@kleinbem/web-config` static dashboard (`web/src/`), unit tests (`web/test/utils.test.ts`), and stdlib HTTP server (`web/server.py`). |
| `hold-release/`, `pr-merged/`, `pr-pin/`, `update/` | Composite GitHub Actions for automated hold release checks and PR pinning. |
| `tests/` | Nix evaluation tests (`tests/default.nix`) and fake nixpkgs PR fixtures (`tests/fake-pr/`, `tests/fix/`). |
| `docs/architecture.md` | System overview, module boundaries, and runtime invariants. |

## Conventions

- Keep Nix library code (`overlay.nix`, `prs.nix`, `watch.nix`) pure and consumer-agnostic — no fleet-specific hosts or repo names.
- Validate all external URLs in `web/src/utils.ts` via `safeHttpUrl` before rendering in `href` attributes.
- Use semantic `@kleinbem/web-config` tokens (`text-accent-soft-fg` for accent links/hover text in dark mode, never `text-accent` as body/hover text).
- Run `nix flake check`, `nix build .#web`, and `nix fmt -- --fail-on-change` before pushing.
