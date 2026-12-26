# Packages and NixOS modules from open nixpkgs PRs, each pinned at one commit and
# built from the PR's own files against your nixpkgs, so you run exactly the PR.
# Works without flakes: `import ./prs.nix { inherit lib; prs = ...; }`.
{
  lib,
  # The PRs file (a path) or the same as an attrset.
  prs,
  # The source tree of an entry. Tests pass a local tree.
  fetch ? (
    entry:
    # fetchTarball, not builtins.fetchTree, which needs the flakes feature.
    builtins.fetchTarball {
      url = "https://github.com/${entry.owner}/${entry.repo}/archive/${entry.rev}.tar.gz";
      sha256 = entry.narHash;
    }
  ),
}:
let
  entries = if builtins.isAttrs prs then prs else lib.importJSON prs;

  packagePath =
    entry: src: name:
    if entry ? paths && entry.paths ? ${name} then
      "${src}/${entry.paths.${name}}"
    else if lib.hasInfix "." name then
      throw "nix-detour prs: ${name} is in a package set, so it needs an entry in `paths`"
    else
      "${src}/pkgs/by-name/${lib.substring 0 2 name}/${name}/package.nix";

  # An attribute from a package set by its name; `gnomeExtensions.arcmenu` is
  # a package inside a set.
  pick = set: names: lib.genAttrs names (name: lib.getAttrFromPath (lib.splitString "." name) set);

  # Flat packages as overlay attributes: a package inside a set replaces only
  # its own attribute, the rest of `prev`'s set stays. Scopes are updated
  # through `overrideScope` so their fixed point (`callPackage`, later
  # `overrideScope` calls) sees the replacement too.
  # One by one, in attrNames' order (a set before the packages inside it), so
  # a package inside a set of the same entry lands on that set. prev's set is
  # only read when the entry has none of its own: a removed package's alias throws.
  nest =
    prev: flat:
    let
      path = lib.splitString ".";
      byTop = lib.groupBy (name: lib.head (path name)) (lib.attrNames flat);
      setAt =
        set: parts: value:
        let
          head = lib.head parts;
          tail = lib.tail parts;
          isScope = lib.isAttrs set && lib.isFunction (set.overrideScope or null);
        in
        if tail == [ ] then
          if isScope then set.overrideScope (_: _: { ${head} = value; }) else set // { ${head} = value; }
        else if isScope then
          set.overrideScope (_: prevSet: { ${head} = setAt (prevSet.${head} or { }) tail value; })
        else
          set // { ${head} = setAt (set.${head} or { }) tail value; };
    in
    lib.mapAttrs (
      top: names:
      if names == [ top ] then
        flat.${top}
      else
        lib.foldl' (set: name: setAt set (lib.tail (path name)) flat.${name}) (
          if lib.elem top names then flat.${top} else prev.${top}
        ) (lib.filter (name: name != top) names)
    ) byTop;

  pythonPath =
    entry: src: name:
    let
      key = "python3Packages.${name}";
    in
    if entry ? paths && entry.paths ? ${key} then
      "${src}/${entry.paths.${key}}"
    else
      "${src}/pkgs/development/python-modules/${name}/default.nix";

  allAttrs = lib.concatMap (entry: entry.attrs) (lib.attrValues entries);
  allPython = lib.concatMap (entry: entry.pythonPackages or [ ]) (lib.attrValues entries);
  allModules = lib.concatMap (entry: lib.attrNames (entry.modules or { })) (lib.attrValues entries);

  # One entry's attributes, from pkgs. Each entry gets its own scope, so
  # packages of the same PR find each other before falling back to nixpkgs.
  # `scope` names packages of the PR that its attributes need but that aren't
  # exported (a dependency with its own PR, say).
  packagesOf =
    pkgs: entry:
    let
      src = fetch entry;
      scope = lib.makeScope pkgs.newScope (
        self:
        lib.genAttrs (entry.attrs ++ entry.scope or [ ]) (
          name: self.callPackage (packagePath entry src name) { }
        )
      );
    in
    lib.getAttrs entry.attrs scope;

  packages = pkgs: lib.concatMapAttrs (_: packagesOf pkgs) entries;

  # An entry's Python packages, from a Python package set. Arguments that the
  # entry's own packages provide (a library the bindings load, say) come from
  # them, the rest from the Python set.
  pythonPackagesOf =
    python: ours: entry:
    let
      src = fetch entry;
    in
    lib.genAttrs (entry.pythonPackages or [ ]) (
      name:
      let
        path = pythonPath entry src name;
      in
      python.callPackage path (lib.intersectAttrs (lib.functionArgs (import path)) ours)
    );

  # One entry's packages, and its Python packages in every Python package
  # set, where they find the entry's other packages in the overlaid set.
  entryOverlay =
    entry: final: prev:
    nest prev (packagesOf final entry)
    // lib.optionalAttrs (entry.pythonPackages or [ ] != [ ]) {
      pythonPackagesExtensions = prev.pythonPackagesExtensions ++ [
        (pyfinal: _: pythonPackagesOf pyfinal (pick final entry.attrs) entry)
      ];
    };

  # The derivations of a set of packages, a scope's as `<scope>.<name>`, so the
  # tools can evaluate and build each one.
  derivations =
    set:
    lib.concatMapAttrs (
      name: value:
      if lib.isDerivation value then
        { ${name} = value; }
      else
        lib.mapAttrs' (sub: lib.nameValuePair "${name}.${sub}") (
          lib.filterAttrs (_: lib.isDerivation) value
        )
    ) set;
in
assert lib.assertMsg (lib.allUnique allAttrs) "nix-detour prs: an attribute is in two entries";
assert lib.assertMsg (lib.allUnique allModules) "nix-detour prs: a module name is in two entries";
assert lib.assertMsg (lib.allUnique allPython) "nix-detour prs: a Python package is in two entries";
{
  inherit entries packages;

  # Every entry's packages, built against the package set the overlay is
  # applied to.
  overlay = lib.composeManyExtensions (map entryOverlay (lib.attrValues entries));

  # Without meta.doc (the module's own, or its plain `config`'s): the manual
  # build rejects chapters missing from nixpkgs' redirects.json (no-link: that
  # check is nixpkgs' design, and a PR's chapter is only in the PR). Wrappers keep
  # the function's argument names, since the module system passes only named
  # arguments. The modules need the overlay too.
  nixosModules =
    let
      strip = set: set // { meta = removeAttrs (set.meta or { }) [ "doc" ]; };
      withoutDoc =
        module:
        let
          config = module.config or null;
        in
        strip module
        // lib.optionalAttrs (lib.isAttrs config && !(config ? _type) && config ? meta) {
          config = strip config;
        };
    in
    lib.concatMapAttrs (
      _: entry:
      lib.mapAttrs (
        _: path:
        let
          module = import "${fetch entry}/${path}";
        in
        if lib.isFunction module then
          lib.setFunctionArgs (args: withoutDoc (module args)) (lib.functionArgs module)
        else
          withoutDoc module
      ) (entry.modules or { })
    ) entries;

  # Per entry, from a package set *without* the overlay: its packages, and
  # whether that nixpkgs already has all of them in the same or a newer
  # version (`merged`), so the entry can go. Each carries its entry as
  # `nixPrs`, so the tools read the entries the flake actually uses.
  checks =
    pkgs:
    lib.mapAttrs (
      _: entry:
      let
        unpinned = (entry.rev or null) == "";
        # The entry's packages as the overlay gives them, so they find each
        # other in both directions, and on top of the consumer's own Python
        # overrides.
        withEntry = pkgs.extend (entryOverlay entry);
        ours = pick withEntry entry.attrs;
        python = lib.mapAttrs' (name: lib.nameValuePair "python3Packages.${name}") (
          lib.getAttrs (entry.pythonPackages or [ ]) withEntry.python3Packages
        );
        all = derivations ours // python;
        # Whether nixpkgs has the package at this attribute path, in the same or
        # a newer version. Without a version on either side there's no
        # evidence, and the entry stays.
        inNixpkgs =
          path:
          let
            theirs = lib.attrByPath (lib.splitString "." path) null pkgs;
          in
          theirs ? version
          && all.${path} ? version
          && builtins.compareVersions theirs.version all.${path}.version >= 0;
      in
      {
        packages = if unpinned then { } else all;
        merged = !unpinned && lib.all inNixpkgs (lib.attrNames all);
        nixPrs = entry;
      }
    ) entries;
}
