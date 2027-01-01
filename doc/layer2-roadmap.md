# Layer 2 roadmap — status per item

Status legend: **done** = implemented + unit/mock tests pass,
lab proof pending; All items implemented in 0.3.5/0.3.6 with CLI + JSON API + dashboard; lab proof per item in the final report.
Nothing in this file is a claim of live/lab verification.

| Item | Status | Where |
|---|---|---|
| CGNAT deterministic PBA + NAT pool | done | panduan §8.6, API §6.95–6.98 |
| SNMP agent (IF-MIB/ifXTable, HOST-RESOURCES, system) | done | panduan §8.7, API §6.99 |
| Captive portal hotspot | done | panduan §8.8, API §6.100–6.102 |
| DHCP relay + Option 82 | done | below |
| DNS cache | done | below |
| DHCPv6-PD | done | below |
| IPv6 firewall | done | below |
| VPN (site-to-site / remote access) | done | below |
| VRRP | done | below |
| NetFlow/IPFIX export | done | below |
| Cloud image | done | below |
| Atomic update / rollback | done | below |

Common pattern for every blueprint below (same as the three
implemented items): canonical CLI lines in a klish view, state in
netstate, rendering into the existing backend rebuild
(nftables `inet titian` / pf anchor `titian`) or a generated
daemon config, JSON API read endpoint, dashboard section on
`/layer2`, unit/mock tests first, lab proof before push.

## DHCP relay + Option 82

- CLI: `configure > dhcp-relay > server <ip> interface <iface>
  option82 circuit-id <token|interface> remote-id <token|mac>`,
  `show dhcp-relay`.
- Backend: `dhcp-helper`/`dhcrelay` (ISC) on Debian, `dhcrelay`
  from the DHCP package on FreeBSD; generated config + service.
  Option 82 insertion needs the relay to add circuit/remote ID;
  verify the chosen relay binary supports it per-OS before
  promising parity (FreeBSD base has no relay — package needed).
- Lab proof: client DISCOVER on relay iface, server sees giaddr +
  Option 82, lease returns, `show dhcp-relay` counters move.

## DNS cache

- CLI: `configure > dns-cache > listen <ip> upstream <ip>...
  cache-size <n> enable`, `show dns-cache` (hit rate if available).
- Backend: `unbound` with generated config (forward-zone to
  upstreams, access-control per client net, prefetch, serve-expired
  off by default). Reuse the hotspot dnsmasq only for hotspot DNS;
  a general cache is a separate service to avoid coupling.
- Lab proof: dig through cache twice, second answer fast/TTL
  counting down, upstream-down behaviour documented.

## DHCPv6-PD

- CLI: `configure > dhcpv6 > pool <prefix> delegate <len>
  interface <iface> dns <ip6>`, `show dhcpv6 leases`.
- Backend: Kea DHCPv6 (Debian package; FreeBSD port) generated
  config, or wide-dhcpv6 where Kea is unavailable — pick one after
  checking both guests. Prefix delegation + route injection for
  delegated prefixes must be designed together (who installs the
  route: Kea hook vs BIRD static from lease file).
- Lab proof: client requests PD, gets /56 (example), route to
  delegated prefix appears, renew/release clean.

## IPv6 firewall

- CLI: extend firewall view with `filter6`/`nat6` canonical lines
  mirroring IPv4 forms (no NAT66 by default; NPTv6 only if asked).
- Backend: nftables `inet titian` already dual-stack capable —
  add ip6 chains/rules in the same rebuild; pf anchor gains
  `inet6` rules. Default forward deny for v6 must be decided
  explicitly (today v6 transit is not filtered by titian-fw).
- Lab proof: v6 forward permit/deny, ICMPv6 ND/MLD still works
  (do not break neighbor discovery), rollback restores.

## VPN

- Site-to-site: WireGuard already has a backend script; finish
  CLI parity (peer endpoint/allowed-ips/keepalive), then IPsec
  (strongSwan Debian / ipsec-tools or native IKE on FreeBSD) only
  if a peer requires it.
- Remote access: WireGuard road-warrior with per-user keys +
  address pool, or L2TP/IPsec if clients demand it. Keys/secrets
  never in startup-config (same rule as hotspot/RADIUS).
- Lab proof: tunnel up, traffic both ways, MTU/fragmentation
  checked, reboot persistence, revoked peer cannot reconnect.

## VRRP

- CLI: `configure > vrrp > group <id> interface <iface> vip <ip>
  priority <n> preempt`, `show vrrp`.
- Backend: keepalived on Debian; FreeBSD has no keepalived —
  `carp` is the native equivalent but wire-incompatible with
  VRRP peers. Honest split: VRRP on Linux, CARP on FreeBSD, same
  CLI shape, documented non-interoperability. Health checks hook
  into BIRD/BRAS state before advertising master.
- Lab proof: two guests, master dies, VIP moves <5 s, sessions
  behaviour documented, split-brain guard (track interface).

## NetFlow / IPFIX export

- CLI: `configure > flow > exporter <ip> port <port> version
  <5|9|ipfix> interface <iface> sampling <n>`, `show flow`.
- Backend: `softflowd`/`fprobe` on Linux, `softflowd` port or
  pf `pflow` on FreeBSD (pflow is native and cheap). CGNAT
  profiles make flow records less critical (deterministic
  lookup), but top-talker visibility still wants export.
- Lab proof: collector receives records, byte counts roughly
  match interface counters, sampling documented.

## Cloud image

- Build: Debian cloud-init image (qcow2) with titian .deb +
  first-boot wizard (hostname, mgmt IP, admin password/token),
  plus a FreeBSD/BSDRP image variant. Reuse the existing .deb
  build; image build must not bake in any credential or lab IP.
- Lab proof: boot fresh image on the lab host, cloud-init sets mgmt,
  CLI/API reachable, no default password.

## Atomic update / rollback

- Design: versioned install dirs (`/opt/titian-<ver>`) + symlink
  flip, or .deb install with pre/post health gate (konfd socket,
  API health, BGP/PPPoE state) and automatic rollback to the
  previous package + netstate snapshot on gate failure. Checkpoint
  mechanism already exists for config; this extends it to code.
- Lab proof: upgrade, break health gate deliberately, automatic
  rollback, config/sessions intact, upgrade again clean.
