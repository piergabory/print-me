# Print Me

An in-memory, ESC/POS thermal printer web page with a dithered preview. The image, text, IP address, approximate country and browser are printed, followed by a full-cut command. Jobs, duplicate hashes and IP cooldowns are never saved; protections reset on restart.

## NixOS

Import `nixosModules.default` from this flake and enable the service:

```nix
imports = [ inputs.print-me.nixosModules.default ];
services.print-me.enable = true;
```

nginx serves `http://localhost:9929`; the backend stays on loopback. Printer geometry, origin, listen address, TLS certificates and GeoIP database are configurable under `services.print-me`.

For public access, configure HTTPS and the exact `publicOrigin`. Trust forwarding headers only from known proxies; disable upstream logs, body spooling, core dumps and swap. Local users can impersonate the proxy and must be trusted. The 20 cm limit includes a 1.5 cm tear zone and depends on correct printer DPI and ESC/POS behavior, including any paper feed performed by the cutter.

Run checks with `nix develop`, `npm ci`, `npm run lint`, and `npm test`.

## License

The project is licensed under [AGPL-3.0-only](LICENSE). Bundled fonts have a [separate license](static/fonts/LICENSE).
