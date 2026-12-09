# BSDRP + Titian — branch `bsdrp`

Patches + extra files for installing **Titian/klish** into the official **BSDRP**
image (FreeBSD). This branch is NOT a BSDRP fork — it contains only the changes
(patches) and new files needed so that an official BSDRP checkout can be built into
a BSDRP+Titian image. Code/text only, **no binaries** (no built `.img`, `.img.xz`,
`.pkg`).

> **FreeBSD/BSDRP only.** The Linux/Debian variant (`.deb`) is postponed — decision
> of 24 Nov 2026, to be done later. Do not look for a `.deb` on this branch.

- Official BSDRP: https://github.com/ocochard/BSDRP (HEAD used by this patch:
  `c3d134a`, 23 Oct 2026, BSDRP 2.4 WIP)
- Titian/klish: klish upstream **2.2.5**, Titian package **0.1.1**
  (released 24 Nov 2026, tag `titian-bsdrp-0.1.1`)
- Status: **verified build #10** (11 Nov 2026, bird2 + bird3 images
  finished, dd to UFD + matching sha256 read-back, CLI tested on kopler);
  the 0.1.1 image was rebuilt 24 Nov 2026 (n314296, sha256 `db67b1ce…`) and
  re-burned to UFD with a matching read-back.

## Quick usage

```sh
# 1. Clone BSDRP resmi
git clone https://github.com/ocochard/BSDRP.git
cd BSDRP

# 2. Ambil branch ini (berisi patch + file tambahan)
git clone -b bsdrp https://github.com/ashadebi/titian.git bsdrp-titian

# 3. Terapkan patch + salin file baru ke checkout BSDRP
chmod +x bsdrp-titian/apply.sh   # bit executable tidak terbawa push GitHub;
                                 # atau jalankan: sh bsdrp-titian/apply.sh ...
./bsdrp-titian/apply.sh /path/ke/BSDRP

# 4. Build image seperti biasa (lihat docs/INSTALL.md)
```

`apply.sh` is safe to re-run (already-applied patches are
skipped, files are re-copied with identical contents). After applying,
`git status` in the BSDRP checkout shows 21 entries (12 modified +
9 untracked) — exactly the same as build #10.

## Branch contents

| Path | Contents |
|---|---|
| `apply.sh` | Install script: apply patches + copy `files/` into the BSDRP checkout |
| `patches/bsdrp-titian.patch` | Diff of the 12 changed files vs official BSDRP `c3d134a` (35 KB, 859 lines) |
| `files/` | 9 new files, at the same relative paths as in the BSDRP repo |
| `files/BSDRP/patches/ports.titian.shar` | Local `net/titian` port (text shar) — port payload = Titian XML + sbin |
| `files/BSDRP/Files/etc/pf.conf` | Base pf.conf (nat/rdr/firewall/traffic-shape anchors) |
| `files/BSDRP/Files/usr/local/etc/nfacctd.conf` + `rc.d/nfacctd` + `newsyslog.conf.d/nfacctd` | pmacct/nfacctd (the pmacct port ships no rc script) |
| `files/BSDRP/Files/usr/local/sbin/clear-logs` | `system logs clear` (only /var/log) |
| `files/BSDRP/Files/usr/local/share/info/.keep` | Empty placeholder directory (fix for indexinfo post-install) |
| `files/poudriere.etc/poudriere.d/BSDRP-pkglist.bird2` / `.bird3` | Pkglist per BIRD variant (switch `BIRD_VERSION`, default 2) |
| `titian/` | **Titian CLI source as standalone files** (not only inside the shar) |
| `titian/tree/` | 59 klish command-definition XML files → `/opt/titian/etc/clish-en/` |
| `titian/sbin/` | 67 backend scripts → `/opt/titian/sbin/` |
| `titian/README.md` | Source notes + relationship with the port shar |
| `docs/INSTALL.md` | Full install/deploy guide (from the build #10 experience) |
| `docs/titian-bsdRP-feature-list.md` | Titian feature list for BSDRP (port specification) |

## What the patch changes (12 files)

- **Brand/boot**: red-white router logo (18 rows × 36 columns), menu title
  `BSDRP - bsdrp.ashadebi-kopler.net`. **The `Version: n314296` line was REMOVED
  from the banner** (user decision, 11 Nov).
- **Default services**: only **em0 10.9.8.7/24 + sshd + Titian/klish** are
  on. bird, FRR, VPP, pimd OFF; monitoring (snmpd, node_exporter,
  bird_exporter, nfacctd) OFF — can be turned ON via klish if needed.
- **BIRD 2 vs 3**: `BIRD_VERSION` switch (default 2) in the Makefile; separate
  pkglist per variant; 4 image names suffixed `-bird${BIRD_VERSION}`;
  `net/bird2` removed from pkglist.common (replaced by per-variant files).
- **Kernel**: `device mlx4` + `device mlx4en` added; `device igb` removed
  (igb was merged into `em` since FreeBSD 12 — this is what made build 1 fail).
- **Packages**: +33 packages (nano, htop, net-snmp, node_exporter,
  prometheus-bird-exporter, dpdk, mpd5, etc.); `net/aquantia-atlantic-kmod`
  removed (no package for it); dnsdist removed (build failed).
- **Default config**: `rc.conf` (hostname `bsdrp.ashadebi-kopler.net`,
  em0 10.9.8.7/24, sshd/titian YES, the rest NO), `vendor.conf`
  (monitoring NO), `snmpd.conf` (SNMPv2c RO — change the `bsdrp-ro` community
  before exposing it), `BSDRPj-make.conf` + `BSDRPj-poudriere.conf`
  (build tuning: PARALLEL_JOBS=2, USE_TMPFS=no, llvm19/dpdk/libsoup3 fixes).
- **Image size**: 15 GB (`-s 15g`, fits a 16 GB UFD).

## Hard rules

- **BIRD and FRR MUST NOT be active at the same time** — klish detects + hard-blocks
  it at commit (verified both ways).
- **VPP SKIP** — does not run properly on FreeBSD (the `#net/vpp` line was removed).
- **wg-easy NOT POSSIBLE** (needs Docker) — native WireGuard via klish.
- **HTTP+JSON API + operator web dashboard are NOT included on this branch**
  — they live on the `titian-api` branch (release candidate 0.1.2).
- **VXLAN multicast end-to-end NOT YET PROVEN** — do not claim it.
- There is **no** official `net/titian` port — this is a local port. MAINTAINER is still
  a placeholder (`titian@bsdrp.local`); do not submit to FreeBSD before replacing it.

## Build #10 verification (already proven)

- bird2 image: `BSDRP-n314296-full-bird2-amd64.img`, 15,357,501,440 bytes,
  sha256 `64c5b2a0914c2d5f31b42470303b10616ae1670ce8536c96ac199a97d9744820`
- bird3 image: sha256 `892179d82b96e7c1ea43f6389b4700b8280cd83e9d6da55b0f7f99b096e8daf7`
- CLI verified on kopler: prompt `cli-kopler#`, zero XML parse errors
  (36 files), `show system/interfaces/routing/firewall/monitoring/traffic-shape`
  working, two-way mutual exclusion OK, `bird terminal` enters the sub-mode.
- DD to UFD (SanDisk Cruzer Blade 15.6 GB) + sha256 read-back **exactly matching**.
- bhyve boot verified (konfd+sshd start, em0 10.9.8.7, ping OK).
  Interactive CLI in the guest NOT yet tested — needs testing on real hardware.

## Release 0.1.1 (24 Nov 2026)

- Tag: `titian-bsdrp-0.1.1` — https://github.com/ashadebi/titian/releases/tag/titian-bsdrp-0.1.1
- Package: `titian-bsdrp-0.1.1.pkg`, 873,139 bytes,
  sha256 `a043c8b4270890aa586b91436bcdee75b57f03187c43e12821bccb7a9e0eb334`
- Contents: checkpoint fix (`end` terminator + rollback prune), updater resilient to
  compact GitHub JSON, VLAN parent auto-up, package name `titian`.
- Image rebuilt from this release (n314296): full `.img.xz`
  sha256 `09604f47db6a0aa48995a89a497c8740110295dec65520b50fc8a111978a8699`,
  uncompressed image sha256 `db67b1ce9d51ffa39e3311b930270c70ca76abb937e9d78cf48e3a803ad53dec`,
  UFD read-back exactly matching.

Full details: `docs/INSTALL.md` · features: `docs/titian-bsdRP-feature-list.md`.
