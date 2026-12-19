flake:
{
  config,
  lib,
  pkgs,
  ...
}:

let
  inherit (lib)
    mkEnableOption
    mkIf
    mkOption
    types
    ;
  cfg = config.services.print-me;
  tls = cfg.tlsCertificate != null && cfg.tlsCertificateKey != null;
  loopback = builtins.elem cfg.listenAddress [
    "127.0.0.1"
    "[::1]"
  ];
  trustedNetworks = lib.concatMapStringsSep "\n" (
    network: "set_real_ip_from ${network};"
  ) cfg.trustedProxyNetworks;
in
{
  options.services.print-me = {
    enable = mkEnableOption "the thermal printer web service";

    package = mkOption {
      type = types.package;
      default = flake.packages.${pkgs.stdenv.hostPlatform.system}.default;
      description = "Print Me package to run.";
    };

    port = mkOption {
      type = types.port;
      default = 9929;
      description = "Port on which nginx serves the page.";
    };

    backendPort = mkOption {
      type = types.port;
      default = 9930;
      description = "Private loopback port for the application.";
    };

    listenAddress = mkOption {
      type = types.str;
      default = "127.0.0.1";
      description = "nginx listen address; non-loopback addresses require TLS.";
    };

    serverName = mkOption {
      type = types.str;
      default = "localhost";
      description = "nginx server name.";
    };

    publicOrigin = mkOption {
      type = types.str;
      default = "http://localhost:${toString cfg.port}";
      example = "https://print.example.org:9929";
      description = "Exact browser origin without a trailing slash or path.";
    };

    tlsCertificate = mkOption {
      type = types.nullOr types.str;
      default = null;
      description = "Absolute path to the TLS certificate chain, if enabled.";
    };

    tlsCertificateKey = mkOption {
      type = types.nullOr types.str;
      default = null;
      description = "Absolute path outside the Nix store to the TLS private key.";
    };

    trustedProxyNetworks = mkOption {
      type = types.listOf types.str;
      default = [ ];
      example = [ "192.0.2.0/24" ];
      description = "Trusted upstream proxy networks for X-Forwarded-For.";
    };

    enablePrinting = mkOption {
      type = types.bool;
      default = true;
      description = "Whether the service can send print jobs.";
    };

    printerDevice = mkOption {
      type = types.str;
      default = "/dev/usb/lp0";
      description = "ESC/POS printer device.";
    };

    printerWidthDots = mkOption {
      type = types.ints.between 192 832;
      default = 512;
      description = "Printable width in dots, divisible by eight.";
    };

    printerDpi = mkOption {
      type = types.ints.between 100 600;
      default = 180;
      description = "Actual vertical printer DPI.";
    };

    printerRotation = mkOption {
      type = types.enum [
        0
        180
      ];
      default = 180;
      description = "Receipt rotation in degrees.";
    };

    geoIpDatabase = mkOption {
      type = types.str;
      default = "/var/lib/GeoIP/GeoLite2-City.mmdb";
      description = "Local GeoIP database; missing lookups show Unknown.";
    };
  };

  config = mkIf cfg.enable {
    assertions = [
      {
        assertion = cfg.port != cfg.backendPort;
        message = "Print Me nginx and backend ports must differ.";
      }
      {
        assertion = lib.mod cfg.printerWidthDots 8 == 0;
        message = "Print Me printerWidthDots must be divisible by eight.";
      }
      {
        assertion = (cfg.tlsCertificate == null) == (cfg.tlsCertificateKey == null);
        message = "Print Me requires both TLS certificate paths or neither.";
      }
      {
        assertion = loopback || tls;
        message = "Print Me requires TLS for non-loopback nginx listeners.";
      }
      {
        assertion = !tls || lib.hasPrefix "https://" cfg.publicOrigin;
        message = "Print Me publicOrigin must use HTTPS when TLS is enabled.";
      }
      {
        assertion = cfg.tlsCertificateKey == null || !(lib.hasPrefix "/nix/store/" cfg.tlsCertificateKey);
        message = "Print Me TLS private keys must not be stored in the Nix store.";
      }
    ];

    users.groups.lp = { };

    systemd.services.print-me = {
      description = "Thermal printer web backend";
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];
      environment = {
        HOST = "127.0.0.1";
        PORT = toString cfg.backendPort;
        PUBLIC_ORIGIN = cfg.publicOrigin;
        TRUSTED_PROXY_IP = "127.0.0.1";
        PRINTER_DEVICE = cfg.printerDevice;
        PRINT_ENABLED = if cfg.enablePrinting then "1" else "0";
        PRINTER_WIDTH_DOTS = toString cfg.printerWidthDots;
        PRINTER_DPI = toString cfg.printerDpi;
        PRINTER_ROTATION = toString cfg.printerRotation;
        GEOIP_DB = cfg.geoIpDatabase;
      };
      serviceConfig = {
        ExecStart = "${cfg.package}/bin/print-me";
        DynamicUser = true;
        SupplementaryGroups = [ "lp" ];
        DevicePolicy = "closed";
        DeviceAllow = [ "${cfg.printerDevice} rw" ];
        NoNewPrivileges = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectControlGroups = true;
        RestrictSUIDSGID = true;
        RestrictRealtime = true;
        LockPersonality = true;
        RestrictAddressFamilies = [
          "AF_UNIX"
          "AF_INET"
          "AF_INET6"
        ];
        IPAddressDeny = "any";
        IPAddressAllow = [ "localhost" ];
        MemoryMax = "512M";
        MemorySwapMax = 0;
        TasksMax = 64;
        LimitCORE = 0;
        UMask = "0077";
        StandardOutput = "null";
        StandardError = "null";
        Restart = "no";
      };
    };

    services.nginx = {
      enable = true;
      appendHttpConfig = ''
        limit_req_zone $binary_remote_addr zone=print_me_requests:10m rate=20r/m;
        limit_conn_zone $binary_remote_addr zone=print_me_connections:10m;
      '';
      virtualHosts.print-me = {
        inherit (cfg) serverName;
        listen = [
          {
            addr = cfg.listenAddress;
            inherit (cfg) port;
            ssl = tls;
          }
        ];
        onlySSL = tls;
        sslCertificate = mkIf tls cfg.tlsCertificate;
        sslCertificateKey = mkIf tls cfg.tlsCertificateKey;
        extraConfig = ''
          access_log off;
          error_log /dev/null crit;
          client_max_body_size 3m;
          client_body_buffer_size 3m;
          client_body_timeout 10s;
          send_timeout 15s;
          limit_req zone=print_me_requests burst=10 nodelay;
          limit_req_status 429;
          limit_conn print_me_connections 4;
          limit_conn_status 429;
          ${trustedNetworks}
          ${lib.optionalString (cfg.trustedProxyNetworks != [ ]) ''
            real_ip_header X-Forwarded-For;
            real_ip_recursive on;
          ''}
          ${lib.optionalString tls "ssl_protocols TLSv1.2 TLSv1.3;"}
        '';
        locations."/" = {
          proxyPass = "http://127.0.0.1:${toString cfg.backendPort}";
          extraConfig = ''
            proxy_http_version 1.1;
            proxy_request_buffering off;
            proxy_buffering off;
            proxy_cache off;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For "";
            proxy_set_header Connection close;
            proxy_connect_timeout 3s;
            proxy_send_timeout 15s;
            proxy_read_timeout 45s;
          '';
        };
      };
    };
  };
}
