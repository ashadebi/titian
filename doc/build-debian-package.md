# Building the Titian .deb package (Debian 13)

This document describes how to build the `titian` Debian package from a
checkout of this repository. The package bundles the full main tree
(VXLAN, firewall, checkpoint/rollback, interface rename, tuning,
sysctl) plus BRAS (accel-ppp PPPoE/IPoE, isolate, RADIUS), the
titian-api HTTP daemon for Linux, and the isolir-web systemd unit —
not just the Fase 1 CLI.

## Build machine

Build on a **Debian 13 (trixie) amd64 lab machine** — a throwaway VM or
the `titian-debian` lab guest. Do **not** build on a production router:
`debian/build.sh` runs the installer **live** on the build machine
(it installs the tree under `/opt/titian` and restarts
`titian.service`), so the build machine ends up running the version it
just built. That is by design; the `.deb` itself is staged from source
afterwards, so it stays clean of live state and `.bak` files.

## Prerequisites

On the build machine, as root:

```sh
apt-get update
apt-get install -y gcc make pkg-config libexpat1-dev libreadline-dev \
    xz-utils dpkg-dev git
```

You also need:

- A checkout of this repository (branch `main`).
- The **klish 2.2.5 source tarball** (`klish-2.2.5.tar.xz`, upstream
  release). klish is pinned to 2.2.5 — the same tarball used for the
  0.1.0 and 0.2.0 packages. The lab keeps a copy; otherwise obtain it
  from the upstream klish 2.2.5 release and pass its path with
  `--klish-tar`.

## Build (one path)

There is exactly one build path. The primary command is:

```sh
sudo debian/build.sh --klish-tar /path/to/klish-2.2.5.tar.xz
```

Run it from the repository root. If the checkout came from a fresh
clone and the scripts are not executable yet, make them so first
(the executable bit is not preserved by every upload path):

```sh
chmod +x debian/build.sh debian/rules
```

The equivalent `dpkg-buildpackage`
entry point just forwards to the same script:

```sh
sudo debian/rules binary
```

Useful options (`debian/build.sh --help` is not implemented; these are
the only flags):

| Flag | Default | Meaning |
|---|---|---|
| `--src DIR` | parent of `debian/` | Repository checkout to build from |
| `--klish-tar FILE` | `/tmp/titian-build/klish-2.2.5.tar.xz` | klish 2.2.5 source tarball |
| `--out FILE` | `/tmp/titian_<version>_amd64.deb` | Output `.deb` (version is read from `debian/changelog`) |
| `--asn N` | `64512` | Default ASN seeded into `bird.conf` |

What the script does, in order:

1. Builds klish 2.2.5 (`./configure --prefix=/opt/titian`, `make`,
   `make install`).
2. Runs `install/titian-install.sh` live (old `/opt/titian` is backed
   up to `/opt/titian.bak-<timestamp>`).
3. Restores runtime state from that backup (`startup-config`,
   `checkpoints/`, `netstate/`, `bird-backup/`, sysctl files), so the
   build machine keeps its configuration.
4. Restarts `titian.service` and smoke-tests it (`show interfaces`,
   presence of the new tree XML and sbin backends).
5. Stages the `.deb` **from source** (not from the live install) and
   runs `dpkg-deb --build`, then verifies the contents (file count and
   the new tree/sbin files).

Per-step logs are in `/tmp/titian-build-020/*.log`. The script exits
non-zero on the first failing step and prints the relevant log tail.

## Output

On success:

```text
== BUILD DONE: /tmp/titian_0.3.1_amd64.deb ==
```

Verify the artifact before installing it anywhere:

```sh
ls -l /tmp/titian_0.3.1_amd64.deb
sha256sum /tmp/titian_0.3.1_amd64.deb
dpkg-deb --info /tmp/titian_0.3.1_amd64.deb
dpkg-deb --contents /tmp/titian_0.3.1_amd64.deb | wc -l
```

Expected (0.3.1): 473,808 bytes, 117 files,
`Depends: libexpat1, bird2, iproute2, procps, sudo, logrotate, python3`.

## Install

On the target Debian 13 machine (lab first, production only after the
lab regression passes):

```sh
sudo dpkg -i /tmp/titian_0.3.1_amd64.deb
```

`postinst` seeds `/etc/bird/bird.conf` from `debian/bird.conf.seed`
(only if the file has no Titian marker yet), parse-checks it with
`bird -p`, enables and starts `titian.service`.

Verify the install:

```sh
dpkg -l titian
systemctl status titian.service --no-pager
birdc show status
echo "show interfaces" | sudo titian
```

`dpkg -l titian` must show the version just built; `titian.service`
must be `active (exited)`; BIRD must be up with the expected
`router-id`.

## Versioning

- The package version comes from the first stanza of
  `debian/changelog` — that file is the single source of truth;
  `debian/build.sh` reads it and refuses to build if it cannot parse
  it. Bump the version only by adding a changelog entry.
- klish stays pinned to 2.2.5 until a deliberate upgrade (new tarball
  + full lab regression).
- `debian/control` lists the runtime dependencies
  (`libexpat1, bird2, iproute2, procps, sudo, logrotate`) and the
  build dependencies
  (`gcc, make, pkg-config, libexpat1-dev, libreadline-dev`).

## Troubleshooting

- `Error: klish tarball not found` — pass `--klish-tar` with the real
  path, or place the tarball at
  `/tmp/titian-build/klish-2.2.5.tar.xz`.
- `Error: run as root (sudo)` — the script needs root (it installs
  klish, runs the installer, and restarts the service).
- `Error: klish configure/make failed` — read the log the message
  names (`/tmp/titian-build-020/klish-*.log`); the usual cause is a
  missing `-dev` package from the prerequisites above.
- `Error: installer failed` — read `/tmp/titian-build-020/install.log`;
  the tail is printed by the script.
- `Error: konfd socket did not appear` — check
  `systemctl status titian.service` and
  `journalctl -u titian.service --no-pager | tail -30`.
- The build machine keeps a live install of the version just built. To
  go back, restore `/opt/titian` from the newest
  `/opt/titian.bak-<timestamp>` the installer created, then restart
  `titian.service`. To remove the package: `sudo dpkg -r titian`
  (`prerm` stops the service and clears the konfd socket first).

## Layout (packaging files)

| Path | Contents |
|---|---|
| `debian/build.sh` | The build + packaging driver (the only build path) |
| `debian/rules` | `dpkg-buildpackage` entry point; forwards to `build.sh`; `clean` removes the scratch dir |
| `debian/control` | Source + binary package metadata (deps, description) |
| `debian/changelog` | Version history; first stanza is the version built |
| `debian/postinst`, `debian/prerm` | Install/remove hooks (bird.conf seed, service handling) |
| `debian/titian.service` | systemd unit (`titian-boot.sh`, oneshot) |
| `debian/titian-bird` | logrotate config for `/var/log/bird/bird.log` |
| `debian/bird.conf.seed` | Seed `bird.conf` used by `postinst` |
| `install/systemd/titian-api.service` | systemd unit for the titian-api daemon (enabled, not auto-started — needs a token first) |
| `install/systemd/titian-isolir-web.service` | systemd unit for the isolir web page (enabled, not auto-started at install — retries until the PPPoE gateway IP exists) |
| `install/isolir/index.html` | Default ISOLIR page (installed only if none exists yet) |
| `sbin/titian-bras.sh`, `sbin/titian-api.py`, `sbin/isolir-web.py` | BRAS backend, API daemon, isolir web — staged explicitly by `build.sh` (the `.py` files are not covered by the `titian-*.sh` glob) |
