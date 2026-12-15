# The web dashboard as a systemd user service: it edits that user's checkouts
# and uses their gh login, which a system service wouldn't find. It runs while
# that user has a session; lingering is the user's setting, not this module's.
{
  config,
  lib,
  pkgs,
  utils,
  ...
}:
let
  cfg = config.services.nix-detour-web;
in
{
  options.services.nix-detour-web = {
    enable = lib.mkEnableOption "the nix-detour web dashboard, as a user service";

    package = lib.mkOption {
      type = lib.types.package;
      description = "The nix-detour package (set by the flake's module).";
    };

    user = lib.mkOption {
      type = lib.types.str;
      description = "User whose session runs the dashboard; it edits that user's checkouts and uses their gh login. On a host where they don't log in, set `users.users.<name>.linger`.";
    };

    port = lib.mkOption {
      type = lib.types.port;
      default = 8080;
      description = "Port the dashboard listens on.";
    };

    listenAddress = lib.mkOption {
      type = lib.types.str;
      default = "127.0.0.1";
      description = "Address the dashboard listens on. It has no login of its own: beyond localhost, put it behind one or on a private network.";
    };

    allowedHosts = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "detour.example.org" ];
      description = "Host names a reverse proxy serves the dashboard as.";
    };

    holdsFile = lib.mkOption {
      type = lib.types.str;
      example = "/home/me/src/my-flake/held-packages.json";
      description = "The held-packages.json the dashboard reads and edits.";
    };

    prsFile = lib.mkOption {
      type = lib.types.str;
      example = "/home/me/src/my-flake/nixpkgs-prs.json";
      description = "The nixpkgs-prs.json the dashboard reads and edits.";
    };

    extraPackages = lib.mkOption {
      type = lib.types.listOf lib.types.package;
      default = [
        pkgs.gh
        pkgs.git
        config.nix.package
      ];
      defaultText = lib.literalExpression "[ pkgs.gh pkgs.git config.nix.package ]";
      description = "What the dashboard finds on its PATH: gh for PR states, git and nix for `hold add`.";
    };
  };

  config = lib.mkIf cfg.enable {
    systemd.user.services.nix-detour-web = {
      description = "nix-detour web dashboard";
      wantedBy = [ "default.target" ];
      unitConfig.ConditionUser = cfg.user;
      path = cfg.extraPackages;
      serviceConfig = {
        # systemd's quoting, not a shell's: a path may hold %, $ or a quote.
        ExecStart = utils.escapeSystemdExecArgs (
          [
            (lib.getExe cfg.package)
            "web"
            "--port"
            (toString cfg.port)
            "--bind"
            cfg.listenAddress
            "--holds"
            cfg.holdsFile
            "--prs"
            cfg.prsFile
          ]
          ++ lib.concatMap (host: [
            "--allowed-host"
            host
          ]) cfg.allowedHosts
        );
        Restart = "on-failure";
        RestartSec = 10;
      };
    };
  };
}
