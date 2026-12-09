# Titian CLI — source

The Titian/klish source that the `net/titian` port installs into `/opt/titian/` on the
BSDRP image. These are the same files that the port vendors as its payload — but
here as standalone files, so they can be read, reviewed, and edited
without having to extract the shar.

## Contents

- `tree/` — 36 klish command-definition XML files.
  Installed into `/opt/titian/etc/clish-en/` on the image. Covers: core commands
  (`startup.xml`, `enable-mode.xml`, `configure-mode.xml`, `conf-commit.xml`),
  BIRD routing (`bird.xml`, `en-show-routing.xml`), FRR (`conf-frr.xml`),
  pf firewall/NAT (`conf-fw.xml`), dummynet limiter (`traffic-shape.xml`),
  PPPoE (`conf-pppoe.xml`), WireGuard (`conf-wireguard.xml`),
  monitoring (`conf-monitoring.xml`), interface/route/system
  (`conf-if-*.xml`, `conf-route*.xml`, `conf-sys*.xml`, `en-show*.xml`,
  `conf-serv-ssh.xml`, `ping.xml`, `types*.xml`, `common.xml`).
- `sbin/` — 24 backend scripts (POSIX sh) invoked by the XML.
  Installed into `/opt/titian/sbin/` on the image. Examples: `titian-bird.sh`,
  `titian-frr.sh`, `titian-fw.sh`, `titian-traffic-shape.sh`,
  `titian-pppoe.sh`, `titian-wireguard.sh`, `titian-monitoring.sh`,
  `titian-commit.sh`, `titian-route.sh`, `titian-if.sh`.

## Relationship with the port (shar)

The `net/titian` port lives in `files/BSDRP/patches/ports.titian.shar`. That shar
vendors the **same** XML + sbin files as the port payload — when BSDRP is built,
the Makefile extracts the shar into a local port, and the port then installs
these files into `/opt/titian/` on the image.

**If you edit the XML/sbin here, the shar falls behind.**
For the build to use the latest version, also update
`files/BSDRP/patches/ports.titian.shar` (rebuild the shar from this source),
or note in the commit message that the shar needs to be rebuilt from `titian/`.

## Versions

- klish upstream: **2.2.5** (not "0.2.0" — that is an old BSDRP image label).
- Titian package: **0.1.0**.
- There is **no** official FreeBSD `net/titian` port — this is a local port
  built in-house in the BSDRP repo (not submitted to FreeBSD ports).
  The MAINTAINER in the port is still a placeholder (`titian@bsdrp.local`) — change it
  before submitting anywhere.
