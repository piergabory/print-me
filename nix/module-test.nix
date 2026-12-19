{
  nixpkgs,
  pkgs,
  self,
}:

let
  system = pkgs.stdenv.hostPlatform.system;
  configFor =
    settings:
    (nixpkgs.lib.nixosSystem {
      inherit system;
      modules = [
        self.nixosModules.default
        {
          services.print-me = {
            enable = true;
          }
          // settings;
          system.stateVersion = "25.11";
        }
      ];
    }).config;
  failures =
    config:
    builtins.filter (
      item: !item.assertion && nixpkgs.lib.hasPrefix "Print Me" item.message
    ) config.assertions;
  defaults = configFor { };
  listener = builtins.head defaults.services.nginx.virtualHosts.print-me.listen;
  backend = defaults.systemd.services.print-me.environment;
  insecure = configFor { listenAddress = "0.0.0.0"; };
  badWidth = configFor { printerWidthDots = 511; };
  samePort = configFor { backendPort = 9929; };
  badKey = configFor {
    tlsCertificate = "/run/secrets/cert.pem";
    tlsCertificateKey = "/nix/store/secret.key";
    publicOrigin = "https://example.test:9929";
  };
  secure = configFor {
    listenAddress = "0.0.0.0";
    serverName = "example.test";
    publicOrigin = "https://example.test:9929";
    tlsCertificate = "/run/secrets/cert.pem";
    tlsCertificateKey = "/run/secrets/key.pem";
  };
in
assert failures defaults == [ ];
assert defaults.services.nginx.enable;
assert listener.addr == "127.0.0.1" && listener.port == 9929 && !listener.ssl;
assert backend.HOST == "127.0.0.1" && backend.PORT == "9930";
assert backend.TRUSTED_PROXY_IP == "127.0.0.1" && backend.PRINT_ENABLED == "1";
assert failures insecure != [ ];
assert failures badWidth != [ ];
assert failures samePort != [ ];
assert failures badKey != [ ];
assert failures secure == [ ] && secure.services.nginx.virtualHosts.print-me.onlySSL;
pkgs.runCommand "print-me-module-check" { } ''
  test -e ${defaults.systemd.units."nginx.service".unit}/nginx.service
  test -e ${defaults.systemd.units."print-me.service".unit}/print-me.service
  test -e ${secure.systemd.units."nginx.service".unit}/nginx.service
  touch "$out"
''
