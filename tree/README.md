# titian-cli/tree — Titian tree XML (Phase 1)

Basis: **the rtcli-conf 1.1 XML supplied by the user, already running normally**.
Files and view hierarchy are kept; only the Phase 1 adjustments below were
changed. Do not rebuild the tree from scratch.

## Changes from rtcli (adaptation)

| File | Change |
|---|---|
| All `*.xml` | Path `/opt/rt` -> `/opt/titian` (new install prefix) |
| `enable-mode.xml` | The `bird` / `bird terminal` entries commented out in rtcli were **re-enabled** -> `bird-view` view |
| `bird.xml` | bird.conf path via a per-OS helper (`titian-bird.sh conf-path`); `more` -> `cat` (batch-safe); added `generate <section>` and `generate check <section>` |
| `types-dev.xml` | Before: `IFACE_DEV` + predictive Debian names (`enp1s0`, `eno`, `enx`); `IFACE_ANY` became the Linux+FreeBSD union (used for route targets). Since 2 Nov 2026: ONE unified PTYPE `IFACE_SYS` (valid-name charset, max 15 characters) for all system-interface parameters on both OSes; `IFACE_DEV`/`IFACE_ANY` removed; `IFACE_VLAN` (Linux) became parent-charset + VID 1-4094 |
| `types-ip6.xml` (new) | IPv6 PTYPEs: `IP6_ADDR`, `IP6_ADDR_MASK` (max prefix /128), `IP6_ADDR_ANY`; plus `IFACE_VLAN_FBSD`, `IFACE_LAGG` (`IFACE_DEV_FBSD` removed 2 Nov 2026 — replaced by `IFACE_SYS`) |
| `startup.xml` | Banner via `titian-sysinfo.sh`; interface list (`Get_if_*`) via `titian-if-list.sh` (Linux /sys, FreeBSD ifconfig); added `Get_if_lagg` |
| `en-show.xml` | `show ip route`/`show interfaces`/`show interfaces ethernet`/`show ip neighbor`/`show service` via per-OS helpers; `show interfaces` now displays **inet6** (rtcli deliberately dropped it); added `show ipv6 route`; `more` -> `cat`; show vlan/bonding commands split into their own files (see below) |
| `en-show-if-vlan.xml`, `en-show-if-bond.xml` (split out) | Contents of `show interfaces vlan`/`bonding` from rtcli's `en-show.xml`, no behavior change; installed on Linux only |
| `en-show-if-vlan-fbsd.xml`, `en-show-if-lagg.xml` (new) | FreeBSD equivalents (names `vlan<N>`, `lagg<N>`); installed on FreeBSD only |
| `conf-if-eth.xml`, `conf-if-vlan.xml`, `conf-if-bond.xml`, `conf-if-lo.xml` | Added `ipv6 address` + `no ipv6 address`; `ip address`/`no ip address`/`ipv6 address` via `titian-if.sh` (reason: the /31 + peer + persist logic cannot be inline); `titian-persist.sh` hook (mark/sync/drop); `no ip address` on lo now removes exactly the named address (rtcli: flushed everything — fixed, noted) |
| `conf-if-eth-fbsd.xml`, `conf-if-vlan-fbsd.xml`, `conf-if-lagg-fbsd.xml`, `conf-if-lo-fbsd.xml` (new) | FreeBSD equivalents, structure copied from the Linux files: `ifconfig` instead of `ip`; vlan = `interface vlan <id> <parent>` (not `parent.tag`); bonding -> `lagg` + `laggport`; `ipv6 address` **without** a peer parameter (gated, see below) |
| `conf-route.xml` | Unchanged (Linux, `ip route`) |
| `conf-route-fbsd.xml` (new) | FreeBSD equivalent (`route(8)`); installed on FreeBSD only |
| `conf-route6.xml` (new) | The `ipv6 route` / `ipv6 default-gateway` / `ipv6 route blackhole` family via `titian-route.sh` (both OSes) |
| `conf-sys.xml`, `conf-serv-ssh.xml` | Hostname/timezone/ssh via `titian-sys.sh` (per-OS branch); sshd_config backup kept (`-save-titian`) |
| `conf-sys-dns.xml` | Unchanged (edits `/etc/resolv.conf` directly; Debian systemd-resolved caveat, see below) |
| `en-show-hw.xml` | Non-portable commands (`free`, `lscpu`, `lspci`, `dmidecode`, `netstat`, `ps axf`) via `titian-sys.sh`; the `|less` pager removed (batch-safe) |
| `ping.xml` (+ non-root) | IPv6: `ping6` -> `ping -6`, `traceroute6` -> `traceroute -6` (the `ping6`/`traceroute6` binaries no longer exist in newer iputils or FreeBSD) |
| `tree-nonroot/*` | Paths adjusted; `lastlog` given a `last` fallback (FreeBSD has no `lastlog`) |

## New commands (tuning, 30 Oct 2026 — not Phase 1)

- `system sysctl <key> <value>` + `no system sysctl <key>` +
  `show system sysctl` — persistent sysctl (Linux
  `/etc/sysctl.d/99-titian.conf`, FreeBSD `#-TITIAN-#` block in
  `/etc/sysctl.conf`); `no` restores the value before the first set
  (`sysctl.titian.prev` file).
- `mtu`/`no mtu`, `qlen`/`no qlen` (Linux only), `options` view +
  `no` form for tso/gro/lro/gso/rx/tx/sg/rx-usecs/adaptive-rx —
  via `titian-tune.sh` (state `<iface>.tuning` + prev
  `<iface>.tuning.prev`); mirror: Debian networkd `[Link]`,
  FreeBSD rc.conf suffix; boot runs `apply-all` after
  replay. FreeBSD only tso/lro/rx/tx (ifconfig); the rest are rejected.
- `show interfaces tuning <iface>` — live values + the meaning of each value
  (a `*` mark = recorded by Titian).
- Read-only tool `titian-tune-recommend.sh` (wrapper
  `/usr/local/bin/titian-tune-recommend`): per-interface recommendations
  + exact CLI commands, default router profile.
- `speed <value> [duplex <full|half>]` + `no speed` (Linux only,
  1 Nov 2026 — closing the LACP §16.6 guide gap): live ethtool +
  readback, running-config persistence + `<iface>.tuning` +
  `.tuning.prev`, boot apply-all; bond membership recorded
  `<slave>.bond` (`bond-group`/`no bond-group` in
  `titian-persist.sh`) + `attach-bond` after every sync +
  `apply-bond` last in `titian-boot.sh` (networkd
  drops slaves on reconfigure — a bond is not a NetDev, `Bond=`
  is ignored; see guide §15.5/§16.8).
- **Tree deployment MUST be per-OS** (COMMON + LINUX_ONLY / FBSD_ONLY):
  copying foreign files to another guest breaks the tree (`Duplicate COMMAND`,
  proven 30 Oct 2026).

## New commands (checkpoint + rollback, 2 Nov 2026)

- `checkpoint save <name>` / `checkpoint list` (+ `show
  checkpoints`) / `checkpoint delete <name>` / `rollback
  <name>` / bare `rollback` (exec view) — named save points
  + PERSISTENT rollback (writes startup-config, restarts the service,
  `birdc configure`). Snapshots in
  `/opt/titian/etc/checkpoints/<name>/` (running-config without
  timestamps + bird.conf + bird.d + netstate + sysctl + meta);
  `save` also writes a hidden `.last-save` point for
  bare rollback. Details + evidence + the enp1s0 mirror incident +
  prune-order lessons: guide §18. New files
  `en-checkpoint.xml` (COMMON) + `sbin/titian-checkpoint.sh`;
  the `sync_debian` guard in `titian-persist.sh` (do not create a mirror
  for an interface with no Titian state).

## New commands (unified PTYPE + rename, 2 Nov 2026)

- Unified interface PTYPE `IFACE_SYS` (COMMON, both OSes): valid
  interface-name charset (max 15 characters, no `/`, spaces,
  `:`, leading `.`/`-`) — replacing the per-OS name patterns
  (`IFACE_DEV`/`IFACE_DEV_FBSD`/`IFACE_ANY` removed). Interface
  existence is checked by the ACTION helper (loud failure + a
  `show interfaces` hint, no state change). The `eth`
  completion category in `titian-if-list.sh` is now exclusion-based (all system
  interfaces except lo + Titian bond/lagg/vlan/vxlan objects + dotted
  names on Linux), so renamed interfaces DO appear in
  completion. Speed Roman-numeral model (`e` = Ethernet): xe = 10G,
  xxve = 25G, xle = 40G (user request), le = 50G, ce = 100G,
  cce = 200G, cde = 400G (model extension). Titian-made objects
  (bond/vxlan/lagg/vlan) keep Titian name PTYPEs — renaming a
  Titian object at the OS level is not a supported operation.
- `rename <old> <new>` (exec view, [L+F]) — rename a system interface
  + migrate Titian state (netstate, mirrors, startup-config
  including the interface section, `laggport`, VLAN parent tokens, route
  dev, vxlan group dev) + service restart. PERSISTENT across
  reboot: Linux `.link` (match MAC → Name), FreeBSD
  `ifconfig_<source>_name` in the `#-TITIAN-RENAME-#` rc.conf block.
  Loud-failure validation: the old name must exist, the new one must pass `IFACE_SYS` +
  be unused, object/loopback/dotted namespaces rejected, live
  state not yet `save`d rejected ("save first"). Do NOT rename
  management/production interfaces. Details + evidence + limits (PTY, intermittent
  FreeBSD vlan): guide §19. New files `en-rename.xml`
  (COMMON) + `sbin/titian-rename.sh`.

## New commands (VXLAN, 1 Nov 2026 — not Phase 1)

- `interface vxlan <vxlan[N]>` (`configure-vxlan-view` /
  `configure-vxlan-fbsd-view`) + `vni <1-16777215>` +
  `local <VTEP>` + `remote <peer-VTEP>` (unicast) OR
  `group <mcast> dev <iface>` (multicast) + `dstport` +
  `mtu` + `ip address` + `ipv6 address` (FreeBSD: no peer) +
  full `no` forms + `show interfaces vxlan [<name>]` —
  via `titian-vxlan.sh` (state `<iface>.vxlan`).
- Model: every change of vni/local/remote/group/dstport = recreate
  the interface from netstate (Linux: id/dstport cannot be changed
  live; FreeBSD: no -vxlan* negation; FreeBSD dstport stays
  4789, other values are rejected). Addresses are restored from
  `<iface>.addr`, MTU from `<iface>.tuning`, up-state restored.
  Stable MAC per name in the lab (proven delete+recreate +
  reboot). Mirror: Debian `00-titian-<iface>.network`, FreeBSD
  rc.conf `#-TITIAN-#`; boot: kldload if_vxlan before replay
  (FreeBSD) + `apply-vxlan` after `apply-bond`.
  `drop-if` also deletes `<iface>.vxlan`.
- Per-OS deployment: Linux `conf-if-vxlan.xml` +
  `en-show-if-vxlan.xml`; FreeBSD `conf-if-vxlan-fbsd.xml` +
  `en-show-if-vxlan-fbsd.xml`; COMMON `types-dev.xml`
  (IFACE_VXLAN, VNI_ID, DSTPORT) + `startup.xml`
  (Get_if_vxlan). Details + evidence: guide §17.

## New commands (Phase 1)

- `ip address <A.B.C.D/M> [peer <peer-IP>]` — in all if-views (eth/vlan/bond/lo/lagg).
  MikroTik/PPP-style custom PtP: `ip address 103.50.128.1/32 peer 10.10.10.10`
  (the bare-IP form without `/prefix` is also accepted since the validator fix,
  see below). Translation: Linux `ip addr add <local> peer <peer>`;
  FreeBSD **/32 local + `route add -host <peer> -iface <iface>`**
  (not ifconfig destination-address — proven to be silently ignored
  on broadcast Ethernet interfaces, see "E2E fixes").
- `ipv6 address <addr/M>` — in all if-views (Linux: `ip -6`; FreeBSD: `ifconfig inet6`).
  IPv6 peer only on Linux (FreeBSD: the command has no peer parameter — gated).
- `ipv6 route`, `ipv6 default-gateway`, `ipv6 route blackhole` (+ `no` forms).
- `bird terminal` -> `generate <section>` / `generate check <section>`
  (section: function, filter, protocol, static, bgp, ospf).
- `show ipv6 route`, `show interfaces lagg` (FreeBSD), `show interfaces vlan` (FreeBSD).

## IP-conserving addressing (mandatory Phase 1 requirements)

- **/31 (RFC 3021)**: the old PTYPE validator already allowed /0–/32, so
  /31 was never rejected by the parser. Execution: Linux **without** `brd +`
  (the kernel handles /31 as two hosts); FreeBSD `ifconfig .../31`
  as-is. Live test on both VMs: set /31 -> shows in show +
  a connected /31 route is formed.
- **PtP**: 1 public IP per link (compare /30, which wastes 2 of 4
  addresses on network+broadcast; /31 uses 2 of 2).
- **CONFIG peer verification note: PROVEN RESTORED (28 Oct, both VMs).**
  `save` stores the full line including the peer (`ip address 203.0.113.77
  peer 10.44.55.66`) because `splitter="false"`, and boot-style
  replay restores the address + (FreeBSD) the host route to the peer. A bare-CONFIG
  pivot is NOT needed.

## E2E fixes (found during CLI testing, all fixed in tree/scripts)

- **IPv6 parent:** klish demands every progressive prefix be defined —
  `ipv6 address`/`show ipv6 route` failed because the bare `ipv6`
  /`show ipv6` parents did not exist. Added help-only parent commands in all
  if-views + configure-view + enable-view (same pattern as the existing `ip` parent).
- **Predictive IFACE_VLAN:** added `enp/eno/enx` to `IFACE_VLAN` +
  `IFACE_ANY` (previously only `eth/ens/ge/xe`).
- **Networkd vs netplan:** Titian's `20-` files lose lexically to
  `10-netplan-id0.network` → use `00-titian-*.network`; `mark-if`
  added to `interface ethernet` (previously only vlan/bond/lo).
- **Bare-IP PtP validator:** new ptype `IP_ADDR_MASK_OPT` (types-dev)
  + `IP6_ADDR_MASK_OPT` (types-ip6): IP + optional `/prefix` (bare =
  /32 v4, /128 v6). Used for the `ip` parameter of `ip/ipv6 address` + `no`
  in all if-view files (not on routes — routes still require CIDR).
- **state_del last line:** `grep -v ... && mv` fails when the file
  contains only the deleted line (grep exits 1) → `;` + `|| true`.
- **FreeBSD PtP (mechanism correction):** ifconfig destination-address
  is silently ignored on broadcast Ethernet (result: broadcast=local,
  no route, 100% ping loss). Correct mechanism: `/32` + host route
  via interface; the `route get` guard is not valid (default-route
  fallback) → delete first, then add. rc.conf persistence: `ifconfig`
  = /32 + `route_titian_p<N>` + `static_routes` MERGED with the old
  values outside the Titian block.
- **FreeBSD bird_enable:** the installer writes `bird_enable="YES"` to
  rc.conf (the daemon must be running for `birdc configure`).
- **Delete FreeBSD VLAN:** `no interface vlan <id>` only (no parent;
  parent only when creating).

## Capability gating (per-OS installation)

The installer (`install/titian-install.sh`) assembles the tree from file lists:

- Common (both OSes): `bird.xml common.xml conf-route6.xml
  conf-serv-ssh.xml conf-sys-dns.xml conf-sys.xml configure-mode.xml
  en-show.xml en-show-hw.xml enable-mode.xml ping.xml startup.xml
  types.xml types-dev.xml types-ip6.xml`
- Linux only: `conf-if-bond.xml conf-if-eth.xml conf-if-eth-opt.xml
  conf-if-lo.xml conf-if-vlan.xml conf-route.xml en-show-if-vlan.xml
  en-show-if-bond.xml`
- FreeBSD only: `conf-if-eth-fbsd.xml conf-if-vlan-fbsd.xml
  conf-if-lagg-fbsd.xml conf-if-lo-fbsd.xml conf-route-fbsd.xml
  en-show-if-vlan-fbsd.xml en-show-if-lagg.xml`

Commands unsupported on one OS **do not appear** on that OS
(bonding/eth-opt Linux only; lagg FreeBSD only). Deliberate exception:
the `arp` sub-option of `ping` stays on both OSes (FreeBSD
without the `arping` binary will fail cleanly with a message, not silently);
`ipv6 address peer` only exists in the Linux files.

## Persistence (Phase 1 default decisions)

1. **Primary (both OSes): replay startup-config at boot** (rtcli model:
   the titian service runs konfd then `clish -w configure-view
   startup-config`). CLI commands are safe to repeat (`replace`/`change-or-add`).
2. **Declarative mirror (the requested default decision)**:
   - Debian: `/etc/systemd/network/00-titian-<iface>.network` for
     interfaces created by Titian only (system NICs are never written;
     the `00-` prefix wins lexically over `10-netplan-*.network`).
   - FreeBSD: `#-TITIAN-# ... #-ENDTITIAN-#` marker block in `/etc/rc.conf`
     (lines outside the block are untouched; backup + `sh -n` on every write).
   - The mirror source is the `netstate/<iface>.addr` state file written by
     `titian-if.sh`, not parsed tool output.
   - The E2E reboot test decides whether networkd + replay can
     coexist; if they conflict, networkd is disabled as an applier
     (files stay as mirrors) and replay becomes the only applier.

## Known caveats

- Debian `/etc/resolv.conf` managed by systemd-resolved (stub symlink):
  the `system name-servers` command writes directly to that file (rtcli
  behavior). On resolved-managed hosts, changes may be overwritten by a resolved
  restart — Phase 2: write via `resolvectl`/`resolved.conf` if needed.
- `system hostname` on Debian cloud-init: cloud-init may rewrite the
  hostname at the next boot (depending on `preserve_hostname`).
- BIRD lab: `protocol kernel` uses `import none; export none`
  (BIRD does not touch the kernel table) and the BGP/OSPF/static examples use
  `import none; export none` — lab-safe, not production settings.
- The `titian-sys.sh` helper (hostname/timezone/ssh/dns) is
  fully implemented but **not in the Phase 1 E2E test list** (outside the scope
  of the test items defined); status: installed, not yet E2E-tested.
