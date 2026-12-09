# BSDRP + Titian — branch `titian-api`

Patches + extra files for installing **Titian/klish** into the official **BSDRP**
image (FreeBSD), **plus an HTTP+JSON API + operator web UI** for BRAS.
This branch is NOT a BSDRP fork — it contains only the changes (patches) and
new files needed so that an official BSDRP checkout can be built into a
BSDRP+Titian image. Code/text only, **no binaries** (no built `.img`, `.img.xz`,
`.pkg`).

> **FreeBSD/BSDRP only.** The Linux/Debian variant (`.deb`) is postponed — decision
> of 24 Nov 2026, to be done later. Do not look for a `.deb` on this branch.

> **Release candidate 0.1.2 — NOT YET RELEASED.** The release is held until the API is
> fully finished. What has been released is still 0.1.1 (branch `bsdrp`).

- Official BSDRP: https://github.com/ocochard/BSDRP (HEAD used by this patch:
  `c3d134a`, 23 Oct 2026, BSDRP 2.4 WIP)
- Titian/klish: klish upstream **2.2.5**, Titian package **0.1.1** (released,
  branch `bsdrp`) + API on this branch (candidate **0.1.2**)
- Status: CLI + BIRD verified (build #10, 11 Nov 2026); API +
  web UI verified in a bhyve guest (mock + live PPPoE + isolate
  redirect E2E, 24–25 Nov 2026).

## Quick usage

```sh
# 1. Clone BSDRP resmi
git clone https://github.com/ocochard/BSDRP.git
cd BSDRP

# 2. Ambil branch ini (berisi patch + file tambahan)
git clone -b titian-api https://github.com/ashadebi/titian.git bsdrp-titian

# 3. Terapkan patch + salin file baru ke checkout BSDRP
chmod +x bsdrp-titian/apply.sh   # bit executable tidak terbawa push GitHub;
                                 # atau jalankan: sh bsdrp-titian/apply.sh ...
./bsdrp-titian/apply.sh /path/ke/BSDRP

# 4. Build image seperti biasa (lihat docs/INSTALL.md)
```

`apply.sh` is safe to re-run (already-applied patches are
skipped, files are re-copied with identical contents).

## HTTP+JSON API — titian-api

The `titian-api.py` daemon (Python 3 stdlib ONLY, no pip dependencies) on the
BSDRP router. Used by the operator web UI and myRadDASH to view active
sessions, kick, and isolate users from a browser — without having to understand
FreeBSD/klish. Full details: `doc/titian-api.md` (ID) /
`doc/titian-api-en.md` (EN).

- **Expose**: HTTPS, `https://<management-IP>:8443` (default port 8443).
  The daemon only binds to the IP written in the config — `0.0.0.0` is **rejected**
  at start. Open TCP 8443 in pf from the hosts allowed in (e.g. the
  myRadDASH host) — the daemon does not open pf itself.
- **Auth**: bearer token per NAS. Tokens are created once with
  `service titian-api gentoken` (shown only in the root admin terminal),
  stored in `/usr/local/etc/titian-api.conf` (mode 600). No token
  → 401, wrong token → 403. Tokens are never returned by the API.
- **TLS**: a self-signed certificate is generated automatically on first run
  (`/etc/titian/*.pem`, mode 600). A proper certificate + fingerprint pinning
  is still TODO.
- **Standard JSON format** (usable by other developers):
  success `{ "status": "ok", "data": {...}, "meta": {...} }`;
  failure `{ "status": "error", "data": null,
  "error": { "code": "STABLE_CODE", "message": "..." } }`.
  Every response is `Content-Type: application/json; charset=utf-8`,
  snake_case, numbers stay numbers, timestamps are ISO 8601 UTC, lists carry
  `meta` (`total`, `sort`, `limit`/`offset`). Versioning in the path
  (`/api/v1/`). Stable error codes: `unauthorized`, `forbidden`,
  `not_found`, `validation_error`, `internal_error`.
- **Single-engine**: the API never touches mpd5 / BIRD / pf /
  dummynet directly — every operation goes through the SAME backend scripts
  used by klish `ACTION`s.
- **Nothing extra needs installing on BSDRP** — Python 3.12
  is already in the image, and the daemon serves HTTPS itself (no nginx/DB).
  After `pkg add`: `gentoken` → fill in the config (management bind IP,
  port 8443, isolate-web `103.50.129.84:80`) → `service titian-api start`
  + `enable`.

### Endpoints (94, `/api/v1/`)

| Group | Endpoints (summary) |
|---|---|
| Health / NAS | `GET health`, `GET nas/status`, `GET system/version` |
| BRAS sessions | `GET sessions` (PPPoE+IPoE, live rx/tx bandwidth in bps, sorted by highest usage), `GET sessions/:id` |
| Write actions | `POST sessions/:id/disconnect` (kick), `POST sessions/:id/isolate`, `POST sessions/:id/unisolate` — `reason` mandatory |
| System | `GET system`, `memory`, `processes`, `connections`, `storage`, `sysctl`, `logins`, `hardware` |
| Service & config | `GET services`, `services/:name`, `config/running`, `config/startup`, `checkpoints` |
| Interfaces & network | `GET interfaces`, `interfaces/:name`, `interfaces/:name/tuning`, `neighbors`, `bridges`, `vxlan`, `vxlan/:name`, `routes`, `routing`, `routing/static` |
| BIRD | `GET bird/bgp`, `bird/bgp/summary`, `bird/protocols`, `bird/protocols/:name`, `bird/routes`, `bird/routes/stats`, `bird/status`, `bird/symbols`, `bird/tables`, `bird/global`, `bird/interfaces` |
| Routing protocols | `GET ospf` (+ interfaces/neighbors/state/topology/lsadb), `rip` (+ interfaces/neighbors), `bfd`, `bfd/sessions`, `rpki`, `babel`, `direct`, `pipe`, `device`, `kernel`, `l3vpn`, `mrt`, `bmp`, `aggregator`, `radv` |
| FRR | `GET frr`, `frr/bgp`, `frr/bgp/summary`, `frr/ospf`, `frr/ospf/neighbors`, `frr/routes`, `frr/version` |
| Firewall | `GET firewall`, `firewall/filter`, `firewall/nat`, `firewall/isolated` |
| WireGuard | `GET wireguard`, `wireguard/:name` |
| Traffic-shape | `GET traffic-shape`, `profiles`, `profiles/:name`, `pipes`, `queues`, `rules`, `sched`, `statistics` |
| PPPoE / IPoE | `GET pppoe`, `pppoe/users`, `ipoe`, `ipoe/leases`, `ipoe/blocked` |
| Monitoring | `GET monitoring`, `monitoring/bandwidth` |

Write endpoints remain only 3 (disconnect/isolate/unisolate). All other CLI
menus are exposed as GET (read-only); write candidates are documented
as proposals, not implemented. Isolate = dst-nat TCP 80 **and**
443 to the isolate web on port 80 (`103.50.129.84:80`) — HTTPS clients receive
a plain HTTP response (a design consequence, not a bug).

## Operator web UI

`web/titian-web.py` (Python 3 stdlib + sqlite3, server-side rendered) —
operator dashboard on the myRadDASH host, port 9091. Local accounts
(PBKDF2-HMAC-SHA256), admin vs operator roles (operators only see their
assigned NAS), Active Sessions (live bandwidth, sorted by usage, 5-second
auto-refresh, mandatory reason modal for Kick/Isolate), Clients, NAS (connection
test, TLS fingerprint pin), Audit Log (no delete button). No Finance menu.
The web only calls titian-api from the server side — tokens never reach
the browser. Details: `web/README.md`, operator guide at
`workspace/goals/titian-router-cli-and-web-dashboard/files/panduan-operator-titian.md`.

## Changes from branch `bsdrp`

This branch = `bsdrp` @ `29225eb2` (0.1.1) + the following 10 commits (18 files:
13 new, 5 changed):

- **API daemon** (`titian/sbin/titian-api.py`, new): 94 v1 endpoints,
  HTTPS 8443, bearer token, standard JSON envelope, rate-limit 60,
  secret redaction from responses.
- **rc.d** (`files/BSDRP/Files/usr/local/etc/rc.d/titian-api`, new):
  `gentoken` / 0-second start / correct status (fix for the `daemon(8)` supervisor
  holding SSH stdio).
- **Backends**: `titian-pppoe.sh` (+`sessions-detail`),
  `titian-fw.sh` (+`isolate`/`unisolate`/`show-isolated`, state
  `/usr/local/etc/isolated.conf`), `titian-sys.sh` (system endpoints).
- **klish XML**: `titian/tree/conf-pppoe.xml`, `conf-fw.xml`
  (API commands in the CLI).
- **Documents**: `doc/titian-api.md` + `doc/titian-api-en.md`,
  `doc/titian-api.conf.example` (final isolate-web `103.50.129.84:80`),
  `doc/CHANGELOG.md` (0.1.2, status still open).
- **Operator web UI** (`web/`, new): `titian-web.py`, `Dockerfile`,
  `static/style.css`, `README.md`, `test-web.py`.
- **Port**: `TITIAN_SBIN` 67→68, pkg-plist 164→165 files (CHANGELOG included
  in the `.pkg` at `/opt/titian/share/doc/titian/CHANGELOG.md`).

What did NOT change from `bsdrp`: klish CLI (59 XML / 2173 commands),
BIRD/FRR/pf/dummynet, the 12-file BSDRP patch, image n314296.

## Branch contents (outside the API — same as `bsdrp`)

| Path | Contents |
|---|---|
| `apply.sh` | Install script: apply patches + copy `files/` into the BSDRP checkout |
| `patches/bsdrp-titian.patch` | Diff of the 12 changed files vs official BSDRP `c3d134a` (35 KB, 859 lines) |
| `files/BSDRP/patches/ports.titian.shar` | Local `net/titian` port (text shar) — port payload = Titian XML + sbin |
| `titian/tree/` | 59 klish command-definition XML files → `/opt/titian/etc/clish-en/` |
| `titian/sbin/` | 68 backend scripts → `/opt/titian/sbin/` (including `titian-api.py`) |
| `titian/README.md` | Source notes + relationship with the port shar |
| `docs/INSTALL.md` | Full install/deploy guide (from the build #10 experience) |

## Hard rules

- **BIRD and FRR MUST NOT be active at the same time** — klish detects + hard-blocks
  it at commit (verified both ways).
- **VPP SKIP** — does not run properly on FreeBSD (the `#net/vpp` line was removed).
- **wg-easy NOT POSSIBLE** (needs Docker) — native WireGuard via klish.
- **VXLAN multicast end-to-end NOT YET PROVEN** — do not claim it.
- There is **no** official `net/titian` port — this is a local port. MAINTAINER is still
  a placeholder (`titian@bsdrp.local`); do not submit to FreeBSD before replacing it.
- API: token per NAS, config mode 600, self-signed TLS (proper cert TODO),
  pf opens TCP 8443 only from the hosts allowed in.

Full details: `docs/INSTALL.md` · API: `doc/titian-api.md` ·
CHANGELOG: `doc/CHANGELOG.md`.
