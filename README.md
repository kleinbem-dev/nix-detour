# nix-detour

Single packages take a detour from your nixpkgs, and come back on their own
once nixpkgs catches up:

- **Hold:** a package that broke in nixos-unstable stays on a nixpkgs where
  it works, and everything else moves on. Without this, the whole lock
  update stops until the package is fixed. The [update
  action](#holding-automatically-on-a-lock-update) adds holds by itself when
  a lock update breaks something.
- **Fix:** instead of waiting, the current package runs with your
  [patch or override](#fixing-instead-of-holding), until nixpkgs' own
  package works again.
- **Ahead:** a package that only exists on an open nixpkgs PR (often your
  own) runs from that PR, pinned, [before it
  lands](#packages-from-open-nixpkgs-prs).

Each detour says why and where the fix is, and goes away once nixpkgs has
it: the hold-release and pr-merged actions open the PRs that end them.

(Renamed from nix-holds on 2026-11-01. Web, git and flake URLs redirect,
but GitHub Actions' `uses:` doesn't: in your workflows,
`kleinbem-dev/nix-holds@` becomes `kleinbem-dev/nix-detour/hold-release@`,
and `kleinbem-dev/nix-holds/<action>@` becomes
`kleinbem-dev/nix-detour/<action>@`.)

An example of it in use:
[kleinbem/nix-detour-fleet](https://github.com/kleinbem/nix-detour-fleet).

## How it works

`held-packages.json` lists each held package:

| Field | Meaning |
|---|---|
| `from` | `"stable"` (the nixpkgs-stable input, which keeps getting security fixes), `{ rev, narHash }`, a pinned nixos-unstable commit, usually the last one you ran, or `"current"` (your own nixpkgs, for a fix) |
| `patches`, `override` | optional: a fix on top, see [Fixing instead of holding](#fixing-instead-of-holding) |
| `since` | when the hold started |
| `releaseWhen` | optional: the nixpkgs attribute whose repair ends the hold (default: the package itself), e.g. the broken dependency of one of our own packages |
| `untilVersion` | optional: delay release until the upstream package version is at least this version |
| `reason`, `link` | why, and the upstream issue or PR that fixes it |
| `tests` | optional: the `nixosTests` to run with the hold (default: `nixosTests.<name>`, if nixpkgs has it; `[]` for none) |
| `worked` | set by the CLI: the build that last worked, `{ version, outPaths: { <system>: <path> } }`, see [The last working build](#the-last-working-build) |

The overlay replaces each held package with the one from its `from` nixpkgs.
Packages a consumer's package set doesn't have are left out.

A name can be a package inside a set, such as
`home-assistant-custom-components.auth_oidc`: the overlay replaces only that
attribute, and the rest of the set stays. This doesn't reach Python package
sets: `python3Packages.foo` changes that attribute, not `python3.pkgs`.

## Using it

Keep your holds in your own repo, in a `held-packages.json` as above:

```nix
inputs.nix-detour = {
  url = "github:kleinbem-dev/nix-detour";
  inputs.nixpkgs.follows = "nixpkgs";
  inputs.nixpkgs-stable.follows = "nixpkgs-stable";
};

# outputs
let
  holds = inputs.nix-detour.lib.mkHolds {
    holds = ./held-packages.json;
    inherit (inputs) nixpkgs-stable;
    # Your own package overlays, so your packages can be held too.
    extraOverlays = [ inputs.my-packages.overlays.default ];
  };
in
{
  # NixOS: nixpkgs.overlays = [ holds.overlay ];  (after your own overlays)
  releaseChecks = forAllSystems (pkgs: holds.releaseChecks pkgs);
}
```

The held package sets get your nixpkgs config: `allowUnfree`, insecure
packages, CUDA/ROCm and the other common settings are taken from the package
set the overlay is applied to. Pass `config` to `mkHolds` to set them
yourself.

`mkHolds` returns:

- `overlay`: the held packages
- `nixosTests pkgs`: the nixpkgs NixOS tests of the held packages (see below)
- `releaseChecks pkgs`: what ends each hold (`releaseWhen`), from a package
  set without the holds but with your overlays

## The CLI

```sh
nix run github:kleinbem-dev/nix-detour -- list           # list all active holds, fixes, and PRs
nix run github:kleinbem-dev/nix-detour -- check          # check upstream status for holds and PRs
nix run github:kleinbem-dev/nix-detour -- release <name> # retire a hold, fix, or PR detour

nix run github:kleinbem-dev/nix-detour -- hold add open-webui \
  --reason "chromadb needs posthog, broken since mcp 2" \
  --link https://github.com/NixOS/nixpkgs/pull/578265 \
  --release-when python3Packages.posthog \
  --until-version 0.5.0
nix run github:kleinbem-dev/nix-detour -- hold list
nix run github:kleinbem-dev/nix-detour -- hold check     # which holds can go
```

`hold add` holds a package on the nixpkgs your `flake.lock` had before its last
nixpkgs update, read from the default branch's history (first parents of
`origin/HEAD`, else `origin/main` or `origin/master`; `HEAD` only in a
repository without an `origin` remote): the usual case right after an update
broke it. A lock only committed on your branch doesn't count, since it never
passed your checks. `--from stable` or `--from <rev>` choose another. `--until-version` delays
release until upstream has reached at least that version. `hold remove` drops a
hold, and `hold check` runs the release checks locally.

### The last working build

A hold should run the build that worked before the update, not just "the
package from an older nixpkgs". `hold add` on a nixpkgs revision records that
build in the entry as `worked`: the package without the hold, from your
flake's `releaseChecks`, with its version and store path per system. With
`--from previous` it evaluates your flake with all its inputs as they were
before the update (`--reference-lock-file`), so an overlay input that moved in
the same update doesn't change the result. With `--from REV` only nixpkgs is
set back, and the CLI says so. `hold list` shows the version.

```sh
nix-detour hold verify    # same / differs / unrecorded, per hold and system
nix-detour hold refresh X # accept X's held build as it is now
```

`verify` compares each recorded hold with the held package now. `differs`
means the hold no longer builds what worked: an overlay or config setting
changes the held package, so it is an untested build (and likely not in your
cache). If you changed it on purpose, `hold refresh` records the new build.
`nix-detour check` and the hold-release action run `verify` too; the action
reports `differs` as a warning. Fixes are left out, since they are meant to
differ.

Both compare the package set your `releaseChecks` get, not a host's: pass them
the overlays and build-changing config (such as `cudaSupport`) your hosts use,
or `same` can hold for a build the host doesn't run.

### Holding what a host ran

Lock history only knows what built. A package that builds but broke at
runtime needs the build a host actually ran, from its system generations:

```sh
nix-detour hold history open-webui --host core-pi   # where to hold it from
nix-detour hold add open-webui --from generation --host core-pi --reason "…"
nix-detour hold add open-webui --from generation:412 --reason "…"   # this machine
```

`--from generation` takes the newest generation on an older nixpkgs than the
newest one; `generation:N` picks one (`generation:comin-65` for a host that
comin deploys: its generations live in `system-profiles/comin`). It looks up the store path that
generation ran, then the nixpkgs that builds exactly that path: the
generation's own nixpkgs first, then your lock history (`--lock` can point at
the lock of the flake your hosts are built from). The generation's nixpkgs
alone isn't enough: a package that was already held, or came from an
overlay, came from somewhere else. If no nixpkgs builds that path, it says so
instead of guessing. `--host` reads the generations over one `ssh` call.

`hold history NAME` lists NAME on each nixpkgs of the lock history (version,
broken, or which substituter has the build) and in each system generation,
and marks the held revision. For a held package it evaluates your flake's
release checks, so your overlays count; otherwise plain nixpkgs.

Recording needs the flake to export `releaseChecks` from a nix-detour with
this feature; otherwise `hold add` says so and adds the hold without it.
In a git flake, a new holds file must be `git add`ed first, or the flake
doesn't see it. `--no-record` skips recording.

Top-level `nix-detour list` and `nix-detour check` inspect both holds and PRs
in one shot. `nix-detour release <name>` automatically finds whether `<name>` is a
hold or PR and removes it cleanly.

## Web dashboard

```sh
nix run github:kleinbem-dev/nix-detour -- web           # launch dashboard via CLI
nix run github:kleinbem-dev/nix-detour#web               # launch dashboard app directly
nix run github:kleinbem-dev/nix-detour -- web --port 3000 --data-dir ./my-config
nix run github:kleinbem-dev/nix-detour -- web --bind 0.0.0.0 --allowed-host detour.example.org
```

By default the server listens on `127.0.0.1` and answers only requests for
`localhost`. To serve it behind a reverse proxy, `--bind` sets the listen
address and each `--allowed-host` adds a name the proxy forwards it as. The
dashboard has no login of its own: put it behind one, or on a private network.

On NixOS, the flake's module runs it as a user service of one user (it edits
that user's checkouts and uses their `gh` login):

```nix
imports = [ inputs.nix-detour.nixosModules.web ];
services.nix-detour-web = {
  enable = true;
  user = "me";
  holdsFile = "/home/me/src/my-flake/held-packages.json";
  prsFile = "/home/me/src/my-flake/nixpkgs-prs.json";
  # Behind a reverse proxy:
  # listenAddress = "0.0.0.0";
  # allowedHosts = [ "detour.example.org" ];
};
```

A user service runs while that user has a session. On a host where they
don't log in, set `users.users.me.linger = true`.

Launches an interactive local Svelte 5 dashboard to visualize active holds,
fixes, and PR detours across your fleet. It provides live two-way sync with
`held-packages.json` and `nixpkgs-prs.json` (in the current directory, enclosing
git repository root, or `--data-dir`), queries upstream GitHub PR states and channel landing in real-time, displays
status badges (Draft, Open, Merged, In Channel), provides a dedicated "Ready" filter,
and offers one-click release and CLI copy actions.

## Lifecycle

1. **Hold:** `nix-detour hold add` in a PR, with the reason and the upstream link.
2. **Release:** the hold-release action (`uses: kleinbem-dev/nix-detour/hold-release@<sha> # v0.3.1`,
   after installing Nix) builds each release check from nixos-unstable and
   opens a PR removing the hold once it builds. Its `stale` output lists the holds
   older than 14 days, for your own alert. To release only what builds on
   every system, run it with `open-prs: false` on the other runners and pass
   their `held` output to the opening run's `keep`. A token that doesn't
   outlive the builds (a GitHub App token lasts an hour) fails the PRs with
   "Bad credentials": build with `open-prs: false`, mint the token, then run
   the action again in the same job with `check: false` and that run's
   `release` output as `release`, which only opens the PRs. A consumer whose nixpkgs is older
   keeps failing its lock check until it catches up, so nothing breaks in
   between.
3. **Alert:** a hold older than 14 days misses the fixes of the newer
   nixpkgs; alert on the action's `stale` output (nix-detour-fleet's weekly
   workflow sends it to ntfy).

Evaluate the held packages in your CI and build them where you use them:
you may adjust a held package on top (a wrapper fix, a patch), and that is
the package you deploy.

A held package runs under the NixOS module of the consumer's current nixpkgs,
and a module that expects a newer package only fails at runtime.
`nixosTests pkgs` gives the nixpkgs NixOS tests of the held packages
(`tests`, see above) from a package set with the holds applied; run them in
your CI with your own overlays in the order you deploy them, since that is
the package you deploy:

```nix
checks.${system} = holds.nixosTests (import nixpkgs {
  inherit system;
  # A wrapper fix on top of a held package goes after holds.overlay.
  overlays = overlaysBefore ++ [ holds.overlay ] ++ overlaysAfter;
});
```

Each pinned commit is another full package set at evaluation time; keep
holds few and short.

Don't hold packages the standard environment is built from (on darwin, jq
is one): the darwin stdenv checks that its bootstrap tools come from one
compiler, and evaluation fails.

## Holding automatically on a lock update

The update action runs on your lock-update PR (from update-flake-lock,
Renovate or your own workflow). It finds what the update broke and holds
each package on the nixpkgs from before the update, in the same PR. Then it
checks again: a package that still fails held is reported instead (an error
a hold can't fix), and a failure that shows up only now is held in the next
round.

Tell it what you use, from package sets with your overlays and holds. Two
kinds, use either or both:

```nix
# outputs
# Targets: a NixOS host's toplevel. On failure, the package to hold is found
# in the error's trace, so packages reached any way count (services, config
# files, plugins). One per round.
nixDetourTargets.x86_64-linux.myhost = inputs.nix-detour.lib.watch.target self.nixosConfigurations.myhost;
# Watched packages: each evaluated on its own, and built when no substituter
# has it. lib.watch.nixos takes a host's system packages and its home-manager
# users' home.packages.
nixDetourWatch.x86_64-linux = inputs.nix-detour.lib.watch.nixos self.nixosConfigurations.myhost;
# or: lib.watch.packages { inherit pkgs; packages = [ ... ]; }

# Or both outputs for all your hosts (or some of them), grouped by system.
# Hosts that build a package differently are watched together under its name.
inherit (inputs.nix-detour.lib.watch.hosts self.nixosConfigurations) nixDetourWatch nixDetourTargets;
```

Only top-level packages can be held, so only those are found. Targets are
evaluated, not built.

A hold only reaches packages from the set its overlay is in. For each target
the action also lists the holds it still has unheld: a derivation in its
closure with the held package's name that isn't the held one, such as one from
another flake's `packages` output or an `import nixpkgs` in a module. That
hold can't fix the target; take the package from the target's `pkgs` instead.
One that a substituter has, or that builds in the run (`build: true`, the
runner's system), is listed but doesn't make the check fail: an override of the
held package looks the same and is fine.

```yaml
# in the workflow that opens or updates the lock PR, after installing Nix
- uses: kleinbem-dev/nix-detour/update@<sha> # v0.3.1
  id: holds
  with:
    mode: commit          # report (the default) only reports
    token: ${{ secrets.TOKEN }}   # contents write, for the commit
```

Commit mode needs the checkout to be the commit it commits onto: on a
`pull_request` event check out the PR head (`actions/checkout` with
`ref: ${{ github.event.pull_request.head.sha }}`), not the merge commit. The
holds go to the PR branch as one signed commit; the hold-release action
removes them again once nixos-unstable has the fix. `held`, `failed` and a
Markdown `report` are outputs, for an issue or your own message; `clean` is
`"true"` when nothing fails. `comment: true` keeps the report as one comment on
the PR (the token needs pull-requests write): updated on each run, replaced by
a note when a run fails, and with `skip-unmoved` removed once the PR no
longer moves the input. `build: false`
only evaluates (for big closures such as CUDA, where substituters decide);
`build: fetches` builds only the fixed-output derivations of the watched
packages no substituter has (sources, vendored dependencies), so a package
whose hash went stale is found in minutes without compiling anything;
`directory` and `nix-args` cover a checkout in a subfolder and flakes that
need `--override-input`; `systems: x86_64-linux aarch64-linux` checks other
systems' hosts from the same runner (evaluation only, builds need the
runner's system).

### Every change of nixpkgs, not only your scheduled update

A scheduled update is not the only way nixpkgs moves: a hand-made PR that
bumps it (for one package's fix, say) brings everything else along, and the
scheduled run after it sees no new nixpkgs to check. Run the action on every
PR that touches the lock too; `skip-unmoved: true` makes it a no-op unless
the PR moves `input` from `base`'s revision:

```yaml
on:
  pull_request:
    paths: [flake.lock]
jobs:
  detour:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<sha>
      # install Nix
      - uses: kleinbem-dev/nix-detour/update@<sha>
        id: holds
        with:
          skip-unmoved: true
          base: ${{ github.base_ref }}
          build: true       # fetches misses packages that fail to compile
          comment: true     # the report as one PR comment (pull-requests: write)
      # Not clean: something is to hold, fails, or wasn't checked (a download failed)
      - if: steps.holds.outputs.clean == 'false'
        run: exit 1
```

`build: fetches` finds stale hashes but not a package that fails while
compiling (a changed setup hook, a missing build input). On a PR that moves
nixpkgs, build: a broken package usually fails in minutes, and what a
substituter has isn't built.

Holds kept in another repository (one list shared by several flakes):

```yaml
- uses: kleinbem-dev/nix-detour/update@<sha> # v0.3.1
  with:
    holds-repo: you/fleet-holds   # where held-packages.json is
    holds-input: fleet-holds      # the flake input that brings it in here
    mode: commit
    holds-token: ${{ secrets.TOKEN }}   # contents + PR write there
```

The action clones that repository at the revision your lock has for that
input (the one the update was validated with), holds there, checks through
`--override-input` with the edited copy, and in commit mode opens a PR in it.
Once that merges and your lock moves to it, the update goes through. A hold
the repository has by now but your lock doesn't yet is reported as "update
the input", not proposed again.

## Fixing instead of holding

A hold runs an older version. When you know the fix (a patch from upstream,
the source patch of someone's nixpkgs PR, a missing build input), run the
current package with it instead:

```sh
nix run github:kleinbem-dev/nix-detour -- fix add qdrant \
  --patch https://raw.githubusercontent.com/<owner>/nixpkgs/<sha>/pkgs/by-name/qd/qdrant/0001-disable-avx512vnni.patch \
  --reason "rustc/LLVM intrinsic mismatch; workaround from NixOS/nixpkgs#553347" \
  --link https://github.com/NixOS/nixpkgs/issues/553191
```

- `--patch` adds a patch to the package's own: a URL is pinned by its hash, a
  file is relative to the holds file's directory. Repeat it for several.
- `--override FILE` (relative to the holds file) for changes that aren't a
  patch: the file holds `{ pkgs, package }: package.overrideAttrs (old: {
  buildInputs = old.buildInputs ++ [ pkgs.zstd ]; })`. Don't refer to the
  package itself through `pkgs`; use `package`.
- `fix add` is `hold add --from current`; a fix can also go on a held
  package (`hold add --from stable --patch …`).

A fix ends like a hold: once the package, unfixed, builds from nixos-unstable,
the hold-release action opens the PR that removes it, so you're back on
nixpkgs' own package as soon as it works. Set `releaseWhen` when the fix waits
on another attribute.

## Packages from open nixpkgs PRs

When a package you need only exists on a nixpkgs PR (often your own), run
the PR's own package files instead of copying them. The package is built
against your nixpkgs from the PR pinned at one commit, so what runs is
exactly what the PR contains. Once your nixpkgs has the package in the same
or a newer version, the entry goes and nixpkgs' package takes over.

`nixpkgs-prs.json` lists each entry:

| Field | Meaning |
|---|---|
| `pr` | the nixpkgs PR number |
| `owner`, `repo` | where the PR's branch is (your fork) |
| `rev`, `narHash` | the pinned commit (`nix-detour pr pin`) |
| `attrs` | the packages to take from the PR (from `pkgs/by-name` by default); a package inside a set, such as `gnomeExtensions.arcmenu`, needs its file in `paths` |
| `paths` | optional: custom package paths in the PR, `{"attr": "path/to/package.nix"}`; a path to a scope (`makeScope`) exports the whole scope |
| `scope` | optional: packages of the PR that `attrs` need but that stay unexported |
| `pythonPackages` | optional: Python packages of the PR, added to every Python package set (from `pkgs/development/python-modules/<name>`, or `paths."python3Packages.<name>"`); they find the entry's `attrs` first |
| `modules` | optional: NixOS modules of the PR, `{ name = path in the PR; }` |
| `upstream` | optional: upstream GitHub repository (`OWNER/REPO`, default: `NixOS/nixpkgs`) |
| `untilChannel` | optional: branch or channel monitored by `pr check` and the web dashboard (default: `nixos-unstable`) |

```nix
# outputs
let
  prs = inputs.nix-detour.lib.mkPrs { prs = ./nixpkgs-prs.json; };
in
{
  overlays.default = prs.overlay;
  nixosModules = prs.nixosModules;  # e.g. nixosModules.mesh-llm
  # For the CLI and the actions, from a package set without the overlay.
  nixpkgsPrs = forAllSystems (pkgs: prs.checks pkgs);
}
```

The packages of one entry see each other first, then your nixpkgs. The
modules come without their `meta.doc`: the NixOS manual rejects chapters
nixpkgs doesn't know, and the module's options are documented either way.
`mkPrs` doesn't need flakes: `import "${nix-detour}/prs.nix" { inherit lib;
prs = ./nixpkgs-prs.json; }` gives the same.

```sh
# Add from PR number or URL: repo, latest commit, and package attrs are auto-detected
nix run github:kleinbem-dev/nix-detour -- pr add 587609
nix run github:kleinbem-dev/nix-detour -- pr add https://github.com/NixOS/nixpkgs/pull/587609

# Or specify custom options (name, unexported scope, or custom paths):
nix run github:kleinbem-dev/nix-detour -- pr add mesh-llm --pr 571722 \
  --repo you/nixpkgs --attrs mesh-llm,skippy --rev <full sha> \
  --module mesh-llm=nixos/modules/services/misc/mesh-llm.nix

# Re-pin to latest upstream commit (or pass a full SHA):
nix run github:kleinbem-dev/nix-detour -- pr pin mesh-llm
nix run github:kleinbem-dev/nix-detour -- pr pin --all    # update all entries to latest commits

nix run github:kleinbem-dev/nix-detour -- pr list
nix run github:kleinbem-dev/nix-detour -- pr check    # check upstream PR state and channel landing (parallel)
nix run github:kleinbem-dev/nix-detour -- pr merged   # which entries can go
```

Lifecycle:

1. **Add** an entry with `nix-detour pr add ... --rev <sha>`, pinned to a
   commit whose packages build (nixpkgs-review). An entry without a pin
   doesn't evaluate, so don't commit one.
2. **Pin** a newer commit of the PR later, by hand or with the pin action,
   which evaluates the packages and opens the PR:
   `uses: kleinbem-dev/nix-detour/pr-pin@<sha> # v0.3.1` with `token`, `name` and
   `rev`. Lock updates never move a pin, so nothing new runs unless you
   pinned it.
3. **Remove:** `uses: kleinbem-dev/nix-detour/pr-merged@<sha> # v0.3.1` with `token`,
   on a schedule, opens a PR removing each entry your flake's nixpkgs has
   caught up with. An entry with modules gets a draft: switch to nixpkgs'
   own module first, then mark it ready.

Both actions run after installing Nix, from a checkout of your repository.

## Not here

Changes meant to stay (a package you maintain, a patch nixpkgs will never
take) belong in your own overlay or package set. nix-detour's detours all
end: each says what it waits for and goes away once nixpkgs has it.
