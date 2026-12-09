# TITIAN operator web UI — Phase 2, step 4

Titian operator web UI (BRAS): login, Dashboard, Active Sessions (live bandwidth,
sorted by highest usage), Clients, NAS, Audit Log, Users & Roles.
**No Finance menu.**

## Stack (settled decisions)

Python 3 stdlib ONLY + sqlite3, server-side rendered, small vanilla JS
(5-second auto-refresh + reason modal). Reasons: the titian-api precedent +
`titian-ipoe-acct.py` (stdlib only, no build step), simplest to maintain
on host 84, and its API contract is identical, so a port to the myRadDASH
stack (Next.js) can still be done later without changing the API.

## Binding principles

- Single-engine: the web NEVER touches mpd5/BIRD/pf directly —
  only titian-api, from the SERVER SIDE (tokens never reach the browser).
- NAS tokens: file `data/nas-tokens.conf` mode 600 (`name <token>`),
  written via the admin UI / CLI. The DB only stores references + flags.
- titian-api self-signed TLS: accepted ONLY with a per-NAS SHA-256
  fingerprint pin. No fingerprint → connection refused. The
  `tls_insecure_lab` exception is for the lab ONLY — do not use it in production.
- Kick/Isolate/Unisolate: a reason is mandatory (1–200 characters), recorded in the
  audit log. The audit log CANNOT be deleted by anyone (no delete endpoint).
- Isolate = dst-nat TCP 80 AND 443 to the isolate web (web server port, 80),
  without blocking 443; dummynet is NOT changed. The default isolate web is still
  placeholder `203.0.113.10:80` (TEST-NET-3) — not yet decided by the user.

## Run locally

```sh
python3 titian-web.py check --data ./data
python3 titian-web.py create-admin --username admin   # password dicetak SEKALI
python3 titian-web.py serve --data ./data --port 9091
# buka http://127.0.0.1:9091/login
```

titian-api TLS fingerprint (to fill in on the NAS menu):

```sh
python3 titian-web.py fetch-fingerprint --url https://10.0.0.1:8443
```

## Tests (mock)

```sh
python3 test-web.py   # butuh mock titian-api di ../mock/ ; hasil di test-web-log.txt
```

## Deploy (host 84)

```sh
docker build -t titian-web:1.0.0 .
docker run -d --name titian-web --restart unless-stopped \
  -v /opt/titian-web/data:/data -p 0.0.0.0:9091:9091 titian-web:1.0.0
docker exec titian-web python3 /app/titian-web.py create-admin --username admin
# password admin dicetak SEKALI di output exec — simpan, lalu jangan dicatat lagi
```

Persistent data in `/opt/titian-web/data` (`titian-web.db` + `nas-tokens.conf`
mode 600). Backup: copy that data directory.
