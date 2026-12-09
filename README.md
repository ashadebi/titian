# Titian

Vendor-style CLI (Cisco/Junos) on top of klish + BIRD for routers —
running on **Debian (Linux)** as well as **FreeBSD/BSDRP**.

- **Branch `bsdrp`**: normal Titian for the official BSDRP image (FreeBSD),
  `titian` package 0.1.1 (released 24 Nov 2026), **without API**.
  Read the `README.md` on that branch.
- **Branch `titian-api`**: follow-on version of `bsdrp` with HTTP+JSON API
  (94 v1 endpoints) + operator web UI for BRAS enabled.
  Release candidate 0.1.2, not yet released.
- This `main` branch holds lab documents — active Titian work lives in
  `bsdrp` and `titian-api`.
