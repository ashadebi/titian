# titian-api untuk Linux (Debian)

> Catatan aktivasi API di Linux. Dok API lengkap: `doc/titian-api.md`
> (Indonesia) dan `doc/titian-api-en.md` (English). Dok ini hanya berisi
> hal yang berbeda di Linux.

## 1. Arsitektur

- Daemon: `sbin/titian-api.py` (Python 3 stdlib, tanpa dependensi).
- Config: `/usr/local/etc/titian-api.conf` (mode 600) — **sama dengan BSDRP**,
  satu path di semua OS (dok/runbook/integrasi myRadDASH tidak perlu cabang).
  Daemon menerima override `--config` / `TITIAN_API_CONF`.
- Unit systemd: `install/systemd/titian-api.service`
  (`After=network-online.target titian.service`, `Restart=on-failure`).
  Installer TIDAK auto-start — admin menjalankan `systemctl start`
  setelah config + token siap.
- Port HTTPS 8443, self-signed otomatis di `/etc/titian/` (cert + key).
  Bind HARUS IP management (`0.0.0.0` ditolak saat start).
- Prinsip single-engine: API hanya membungkus script backend `sbin/`
  yang sama dipakai klish — tidak ada tulis config yang bypass klish.

## 2. Instalasi (Debian)

```bash
# dari checkout main (installer sudah memasang daemon + unit)
./install/titian-install.sh
# 1) salin contoh config, isi bind + isolir-web
cp /usr/local/etc/titian-api.conf.example /usr/local/etc/titian-api.conf
chmod 600 /usr/local/etc/titian-api.conf
# 2) isi bind = IP management guest/host, mis. 192.168.122.50
# 3) buat token NAS
gentoken --name <nama-nas>     # token tercetak SEKALI ke terminal root
# 4) cek + start
/opt/titian/sbin/titian-api.py check
systemctl start titian-api.service
systemctl enable titian-api.service
```

Installer jalur Linux: menyalin `titian-api.py` secara eksplisit (glob
`titian-*.sh` tidak menangkap `.py`), memasang contoh config tanpa
menimpa `.conf` yang sudah ada, memasang unit systemd, `daemon-reload`
+ enable (tanpa start). Jalur FreeBSD tidak disentuh (rc.d tetap ada di
branch `titian-api`).

## 3. Adaptasi Linux (vs BSDRP)

| Area | BSDRP | Linux (Debian) |
|---|---|---|
| Versi titian | `pkg info titian` | `dpkg-query -W -f='${Version}' titian` + parse `show-version` |
| Bytes antarmuka | `netstat -I <if> -b` | `/sys/class/net/<if>/statistics/{rx,tx}_bytes` |
| Sesi BRAS | `titian-pppoe.sh` + lease isc-dhcpd | `titian-bras.sh` (`sessions-detail` 8 kolom: `user\|ip\|iface\|type\|mac\|uptime\|rx\|tx`); IPoE user = MAC; disconnect IPoE pakai `accel-cmd terminate ip` (bukan `terminate if` — `br-bras` dipakai bersama) |
| Lease IPoE | file `/var/db/dhcpd.leases` | dari sesi hidup accel-ppp (`ends` null — accel tidak menyimpan waktu akhir lease) |
| Config IPoE | `/etc/titian/ipoe.conf` | `/opt/titian/etc/bras.conf`; default `ipoe-interface` = `br-bras`; tidak ada konsep `blocked-mac` → `ipoe/blocked` kosong + warning |
| Firewall | `pfctl` | nftables; `titian-fw.sh status` (`nft: Enabled` bila tabel ada) + `show-filter`/`show-nat`; parser aturan menerima format posisional Linux (`filter forward permit tcp <src> <dst> <sport> <dport> <in> <out>`, 10 token) dan format BSDRP (17 token, keyword) |
| Bridge | nama `bridgeN` | juga terima `br-*`; `titian-bridge.sh` native Linux (`ip` + `/sys/class/net/<br>/brif`) |
| BIRD | `birdc` 2.20 (`Router ID: X`, `Since` tanggal+jam) | BIRD 2.17.6 (`Router ID is X`, `Since` jam saja); `titian-birdc.sh` port + fallback `show-bgp-summary` dari `birdc show protocols` (tidak ada `bgp.conf` intent di Linux) + `show-bfd-sessions` baru |
| System | `sysctl` BSD, `w` BSD | `titian-sys.sh storage` + `service-ssh` baru; parser `system summary`/`sysctl`/`checkpoint` terima label Indonesia DAN English; `parse_human_size` terima sufiks IEC (`3.8Gi`); header `ps axf` menjorok; `w -h` sesi tanpa TTY (kolom geser, PCPU kadang hilang) |
| `check` | semua backend wajib | OS-aware: core vs opsional (Linux: openssl, w, ip, nft, birdc) |

## 4. Endpoint Tier 3 di Linux (di-port 31 Des 2026, 0.3.4)

Sampai 0.3.2 endpoint berikut menjawab 500 di Debian karena script
backend-nya hanya ada di platform lain. Sejak 0.3.4 semuanya punya
backend baca Linux dan menjawab 200:

- Tier-T protokol BIRD (`bird/bgp`, `bird/global`, `ospf`, `rip`,
  `bfd`, `babel`, `direct`, `pipe`, `device`, `kernel`, `l3vpn`,
  `mrt`, `bmp`, `aggregator`, `radv`, `rpki`): `titian-protocol.sh`
  menyaring `titian-birdc.sh show-protocols` per tipe protokol.
  Protokol yang belum dikonfigurasi → 200 `available: false` +
  `reason`, bukan 500. `bird/tables` dari `birdc show symbols`.
- `routing/static`: `titian-static.sh` — route kernel
  `proto static` + instance protokol Static BIRD.
- `traffic-shape/*`: `titian-traffic-shape.sh` membaca state `tc`
  (qdisc/class/filter) untuk `show`/`sched`/`statistics`; view
  `profiles`/`pipes`/`queues`/`rules` menjawab kosong (objek
  tersebut tidak punya padanan langsung di `tc`).
- `monitoring` + `monitoring/bandwidth`: `titian-monitoring.sh` —
  state service exporter (systemd/proses) dan sampling counter
  `/proc/net/dev`.
- `frr/*`: `titian-frr.sh` memakai `vtysh` bila terpasang; bila
  tidak, 200 `available: false` + `reason` (BIRD adalah daemon
  routing bawaan paket Debian).
- `wireguard`: `titian-wireguard.sh` membaca `wg show`/netstate
  bila ada; bila tidak ada interface, 200 `available: false`.
- Script backend yang hilang di Linux tidak lagi menghasilkan 500:
  endpoint terkait menjawab 200 `available: false` + `reason`.
  Auth tidak berubah (401 tanpa token, 403 token salah).

## 5. Hasil verifikasi lab (titian-debian 192.168.122.50, 10 Des 2026)

Daemon aktif sejak 10:07 WIB (PID 3786), LISTEN 192.168.122.50:8443.
Token lab dibuat via `gentoken --name lab` (nilai hanya di
`/usr/local/etc/titian-api.conf` mode 600, tidak dicatat di mana pun).

- **Auth:** tanpa token → 401 `unauthorized`; token salah → 403;
  token benar → 200.
- **Baca (200):** health (`titian_version 0.2.0`, `bird_variant BIRD 2`),
  nas/status, system (+ memory — `total_bytes 4080218931` — storage,
  sysctl 7 kunci, connections, hardware, logins, processes),
  services (+ services/ssh — sshd pid 660 port 22), config/startup,
  config/running, checkpoints (`t10-regresi`, current),
  interfaces, neighbors, bridges, vxlan, routes, routing
  (`Routing daemon: BIRD 2.17.6 (bird2, enabled, running, pid 674)`),
  pppoe (+ users — `lab-pppoe`, `static_ip null`), ipoe
  (`interface br-bras`, `active_leases 1`), ipoe/leases (1 lease),
  ipoe/blocked (kosong — benar), firewall (5 rules), firewall/filter,
  firewall/nat (kosong — benar), firewall/isolated, bird/status
  (`router_id 192.168.122.50`), bird/protocols, bird/bgp/summary
  (`bgp_lab`, `Established`, neighbor 10.44.55.66), bird/routes,
  bird/routes/stats, bird/symbols, bird/interfaces, bfd/sessions
  (`available false` — benar, tidak ada protokol BFD jalan).
- **Sesi (200):** 2 sesi — `pppoe-lab-pppoe` (10.99.44.10, ppp0,
  MAC 52:54:00:71:10:01) dan `ipoe-52540060f37d` (10.99.45.10, br-bras,
  MAC 52:54:00:60:f3:7d), lengkap dengan rx/tx dan uptime.
- **Tulis (isolate/unisolate, `reason` wajib):**
  - `POST /sessions/ipoe-52540060f37d/isolate` → 200, `verified: true`;
    `firewall/isolated` berisi 10.99.45.10 → 10.99.44.1:80;
    nft: `ip saddr 10.99.45.10 tcp dport { 80, 443 } dnat ip to
    10.99.44.1:80`; audit syslog:
    `lab isolate ipoe-52540060f37d 52:54:00:60:f3:7d (10.99.45.10)
    reason=uji api linux ok=yes web=10.99.44.1:80`.
  - `POST /sessions/pppoe-lab-pppoe/isolate` → 200, `verified: true`;
    CHR `/tool fetch http://1.1.1.1/` → **200, 1 KiB, halaman ISOLIR**
    (sebelum isolate: 200, 55 KiB, halaman Cloudflare normal).
  - `POST /sessions/<id>/unisolate` (keduanya) → 200,
    `verified: true`, `was_isolated: true`; `firewall/isolated` kosong;
    aturan DNAT hilang dari nft; keempat aksi tercatat di syslog.
- **Regresi pra-reboot:** PPPoE + IPoE aktif, BGP `bgp_lab` Established,
  VXLAN `vxlan0` UP (VNI 100 → 192.168.122.116), firewall 5 rules utuh.

## 6. Reboot (uji 10 Des 2026 ~10:21 WIB)

Guest di-reboot; kembali up dalam ~3 menit.

- `titian-api.service`: **enabled + active**, auto-start 03:21:52 UTC
  (2 menit setelah boot) — tanpa intervensi.
- Config + token persisten: `/usr/local/etc/titian-api.conf` mode 600,
  `bind 192.168.122.50`, token `lab` utuh.
- Endpoint menjawab lagi: health `ok 0.2.0 BIRD 2`; `/sessions` 2 sesi
  (PPPoE 10.99.44.10 + IPoE 10.99.45.10); `ipoe/leases` 1 lease;
  `bird/bgp/summary` 10.44.55.66 Established; `firewall` enabled, 5 rules.
- BGP `bgp_lab` Established, VXLAN `vxlan0` UP, firewall 5 rules — utuh.
- **Catatan lab (bukan bug API):** IPoE tidak kembali sendiri karena
  enslave manual `enp10s0 → br-bras` hilang saat reboot (scaffolding lab
  yang sudah diketahui sejak T8) — di-enslave ulang manual, lalu DHCP
  client CHR (`client2`, ether10) di-disable/enable agar kirim DISCOVER
  baru; sesi IPoE kembali `bound 10.99.45.10/24`. Isolir web juga tidak
  jalan pasca-reboot (proses manual, lihat §7) — tidak memengaruhi API.

## 7. Sisa pekerjaan

- Packaging `.deb` untuk API (daemon + unit + contoh config).
- Wiring NAS produksi (host manajemen / myRadDASH / NAS produksi) — langkah terpisah.
- Isolir web belum persisten lewati reboot (proses manual
  `nohup python3 /opt/titian/isolir-web.py`) — butuh unit systemd/boot hook.
- ~~Tier 3 (lihat §4)~~ — selesai di 0.3.4 (31 Des 2026).

## 8. Koreksi jumlah rule firewall (31 Des 2026)

Angka "5 rules" di §5-§6 adalah catatan uji bertanggal 10 Des 2026
dan dipertahankan apa adanya sebagai catatan historis. Jumlah rule
firewall BUKAN konstanta paket: isinya adalah netstate guest
(`firewall.rules`) yang di-replay `titian-fw.sh apply-all` saat
boot. Saat dicek ulang 31 Des 2026 di guest lab yang sama, isinya
**8 rule**: 5 rule awal (forward permit tcp/udp/icmp
10.99.44.0/24, forward deny 203.0.113.0/24, input permit tcp
dport 22) ditambah 3 forward permit tcp/udp/icmp 10.99.45.0/24
(subnet IPoE). Jadi tidak ada pertentangan 5 vs 8 — keduanya benar
pada tanggalnya masing-masing.

## 9. Coverage menu CLI -> route API (31 Des 2026)

Inventaris: `tree/*.xml` 39 file, 448 COMMAND; API 83 route GET
exact + route berparameter (`sessions/:id`, `services/:name`,
`interfaces/:name` + `/tuning`, `vxlan/:name`,
`bird/protocols/:name`, `wireguard/:name`,
`traffic-shape/profiles/:name`) + 3 POST aksi sesi
(disconnect/isolate/unisolate, `reason` wajib). Semua menu baca
ter-cover; tulis lewat API hanya pola sesi yang sudah ada,
konfigurasi tetap lewat CLI/klish.

| Menu CLI | Route API baca |
|---|---|
| BRAS PPPoE/IPoE/sesi (`conf-bras.xml`) | `sessions`, `sessions/:id`, `nas/status`, `pppoe`, `pppoe/users`, `ipoe`, `ipoe/leases`, `ipoe/blocked` |
| Interface/bond/VLAN/VXLAN/loopback (`conf-if-*.xml`, `en-show-if-*.xml`) | `interfaces`, `interfaces/:name`, `interfaces/:name/tuning`, `bridges`, `vxlan`, `vxlan/:name`, `neighbors` |
| Routing statik (`conf-route.xml`, `conf-route6.xml`) | `routes`, `routing`, `routing/static` |
| BIRD (`bird.xml`) | `bird/bgp`, `bird/bgp/summary`, `bird/protocols`, `bird/protocols/summary`, `bird/protocols/:name`, `bird/routes`, `bird/routes/stats`, `bird/status`, `bird/symbols`, `bird/tables`, `bird/global`, `bird/interfaces`, `ospf/*`, `rip/*`, `bfd`, `bfd/sessions`, `rpki`, `babel`, `direct`, `pipe`, `device`, `kernel`, `l3vpn`, `mrt`, `bmp`, `aggregator`, `radv` |
| FRR / WireGuard / traffic-shape / monitoring | `frr/*`, `wireguard`, `wireguard/:name`, `traffic-shape/*`, `monitoring`, `monitoring/bandwidth` |
| Firewall (`conf-fw.xml`) | `firewall`, `firewall/filter`, `firewall/nat`, `firewall/isolated` |
| Sistem/DNS/SSH (`conf-sys*.xml`, `conf-serv-ssh.xml`, `en-show*.xml`) | `system/*`, `services`, `services/:name`, `services/ssh`, `health` |
| Checkpoint/config (`en-checkpoint.xml`, configure/enable) | `checkpoints`, `config/running`, `config/startup` |
