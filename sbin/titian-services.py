#!/usr/bin/env python3
# TITIAN Layer 2 remaining services: DHCP relay+Option82, DNS cache,
# DHCPv6-PD, IPv6 firewall, WireGuard VPN, VRRP/CARP, NetFlow/IPFIX,
# cloud-init seed, atomic update/rollback. Canonical CLI lines live
# in netstate/services.conf; secrets (WireGuard private keys) in
# netstate/services-secrets.conf mode 600, never in startup-config.
# Backends: own relay/DHCPv6 daemons (Option82/PD guaranteed on both
# OS), unbound, nft/pf render via titian-fw.sh, wg(8), keepalived
# (Linux) / carp (FreeBSD, wire-incompatible with VRRP - documented),
# softflowd. Stdlib only.
import ipaddress, json, os, re, secrets, shutil, subprocess, sys, time

ROOT = os.environ.get("TITIAN_ROOT", "/opt/titian")
STATE = os.environ.get("TITIAN_STATE_DIR", os.path.join(ROOT, "etc", "netstate"))
IS_LINUX = sys.platform.startswith("linux")
SKIP = os.environ.get("TITIAN_SKIP_SERVICE") == "1"
TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
IFACE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$")
SERVICES = ("dhcp-relay", "dns-cache", "dhcpv6", "firewall6",
            "wireguard", "vrrp", "flow", "cloud", "update")

class SError(Exception):
    pass

def sp(name):
    return os.path.join(STATE, name)

def read_lines(name="services.conf"):
    p = sp(name)
    if not os.path.isfile(p):
        return []
    return [ln.rstrip("\n") for ln in open(p)
            if ln.strip() and not ln.lstrip().startswith("#")]

def _atomic_write(path, text, mode=0o644):
    # Unique O_EXCL temp created with its final mode (never a
    # world-readable window for secret-bearing files), then rename.
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    for _ in range(20):
        tmp = os.path.join(d, ".%s.tmp-%s" % (
            os.path.basename(path), secrets.token_hex(8)))
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            break
        except FileExistsError:
            continue
    else:
        raise SError("cannot create temp file in %s" % d)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise

def write_lines(lines, name="services.conf", mode=None):
    os.makedirs(STATE, exist_ok=True)
    _atomic_write(sp(name), "".join(ln + "\n" for ln in lines),
                  mode if mode is not None else 0o644)

def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)

def pybin():
    return sys.executable

def iface_exists(ifc):
    if not IFACE.match(ifc or ""):
        return False
    if os.environ.get("TITIAN_SKIP_IFACE_CHECK") == "1":
        return True
    return (os.path.isdir("/sys/class/net/" + ifc) if IS_LINUX else
            run(["ifconfig", ifc]).returncode == 0)

def check_iface(ifc):
    if not IFACE.match(ifc or ""):
        raise SError("interface name invalid: %r" % ifc)
    if os.environ.get("TITIAN_SKIP_IFACE_CHECK") == "1":
        return
    if not iface_exists(ifc):
        raise SError("interface does not exist: %s (see 'show interfaces')" % ifc)

def check_fw6_iface(ifc):
    # firewall6 in/out: "any" or a real interface that is neither the
    # mgmt (default-route) interface nor protected-listed -- same
    # guard as titian-fw.sh check_iface. Charset first: the name is
    # interpolated into nft/pf rules, so anything outside IFACE is
    # rejected before it can reach a ruleset.
    if ifc == "any":
        return
    check_iface(ifc)
    if os.environ.get("TITIAN_SKIP_IFACE_CHECK") == "1":
        return
    prot = os.path.join(ROOT, "etc", "protected-ifaces")
    if os.path.isfile(prot):
        with open(prot) as f:
            if ifc in [ln.strip() for ln in f]:
                raise SError("interface %s is protected (%s) - MUST NOT "
                             "be used for firewall6 rules" % (ifc, prot))
    dflt = ""
    if IS_LINUX:
        m = re.search(r"\bdev\s+(\S+)",
                      run(["ip", "route", "show", "default"]).stdout)
        dflt = m.group(1) if m else ""
    else:
        for ln in run(["netstat", "-rn"]).stdout.splitlines():
            parts = ln.split()
            if parts and parts[0] == "default":
                dflt = parts[-1]
                break
    if dflt and ifc == dflt:
        raise SError("interface %s is mgmt (default route) - MUST NOT "
                     "be used for firewall6 rules" % ifc)

def state():
    st = {s: {"enabled": False, "lines": []} for s in SERVICES}
    for ln in read_lines():
        t = ln.split()
        if not t or t[0] not in SERVICES:
            raise SError("corrupt services.conf line: %s" % ln)
        if t[1:] == ["enable"]:
            st[t[0]]["enabled"] = True
        else:
            st[t[0]]["lines"].append(ln)
    return st

def mutate(new_lines, svc=None):
    old = read_lines()
    write_lines(new_lines)
    try:
        if svc and state()[svc]["enabled"]:
            apply_svc(svc)
    except SError:
        write_lines(old)
        raise

def set_line(svc, line, replace_prefix=None):
    lines = read_lines()
    if line in lines:
        print("%s: already exists (not added again)" % svc)
        return
    if replace_prefix:
        lines = [ln for ln in lines
                 if not ln.startswith(replace_prefix)]
    mutate(lines + [line], svc)
    print("%s: %s" % (svc, line))

def del_line(svc, line):
    lines = read_lines()
    if line not in lines:
        print("%s: does not exist (nothing deleted)" % svc)
        return
    mutate([ln for ln in lines if ln != line], svc)
    print("%s: deleted: %s" % (svc, line))

def enable(svc):
    lines = read_lines()
    if "%s enable" % svc not in lines:
        mutate(lines + ["%s enable" % svc], svc)
    else:
        apply_svc(svc)
    print("%s: enabled" % svc)

def disable(svc):
    lines = read_lines()
    write_lines([ln for ln in lines if ln != "%s enable" % svc])
    stop_svc(svc)
    print("%s: disabled (config kept)" % svc)

def need_binary(name, hint):
    if SKIP:
        return
    if not shutil.which(name):
        raise SError("%s not found - install it first (%s), then "
                     "enable again" % (name, hint))

def write_conf(path, text, mode=0o644):
    if SKIP:
        with open(sp("render-" + os.path.basename(path)), "w") as f:
            f.write(text)
        return
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.path.isfile(path) and not os.path.isfile(path + ".titian-bak"):
        shutil.copyfile(path, path + ".titian-bak")
    _atomic_write(path, text, mode)

def svc_restart(name):
    if SKIP:
        return
    cmd = (["systemctl", "restart", name] if IS_LINUX
           else ["service", name, "restart"])
    p = run(cmd)
    if p.returncode != 0:
        raise SError("%s restart FAILED: %s" % (
            name, (p.stderr or p.stdout).strip().split("\n")[0]
            if (p.stderr or p.stdout).strip() else "rc=%d" % p.returncode))

def svc_stop(name):
    if SKIP:
        return
    run(["systemctl", "stop", name] if IS_LINUX
        else ["service", name, "stop"])

def rc_enable(key):
    if IS_LINUX or SKIP:
        return
    try:
        cur = open("/etc/rc.conf").read() if os.path.isfile(
            "/etc/rc.conf") else ""
    except OSError:
        return
    if key + "=" not in cur:
        with open("/etc/rc.conf", "a") as f:
            f.write('\n#-TITIAN-L2-#\n%s="YES"\n#-ENDTITIAN-L2-#\n' % key)

def daemon_start(pidfile, argv, log):
    if SKIP:
        return
    run(["pkill", "-F", pidfile])
    if not IS_LINUX:
        # FreeBSD daemon(8) refuses a stale pidfile on re-apply.
        import time as _t
        _t.sleep(1)
        try:
            os.unlink(pidfile)
        except OSError:
            pass
    if IS_LINUX:
        # systemd unit preferred; fall back to setsid detached.
        unit = os.path.basename(pidfile).replace(".pid", "")
        p = run(["systemctl", "restart", "--no-block", unit])
        if p.returncode == 0:
            return
        with open(log, "ab") as lf:
            subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                             stdout=lf, stderr=lf,
                             start_new_session=True)
    else:
        p = run(["daemon", "-f", "-p", pidfile, "-o", log] + argv)
        if p.returncode != 0:
            raise SError("daemon start FAILED rc=%d (see %s)"
                         % (p.returncode, log))

def fw_apply():
    if os.environ.get("TITIAN_SKIP_APPLY") == "1" or SKIP:
        return
    p = run([os.path.join(ROOT, "sbin", "titian-fw.sh"), "apply-all"])
    if p.returncode != 0:
        raise SError("firewall apply FAILED (live unchanged): %s"
                     % (p.stderr or p.stdout).strip().split("\n")[0])

# ------------------------------------------------------------ parsing
def kv(line):
    t = line.split()
    return t, dict(zip(t[1::2], t[2::2]))

def one(svc, prefix):
    for ln in state()[svc]["lines"]:
        if ln.startswith(prefix):
            return ln
    return None

# ------------------------------------------------------------ DHCP relay
def relay_cfg():
    ln = one("dhcp-relay", "dhcp-relay server ")
    if not ln:
        return None
    t, d = kv(ln)
    return {"server": t[2], "interface": d["interface"],
            "circuit": d["circuit"], "remote": d["remote"]}

def relay_apply():
    cfg = relay_cfg()
    if not cfg:
        raise SError("dhcp-relay enable needs server config first")
    check_iface(cfg["interface"])
    if SKIP:
        write_conf("/tmp/titian-dhcprelay.conf", json.dumps(cfg))
        return
    daemon_start("/var/run/titian-dhcprelay.pid",
                 [pybin(), os.path.join(ROOT, "sbin",
                                        "titian-dhcprelay.py")],
                 "/var/log/titian-dhcprelay.log")

# ------------------------------------------------------------ DNS cache
def dns_cfg():
    ln = one("dns-cache", "dns-cache listen ")
    if not ln:
        return None
    t, d = kv(ln)
    return {"listen": t[2], "upstream": d["upstream"],
            "cache": int(d["cache"]), "allow": d["allow"]}

def dns_render(cfg):
    pidfile = ("/run/unbound/titian-dns-cache.pid" if IS_LINUX
               else "/var/run/unbound/titian-dns-cache.pid")
    return ("# generated by titian-services.py - do not edit\n"
            "server:\n"
            "  interface: %(listen)s\n  port: 53\n"
            "  access-control: %(allow)s allow\n"
            "  access-control: 0.0.0.0/0 refuse\n"
            "  msg-cache-size: %(cache)dm\n"
            "  rrset-cache-size: %(rrset)dm\n"
            "  prefetch: yes\n  serve-expired: no\n"
            "  do-ip6: no\n  username: \"\"\n"
            "  chroot: \"\"\n  directory: \"/tmp\"\n"
            "  pidfile: \"%(pidfile)s\"\n"
            "forward-zone:\n  name: \".\"\n"
            "  forward-addr: %(upstream)s\n"
            % {"listen": cfg["listen"], "allow": cfg["allow"],
               "cache": cfg["cache"], "rrset": cfg["cache"] * 2,
               "pidfile": pidfile, "upstream": cfg["upstream"]})

def dns_cache_check():
    # Unit ExecStartPre gate: unbound exits 1 (restart loop) when
    # the configured listen address is not assigned on this host
    # (stale/cross-OS config, live lab 2027-01-01). Exit 2 =
    # config error, RestartPreventExitStatus stops the loop.
    cfg = dns_cfg()
    if not cfg:
        print("dns-cache: no config", file=sys.stderr)
        return 2
    import socket as _s
    probe = _s.socket(_s.AF_INET, _s.SOCK_DGRAM)
    try:
        probe.bind((cfg["listen"], 0))
    except OSError as e:
        print("dns-cache: listen %s tidak bisa bind: %s"
              % (cfg["listen"], e), file=sys.stderr)
        return 2
    finally:
        probe.close()
    return 0

def dns_cache_run():
    # Unit ExecStart wrapper (RestartPreventExitStatus only covers
    # the main process, ExecStartPre exit 2 still restart-loops --
    # live proof). Check, then exec unbound in place.
    rc = dns_cache_check()
    if rc != 0:
        return rc
    conf = ("/etc/unbound/titian-dns-cache.conf" if IS_LINUX
            else "/usr/local/etc/unbound/titian-dns-cache.conf")
    os.execvp("unbound", ["unbound", "-c", conf, "-d"])
    return 1

def dns_apply():
    cfg = dns_cfg()
    if not cfg:
        raise SError("dns-cache enable needs listen config first")
    need_binary("unbound", "Debian: apt install unbound; "
                "FreeBSD: pkg install unbound")
    # AppArmor (Debian) only allows unbound to read /etc/unbound/**,
    # so the live config cannot live in netstate.
    path = ("/etc/unbound/titian-dns-cache.conf" if IS_LINUX
            else "/usr/local/etc/unbound/titian-dns-cache.conf")
    # Generated file is a complete config (own pidfile/port); on
    # Linux the distro unit includes conf.d, so also write a marker
    # main config when SKIP. Live: run unbound with -c our file via
    # titian-dns-cache unit / daemon, not the distro service, to
    # avoid clashing with hotspot dnsmasq on other addresses.
    conf = path
    if SKIP:
        write_conf(path, dns_render(cfg))
        return
    os.makedirs(os.path.dirname(conf), exist_ok=True)
    os.makedirs("/run/unbound" if IS_LINUX else "/var/run/unbound",
                exist_ok=True)
    with open(conf, "w") as f:
        f.write(dns_render(cfg))
    if shutil.which("unbound-checkconf"):
        p = run(["unbound-checkconf", conf])
        if p.returncode != 0:
            raise SError("unbound config check FAILED: %s"
                         % (p.stderr or p.stdout).strip().split("\n")[0])
    daemon_start("/var/run/titian-dns-cache.pid",
                 ["unbound", "-c", conf, "-d"],
                 "/var/log/titian-dns-cache.log")

# ------------------------------------------------------------ DHCPv6-PD
def dhcpv6_cfg():
    ln = one("dhcpv6", "dhcpv6 pool ")
    if not ln:
        return None
    t, d = kv(ln)
    return {"pool": t[2], "delegate": int(d["delegate"]),
            "interface": d["interface"], "dns": d["dns"]}

def dhcpv6_apply():
    cfg = dhcpv6_cfg()
    if not cfg:
        raise SError("dhcpv6 enable needs pool config first")
    check_iface(cfg["interface"])
    net = ipaddress.IPv6Network(cfg["pool"])
    if not (net.prefixlen < cfg["delegate"] <= 64):
        raise SError("delegate length must be > pool prefix and <= 64")
    if not IS_LINUX and not SKIP:
        # FreeBSD interfaces may have IPv6 disabled (no link-local);
        # DHCPv6 multicast needs it.
        run(["ifconfig", cfg["interface"], "inet6", "-ifdisabled"])
    if SKIP:
        write_conf("/tmp/titian-dhcpv6.conf", json.dumps(cfg))
        return
    daemon_start("/var/run/titian-dhcpv6.pid",
                 [pybin(), os.path.join(ROOT, "sbin",
                                        "titian-dhcpv6.py")],
                 "/var/log/titian-dhcpv6.log")

def dhcpv6_leases():
    p = sp("dhcpv6-leases.json")
    try:
        return json.load(open(p)) if os.path.isfile(p) else []
    except ValueError:
        return []

# ------------------------------------------------------------ IPv6 fw
def fw6_rules():
    out = []
    for ln in state()["firewall6"]["lines"]:
        t = ln.split()
        # firewall6 filter <chain> <act> <proto> <src> <dst> in <if> out <if>
        if (len(t) != 11 or t[1] != "filter" or t[7] != "in"
                or t[9] != "out" or t[2] not in ("forward", "input",
                                                  "output")
                or t[3] not in ("permit", "deny")
                or t[4] not in ("tcp", "udp", "icmpv6", "all")):
            raise SError("corrupt firewall6 line: %s" % ln)
        for net in (t[5], t[6]):
            if net != "any":
                try:
                    ipaddress.IPv6Network(net)
                except ValueError:
                    raise SError("corrupt firewall6 line: %s" % ln)
        for ifc in (t[8], t[10]):
            if ifc != "any" and not IFACE.match(ifc):
                raise SError("corrupt firewall6 line: %s" % ln)
        if t[2] == "input" and t[10] != "any":
            raise SError("firewall6 input rule cannot match out-iface: "
                         "%s" % ln)
        if t[2] == "output" and t[8] != "any":
            raise SError("firewall6 output rule cannot match in-iface: "
                         "%s" % ln)
        out.append({"chain": t[2], "action": t[3], "proto": t[4],
                    "src": t[5], "dst": t[6], "in": t[8], "out": t[10]})
    return out

def fw6_enabled():
    return state()["firewall6"]["enabled"]

def fw6_render_nft(chain):
    if not fw6_enabled():
        return []
    lines = []
    for r in fw6_rules():
        if r["chain"] != chain:
            continue
        missing = [i for i in (r["in"], r["out"])
                   if i != "any" and not iface_exists(i)]
        if missing:
            print("Warning(firewall6): SKIPPED (iface %s missing): "
                  "%s %s %s %s %s in %s out %s"
                  % (missing[0], r["chain"], r["action"], r["proto"],
                     r["src"], r["dst"], r["in"], r["out"]),
                  file=sys.stderr)
            continue
        act = "accept" if r["action"] == "permit" else "drop"
        parts = ["add rule inet titian %s" % chain]
        if r["in"] != "any":
            parts.append('iif "%s"' % r["in"])
        if r["out"] != "any":
            parts.append('oif "%s"' % r["out"])
        if r["src"] != "any":
            parts.append("ip6 saddr %s" % r["src"])
        if r["dst"] != "any":
            parts.append("ip6 daddr %s" % r["dst"])
        if r["proto"] in ("tcp", "udp"):
            parts.append("meta l4proto %s" % r["proto"])
        elif r["proto"] == "icmpv6":
            parts.append("meta l4proto ipv6-icmp")
        parts.append(act)
        lines.append(" ".join(parts))
    return lines

def fw6_render_pf():
    if not fw6_enabled():
        return []
    lines = []
    for r in fw6_rules():
        # pf matches one direction only: an unused in/out iface is a
        # loud error, never silently ignored.
        if r["chain"] in ("input", "forward") and r["out"] != "any":
            raise SError("FreeBSD: firewall6 %s cannot match out-iface "
                         "(pf has no equivalent) - use in only"
                         % r["chain"])
        if r["chain"] == "output" and r["in"] != "any":
            raise SError("FreeBSD: firewall6 output cannot match "
                         "in-iface (pf has no equivalent) - use out only")
        act = "pass" if r["action"] == "permit" else "block drop"
        direction = {"input": "in", "output": "out",
                     "forward": "in"}[r["chain"]]
        iface = r["in"] if direction == "in" else r["out"]
        if iface != "any" and not iface_exists(iface):
            print("Warning(firewall6): SKIPPED (iface %s missing): "
                  "%s %s %s %s %s in %s out %s"
                  % (iface, r["chain"], r["action"], r["proto"],
                     r["src"], r["dst"], r["in"], r["out"]),
                  file=sys.stderr)
            continue
        parts = ["%s %s quick" % (act, direction)]
        if iface != "any":
            parts.append("on %s" % iface)
        parts.append("inet6")
        if r["proto"] in ("tcp", "udp"):
            parts.append("proto %s" % r["proto"])
        elif r["proto"] == "icmpv6":
            parts.append("proto ipv6-icmp")
        parts.append("from %s to %s" % (r["src"], r["dst"]))
        lines.append(" ".join(parts))
    return lines

def fw6_apply():
    # ND/MLD must keep working: when any v6 rule exists, prepend
    # icmpv6 accept in input/forward renders (see render order in
    # titian-fw.sh: fw6 lines come after ct established).
    fw_apply()

# ------------------------------------------------------------ WireGuard
def wg_secrets():
    out = {}
    for ln in read_lines("services-secrets.conf"):
        t = ln.split()
        if len(t) == 4 and t[0] == "wireguard" and t[2] == "private-key":
            out[t[1]] = t[3]
    return out

def wg_ifaces():
    out = {}
    for ln in state()["wireguard"]["lines"]:
        t, d = kv(ln)
        if t[1] == "interface":
            out[t[2]] = {"name": t[2], "address": d["address"],
                         "listen_port": int(d["listen-port"]),
                         "peers": []}
    for ln in state()["wireguard"]["lines"]:
        t, d = kv(ln)
        if t[1] == "peer" and t[2] in out:
            out[t[2]]["peers"].append(
                {"public_key": d["public-key"], "endpoint": d["endpoint"],
                 "allowed": d["allowed"], "keepalive": int(d["keepalive"])})
    return out

def wg_pubkey(priv):
    p = subprocess.run(["wg", "pubkey"], input=priv + "\n",
                       capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else None

def wg_apply():
    ifaces = wg_ifaces()
    if not ifaces:
        raise SError("wireguard enable needs interface config first")
    need_binary("wg", "Debian: apt install wireguard-tools; "
                "FreeBSD: pkg install wireguard-tools")
    sec = wg_secrets()
    for name, cfg in ifaces.items():
        if name not in sec:
            if SKIP:
                sec[name] = "SKIPKEY"
            else:
                p = run(["wg", "genkey"])
                if p.returncode != 0:
                    raise SError("wg genkey FAILED")
                sec[name] = p.stdout.strip()
    write_lines(["wireguard %s private-key %s" % (k, sec[k])
                 for k in sorted(sec)],
                "services-secrets.conf", mode=0o600)
    if SKIP:
        write_conf("/tmp/titian-wireguard.conf",
                   json.dumps({k: {**v, "peers": v["peers"]}
                               for k, v in ifaces.items()}))
        return
    for name, cfg in ifaces.items():
        if IS_LINUX:
            run(["ip", "link", "add", name, "type", "wireguard"])
            run(["ip", "address", "add", cfg["address"], "dev", name])
        else:
            run(["ifconfig", name, "create"])
            addr = ipaddress.ip_interface(cfg["address"])
            run(["ifconfig", name, "inet", str(addr.ip),
                 "netmask", str(addr.netmask)])
        keyfile = sp("wg-%s.key" % name)
        _atomic_write(keyfile, sec[name] + "\n", 0o600)
        p = run(["wg", "set", name, "private-key", keyfile,
                 "listen-port", str(cfg["listen_port"])])
        if p.returncode != 0:
            raise SError("wg set %s FAILED: %s" % (
                name, (p.stderr or "").strip().split("\n")[0]))
        for peer in cfg["peers"]:
            cmd = ["wg", "set", name, "peer", peer["public_key"],
                   "allowed-ips", peer["allowed"],
                   "persistent-keepalive", str(peer["keepalive"])]
            if peer["endpoint"] != "none":
                cmd += ["endpoint", peer["endpoint"]]
            p = run(cmd)
            if p.returncode != 0:
                raise SError("wg peer FAILED: %s"
                             % (p.stderr or "").strip().split("\n")[0])
            # Route allowed-ips via tunnel (site-to-site).
            net = peer["allowed"]
            if IS_LINUX:
                run(["ip", "route", "replace", net, "dev", name])
            else:
                run(["route", "add", "-net", net, "-iface", name])
        if IS_LINUX:
            run(["ip", "link", "set", name, "up"])
        else:
            run(["ifconfig", name, "up"])

# ------------------------------------------------------------ VRRP/CARP
def vrrp_cfg():
    ln = one("vrrp", "vrrp group ")
    if not ln:
        return None
    t, d = kv(ln)
    return {"group": int(t[2]), "interface": d["interface"],
            "vip": d["vip"], "priority": int(d["priority"])}

def vrrp_render(cfg):
    return ("# generated by titian-services.py\n"
            "vrrp_instance TITIAN_%d {\n"
            "  state BACKUP\n  interface %s\n"
            "  virtual_router_id %d\n  priority %d\n"
            "  advert_int 1\n"
            "  virtual_ipaddress { %s }\n}\n"
            % (cfg["group"], cfg["interface"], cfg["group"],
               cfg["priority"], cfg["vip"]))

def vrrp_apply():
    cfg = vrrp_cfg()
    if not cfg:
        raise SError("vrrp enable needs group config first")
    check_iface(cfg["interface"])
    if IS_LINUX:
        need_binary("keepalived", "apt install keepalived")
        write_conf("/etc/keepalived/keepalived.conf", vrrp_render(cfg))
        svc_restart("keepalived")
    else:
        # CARP: same CLI shape, wire-incompatible with VRRP peers.
        if SKIP:
            write_conf("/tmp/titian-carp.conf", json.dumps(cfg))
            return
        run(["kldload", "carp"])
        skew = max(0, min(254, 255 - cfg["priority"]))
        # Modern FreeBSD CARP lives on the parent interface (no
        # separate carpN interface): vhid + alias VIP.
        p = run(["ifconfig", cfg["interface"],
                 "vhid", str(cfg["group"]), "advskew", str(skew),
                 "alias", cfg["vip"]])
        if p.returncode != 0:
            raise SError("carp create FAILED: %s"
                         % (p.stderr or "").strip().split("\n")[0])

# ------------------------------------------------------------ Flow
def flow_cfg():
    ln = one("flow", "flow exporter ")
    if not ln:
        return None
    t, d = kv(ln)
    return {"exporter": t[2], "port": int(d["port"]),
            "version": d["version"], "interface": d["interface"],
            "sampling": int(d["sampling"])}

def flow_apply():
    cfg = flow_cfg()
    if not cfg:
        raise SError("flow enable needs exporter config first")
    check_iface(cfg["interface"])
    if SKIP:
        write_conf("/tmp/titian-flow.conf", json.dumps(cfg))
        return
    # Own exporter (titian-flowd.py): softflowd 1.1.1 processed 0
    # live packets on virtio in lab proof, pcap-file mode only.
    daemon_start("/var/run/titian-flow.pid",
                 [sys.executable,
                  os.path.join(ROOT, "sbin", "titian-flowd.py")],
                 "/var/log/titian-flow.log")

# ------------------------------------------------------------ Cloud
def cloud_cfg():
    ln = one("cloud", "cloud hostname ")
    if not ln:
        return None
    t, d = kv(ln)
    return {"hostname": t[2], "mgmt": d["mgmt"],
            "gateway": d["gateway"], "dns": d["dns"]}

def cloud_seed(cfg, outdir):
    os.makedirs(outdir, exist_ok=True)
    addr = ipaddress.ip_interface(cfg["mgmt"])
    meta = "instance-id: titian-%s\nlocal-hostname: %s\n" % (
        cfg["hostname"], cfg["hostname"])
    user = ("#cloud-config\nhostname: %s\n"
            "users:\n  - name: lab\n    sudo: ALL=(ALL) NOPASSWD:ALL\n"
            "    shell: /bin/bash\n"
            "ssh_pwauth: false\n"
            "runcmd:\n"
            "  - [ sh, -c, \"systemctl enable --now titian titian-api || true\" ]\n"
            % cfg["hostname"])
    net = ("version: 2\nethernets:\n  mgmt:\n"
           "    match: {name: \"e*\"}\n"
           "    addresses: [%s]\n"
           "    routes: [{to: default, via: %s}]\n"
           "    nameservers: {addresses: [%s]}\n"
           % (cfg["mgmt"], cfg["gateway"], cfg["dns"]))
    for name, text in (("meta-data", meta), ("user-data", user),
                       ("network-config", net)):
        with open(os.path.join(outdir, name), "w") as f:
            f.write(text)
    return outdir

def cloud_apply():
    cfg = cloud_cfg()
    if not cfg:
        raise SError("cloud enable needs hostname config first")
    cloud_seed(cfg, sp("cloud-seed"))

# ------------------------------------------------------------ Update
def update_status():
    ver = None
    if IS_LINUX:
        p = run(["dpkg-query", "-W", "-f=${Version}", "titian"])
        ver = p.stdout.strip() or None
    else:
        p = run(["pkg", "query", "%v", "titian"])
        ver = p.stdout.strip() or None
    hist = []
    hp = sp("update-history.json")
    if os.path.isfile(hp):
        try:
            hist = json.load(open(hp))
        except ValueError:
            hist = []
    return {"version": ver, "history": hist[-5:],
            "rollback_available": os.path.isfile(
                sp("update-rollback.pkg"))}

# ------------------------------------------------------------ apply/stop
def apply_svc(svc):
    {"dhcp-relay": relay_apply, "dns-cache": dns_apply,
     "dhcpv6": dhcpv6_apply, "firewall6": fw6_apply,
     "wireguard": wg_apply, "vrrp": vrrp_apply, "flow": flow_apply,
     "cloud": cloud_apply,
     "update": lambda: None}[svc]()

def stop_svc(svc):
    if SKIP:
        return
    if svc == "dhcp-relay":
        run(["pkill", "-F", "/var/run/titian-dhcprelay.pid"])
        if IS_LINUX:
            svc_stop("titian-dhcprelay")
    elif svc == "dns-cache":
        run(["pkill", "-F", "/var/run/titian-dns-cache.pid"])
        if IS_LINUX:
            svc_stop("titian-dns-cache")
    elif svc == "dhcpv6":
        run(["pkill", "-F", "/var/run/titian-dhcpv6.pid"])
        if IS_LINUX:
            svc_stop("titian-dhcpv6")
    elif svc == "firewall6":
        fw_apply()
    elif svc == "wireguard":
        for name in wg_ifaces():
            if IS_LINUX:
                run(["ip", "link", "del", name])
            else:
                run(["ifconfig", name, "destroy"])
    elif svc == "vrrp":
        if IS_LINUX:
            svc_stop("keepalived")
        else:
            cfg = vrrp_cfg()
            if cfg:
                run(["ifconfig", cfg["interface"],
                     "vhid", str(cfg["group"]), "delete"])
    elif svc == "flow":
        run(["pkill", "-F", "/var/run/titian-flow.pid"])

def running(svc):
    if SKIP:
        return None
    checks = {
        "dhcp-relay": ["pgrep", "-f", "titian-dhcprelay.py"],
        "dns-cache": ["pgrep", "-x", "unbound"],
        "dhcpv6": ["pgrep", "-f", "titian-dhcpv6.py"],
        "flow": ["pgrep", "-x", "softflowd"],
        "vrrp": ["pgrep", "-x", "keepalived"],
    }
    if svc == "vrrp" and not IS_LINUX:
        cfg = vrrp_cfg()
        if not cfg:
            return False
        out = run(["ifconfig", cfg["interface"]]).stdout
        return ("vhid %d" % cfg["group"]) in out
    if svc == "wireguard":
        return any(run(["wg", "show", n]).returncode == 0
                   for n in wg_ifaces())
    pidfiles = {"dhcp-relay": "/var/run/titian-dhcprelay.pid",
                "dhcpv6": "/var/run/titian-dhcpv6.pid",
                "dns-cache": ("/run/unbound/titian-dns-cache.pid" if IS_LINUX
                              else "/var/run/unbound/titian-dns-cache.pid"),
                "flow": "/var/run/titian-flow.pid"}
    if svc in pidfiles:
        try:
            pid = int(open(pidfiles[svc]).read().strip())
            os.kill(pid, 0)
            return True
        except (OSError, ValueError):
            # unbound -d may not write a pidfile; fall back to pgrep.
            if svc in checks:
                return run(checks[svc]).returncode == 0
            return False
    if svc in checks:
        return run(checks[svc]).returncode == 0
    return None

def status_data(svc=None):
    st = state()
    out = {}
    for s in ([svc] if svc else SERVICES):
        d = {"enabled": st[s]["enabled"], "running": running(s),
             "config": st[s]["lines"]}
        if s == "dhcpv6":
            d["leases"] = dhcpv6_leases()
        if s == "wireguard":
            sec = wg_secrets()
            d["interfaces"] = [
                {"name": n, "address": c["address"],
                 "listen_port": c["listen_port"],
                 "public_key": (wg_pubkey(sec[n])
                                if n in sec and not SKIP else None),
                 "peers": c["peers"]}
                for n, c in sorted(wg_ifaces().items())]
            d["config"] = [ln for ln in d["config"]]
        if s == "update":
            d.update(update_status())
        out[s] = d
    return out[svc] if svc else out

def show(svc=None):
    data = status_data(svc)
    items = [(svc, data)] if svc else sorted(data.items())
    for name, d in items:
        print("%s: %s, running=%s" % (
            name, "enabled" if d["enabled"] else "disabled",
            d["running"]))
        for ln in d["config"]:
            print("  %s" % ln)
        if name == "dhcpv6":
            for lease in d.get("leases", []):
                print("  lease %s -> %s via %s" % (
                    lease.get("duid"), lease.get("prefix"),
                    lease.get("interface")))
        if name == "wireguard":
            for i in d.get("interfaces", []):
                print("  %s %s port %d pubkey %s peers %d" % (
                    i["name"], i["address"], i["listen_port"],
                    i["public_key"], len(i["peers"])))
        if name == "update":
            print("  version %s rollback_available=%s" % (
                d.get("version"), d.get("rollback_available")))

# ------------------------------------------------------------ CLI args
def validate_ip(s, v6=False):
    try:
        return str(ipaddress.IPv6Address(s) if v6
                   else ipaddress.IPv4Address(s))
    except ValueError:
        raise SError("invalid IP address: %s" % s)

def dispatch(svc, args):
    if svc not in SERVICES:
        raise SError("unknown service: %s" % svc)
    sub, rest = (args[0], args[1:]) if args else ("show", [])
    if sub == "show":
        show(svc); return
    if sub == "json":
        print(json.dumps(status_data(svc))); return
    if sub == "enable":
        enable(svc); return
    if sub in ("disable", "no-enable"):
        disable(svc); return
    if sub == "apply-all":
        if state()[svc]["enabled"]:
            apply_svc(svc)
        return
    # config setters: canonical line built here, CLI passes values
    if svc == "dhcp-relay" and sub in ("server", "no-server"):
        if len(rest) != 4:
            raise SError("usage: dhcp-relay server <ip> <iface> "
                         "<circuit> <remote>")
        ip, iface, circuit, remote = rest
        validate_ip(ip); check_iface(iface)
        for tok in (circuit, remote):
            if not TOKEN.match(tok):
                raise SError("token invalid: %s" % tok)
        line = ("dhcp-relay server %s interface %s circuit %s "
                "remote %s" % (ip, iface, circuit, remote))
        (set_line(svc, line, "dhcp-relay server ") if sub == "server"
         else del_line(svc, line)); return
    if svc == "dns-cache" and sub in ("listen", "no-listen"):
        if len(rest) != 4:
            raise SError("usage: dns-cache listen <ip> <upstream> "
                         "<cache-mb> <allow-cidr>")
        ip, up, cache, allow = rest
        validate_ip(ip); validate_ip(up)
        ipaddress.IPv4Network(allow)
        line = ("dns-cache listen %s upstream %s cache %d allow %s"
                % (ip, up, int(cache), allow))
        (set_line(svc, line, "dns-cache listen ") if sub == "listen"
         else del_line(svc, line)); return
    if svc == "dhcpv6" and sub in ("pool", "no-pool"):
        if len(rest) != 4:
            raise SError("usage: dhcpv6 pool <prefix> <delegate-len> "
                         "<iface> <dns6>")
        pool, delegate, iface, dns = rest
        ipaddress.IPv6Network(pool); validate_ip(dns, v6=True)
        check_iface(iface)
        line = ("dhcpv6 pool %s delegate %d interface %s dns %s"
                % (pool, int(delegate), iface, dns))
        (set_line(svc, line, "dhcpv6 pool ") if sub == "pool"
         else del_line(svc, line)); return
    if svc == "firewall6" and sub in ("filter", "no-filter"):
        if len(rest) != 7:
            raise SError("usage: firewall6 filter <chain> <permit|deny> "
                         "<proto> <src> <dst> <in> <out>")
        chain, act, proto, src, dst, iif, oif = rest
        if chain not in ("forward", "input", "output"):
            raise SError("chain must be forward|input|output")
        if act not in ("permit", "deny"):
            raise SError("action must be permit|deny")
        if proto not in ("tcp", "udp", "icmpv6", "all"):
            raise SError("proto must be tcp|udp|icmpv6|all")
        for net in (src, dst):
            if net != "any":
                ipaddress.IPv6Network(net)
        if chain == "input" and oif != "any":
            raise SError("firewall6 input cannot match out-iface "
                         "(use any)")
        if chain == "output" and iif != "any":
            raise SError("firewall6 output cannot match in-iface "
                         "(use any)")
        if not IS_LINUX and chain == "forward" and oif != "any":
            raise SError("FreeBSD: firewall6 forward cannot match "
                         "out-iface (pf has no equivalent) - use in only")
        check_fw6_iface(iif); check_fw6_iface(oif)
        line = ("firewall6 filter %s %s %s %s %s in %s out %s"
                % (chain, act, proto, src, dst, iif, oif))
        (set_line(svc, line) if sub == "filter"
         else del_line(svc, line)); return
    if svc == "wireguard" and sub in ("interface", "no-interface",
                                      "peer", "no-peer"):
        if sub.endswith("interface"):
            if len(rest) != 3:
                raise SError("usage: wireguard interface <wgN> "
                             "<cidr> <listen-port>")
            name, addr, port = rest
            if not re.match(r"^wg[0-9]{1,2}$", name):
                raise SError("interface must be wg<N>")
            ipaddress.ip_interface(addr)
            line = ("wireguard interface %s address %s listen-port %d"
                    % (name, addr, int(port)))
            (set_line(svc, line, "wireguard interface %s " % name)
             if sub == "interface" else del_line(svc, line)); return
        if len(rest) != 5:
            raise SError("usage: wireguard peer <wgN> <pubkey> "
                         "<endpoint|none> <allowed-cidr> <keepalive>")
        name, pub, endpoint, allowed, keep = rest
        if not re.match(r"^[A-Za-z0-9+/=]{40,50}$", pub):
            raise SError("public key invalid")
        ipaddress.ip_network(allowed)
        line = ("wireguard peer %s public-key %s endpoint %s "
                "allowed %s keepalive %d"
                % (name, pub, endpoint, allowed, int(keep)))
        (set_line(svc, line) if sub == "peer"
         else del_line(svc, line)); return
    if svc == "vrrp" and sub in ("group", "no-group"):
        if len(rest) != 4:
            raise SError("usage: vrrp group <id> <iface> <vip-cidr> "
                         "<priority>")
        gid, iface, vip, prio = rest
        if not 1 <= int(gid) <= 255:
            raise SError("group id 1-255")
        check_iface(iface); ipaddress.ip_interface(vip)
        if not 1 <= int(prio) <= 254:
            raise SError("priority 1-254")
        line = ("vrrp group %d interface %s vip %s priority %d"
                % (int(gid), iface, vip, int(prio)))
        (set_line(svc, line, "vrrp group ") if sub == "group"
         else del_line(svc, line)); return
    if svc == "flow" and sub in ("exporter", "no-exporter"):
        if len(rest) != 5:
            raise SError("usage: flow exporter <ip> <port> "
                         "<5|9|ipfix> <iface> <sampling>")
        ip, port, ver, iface, sampling = rest
        validate_ip(ip); check_iface(iface)
        if ver not in ("5", "9", "ipfix"):
            raise SError("version must be 5|9|ipfix")
        line = ("flow exporter %s port %d version %s interface %s "
                "sampling %d" % (ip, int(port), ver, iface,
                                 int(sampling)))
        (set_line(svc, line, "flow exporter ") if sub == "exporter"
         else del_line(svc, line)); return
    if svc == "cloud" and sub in ("hostname", "no-hostname", "seed"):
        if sub == "seed":
            cfg = cloud_cfg()
            if not cfg:
                raise SError("cloud seed needs hostname config first")
            out = rest[0] if rest else sp("cloud-seed")
            cloud_seed(cfg, out)
            print("cloud: seed written to %s (meta-data, user-data, "
                  "network-config)" % out); return
        if len(rest) != 4:
            raise SError("usage: cloud hostname <name> <mgmt-cidr> "
                         "<gateway> <dns>")
        host, mgmt, gw, dns = rest
        if not TOKEN.match(host):
            raise SError("hostname invalid")
        ipaddress.ip_interface(mgmt); validate_ip(gw); validate_ip(dns)
        line = ("cloud hostname %s mgmt %s gateway %s dns %s"
                % (host, mgmt, gw, dns))
        (set_line(svc, line, "cloud hostname ") if sub == "hostname"
         else del_line(svc, line)); return
    raise SError("usage: %s {show|json|enable|disable|...} ..." % svc)

def main(argv):
    if len(argv) < 2:
        print("Usage: titian-services.py {<service>|all|render-nft6|"
              "render-pf6|has-state} ...", file=sys.stderr)
        return 2
    try:
        cmd, args = argv[1], argv[2:]
        if cmd == "all":
            if args and args[0] == "json":
                print(json.dumps(status_data()))
            elif args and args[0] == "apply-all":
                for s in SERVICES:
                    if state()[s]["enabled"]:
                        try:
                            apply_svc(s)
                        except SError as e:
                            print("Warning(services): %s: %s" % (s, e),
                                  file=sys.stderr)
            else:
                show()
        elif cmd == "render-nft6":
            for ln in fw6_render_nft(args[0]):
                print(ln)
        elif cmd == "render-pf6":
            for ln in fw6_render_pf():
                print(ln)
        elif cmd == "dns-cache-check":
            return dns_cache_check()
        elif cmd == "dns-cache-run":
            return dns_cache_run()
        elif cmd == "has-state":
            return 0 if (fw6_enabled() and fw6_rules()) else 1
        else:
            dispatch(cmd, args)
    except SError as e:
        print("Error(services): %s" % e, file=sys.stderr)
        return 33
    except (ValueError, KeyError, IndexError) as e:
        print("Error(services): invalid argument: %s" % e,
              file=sys.stderr)
        return 33
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
