# Print Me

An in-memory ESC/POS thermal printer API with a dithered preview. The image, text, approximate city, region and country, and preview timestamp (ISO 8601 in UTC) are printed, followed by a full-cut command. Location comes from a local GeoIP database and never includes a street address. Jobs, duplicate hashes and IP cooldowns are never saved; protections reset on restart.

Each IP can print five different messages within a 24-hour window before a
60-second cooldown starts. Each subsequent print in that window doubles the
cooldown, up to 24 hours. Duplicate messages are rejected globally.

## NixOS

Import `nixosModules.default` from this flake and enable the service:

```nix
imports = [ inputs.print-me.nixosModules.default ];
services.print-me.enable = true;
```

nginx serves the API at `http://localhost:9929`; the backend stays on loopback. Printer geometry, origin, listen address, TLS certificates and GeoIP database are configurable under `services.print-me`.

For public access, configure HTTPS and the exact `publicOrigin`. Trust forwarding headers only from known proxies; disable upstream logs, body spooling, core dumps and swap. Local users can impersonate the proxy and must be trusted. The 20 cm paper limit includes a visible 5 mm cut margin and an additional 20 mm feed for the assumed print-head-to-cutter distance. The preview excludes the additional feed. The actual cut position depends on the printer's geometry and any feed performed by the cutter itself; a printer with a larger offset may require additional feed.

The frontend lives in the [pierr.re website repository](https://github.com/piergabory/website).
Proxy `/api/` from the website to the service, preserving the request path and
the browser's `Origin`. Set `publicOrigin` to the website's origin.

Run checks in `nix develop` with `ruff check .`, `ruff format --check .`, and
`python3 -B -m unittest discover -s tests -v`.

## License

The project is licensed under [AGPL-3.0-only](LICENSE).
