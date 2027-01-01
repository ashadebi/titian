#!/usr/bin/env python3
# TITIAN Layer 2 helper: CGNAT deterministic port-block allocation
# (RFC 6431 style), SNMP agent config, captive-portal hotspot.
# Own design. State lives in netstate files under
# $TITIAN_STATE_DIR (default /opt/titian/etc/netstate) so the
# existing firewall rebuild (titian-fw.sh apply-all, also run at
# boot) re-renders every Layer 2 rule; startup-config replay of
# the canonical CLI lines rebuilds the same state after a restore.
# POSIX-ish Python 3 stdlib only (Debian + FreeBSD).
import contextlib
import csv
import hashlib
import hmac
import io
import ipaddress
import json
import os
import re
import secrets
import subprocess
import tempfile
import threading
os.environ["PATH"] = ("/usr/local/sbin:/usr/local/bin:/usr/sbin:"
                      "/usr/bin:/sbin:/bin:" + os.environ.get("PATH", ""))
import sys

ROOT = os.environ.get("TITIAN_ROOT", "/opt/titian")
STATE_DIR = os.environ.get("TITIAN_STATE_DIR",
                           os.path.join(ROOT, "etc", "netstate"))
IS_LINUX = sys.platform.startswith("linux")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
IFACE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$")
MAX_SUBSCRIBERS = 8192  # per profile; rendered 2 rules/subscriber
MAX_TOTAL_SUBSCRIBERS = 16384  # all profiles: caps rendered rule count
MAX_CGNAT_RULES = 2 * MAX_TOTAL_SUBSCRIBERS


class L2Error(Exception):
    pass


def state_path(name):
    return os.path.join(STATE_DIR, name)


def read_lines(name):
    p = state_path(name)
    if not os.path.isfile(p):
        return []
    with open(p, "r") as f:
        return [ln.rstrip("\n") for ln in f if ln.strip()
                and not ln.lstrip().startswith("#")]


def _atomic_write(path, data, mode=0o600):
    """Unique O_EXCL temp created at its final mode (state files
    hold community strings / hashes / RADIUS secret), fsync, then
    rename. `data` is text or a callable taking the open file:
    concurrent writers never share/clobber one fixed .tmp name,
    and secret content is never briefly world-readable."""
    if mode is None:
        mode = 0o600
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
        raise L2Error("cannot create temp file in %s" % d)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as f:
            if callable(data):
                data(f)
            else:
                f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_lines(name, lines):
    _atomic_write(state_path(name),
                  lambda f: [f.write(ln + "\n") for ln in lines],
                  mode=0o600)


_lock_state = threading.local()


@contextlib.contextmanager
def state_lock():
    """Serialize netstate read-modify-write across processes
    (portal threads, CLI, reaper). Reentrant within one thread.
    Renderers must stay lock-free: fw_apply() re-enters this file
    as a subprocess while a login holds the lock."""
    depth = getattr(_lock_state, "depth", 0)
    if depth:
        _lock_state.depth = depth + 1
        try:
            yield
        finally:
            _lock_state.depth = depth
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    fd = os.open(state_path(".titian-layer2.lock"),
                 os.O_CREAT | os.O_RDWR, 0o600)
    try:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX)
        _lock_state.depth = 1
        try:
            yield
        finally:
            _lock_state.depth = 0
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def fw_apply():
    """Rebuild firewall backend; rollback is the caller's job."""
    if os.environ.get("TITIAN_SKIP_APPLY") == "1":
        return
    cmd = os.environ.get("TITIAN_FW_CMD",
                         os.path.join(ROOT, "sbin", "titian-fw.sh"))
    p = subprocess.run([cmd, "apply-all"], capture_output=True, text=True)
    if p.returncode != 0:
        raise L2Error("firewall apply FAILED (live unchanged): %s"
                      % ((p.stderr or p.stdout).strip().split("\n")[0]
                         if (p.stderr or p.stdout).strip() else "rc=%d"
                         % p.returncode))


def ensure_forwarding():
    """CGNAT/hotspot transit needs kernel forwarding; pf/nft rules
    alone do not forward (FreeBSD lab 2026-12-31: forwarding=0,
    authenticated client could not transit)."""
    if os.environ.get("TITIAN_SKIP_SERVICE") == "1":
        return
    if IS_LINUX:
        subprocess.run(["sysctl", "-w", "net.ipv4.ip_forward=1"],
                       capture_output=True)
        try:
            with open("/etc/sysctl.d/99-titian-layer2.conf", "w") as f:
                f.write("net.ipv4.ip_forward=1\n")
        except OSError:
            pass
    else:
        subprocess.run(["sysctl", "net.inet.ip.forwarding=1"],
                       capture_output=True)
        _rc_conf_enable("gateway_enable")


def check_iface(ifc, what):
    if not IFACE_RE.match(ifc or ""):
        raise L2Error("%s interface name invalid: %r" % (what, ifc))
    if os.environ.get("TITIAN_SKIP_IFACE_CHECK") == "1":
        return
    if IS_LINUX:
        exists = os.path.isdir("/sys/class/net/" + ifc)
    else:
        exists = subprocess.run(["ifconfig", ifc],
                                capture_output=True).returncode == 0
    if not exists:
        raise L2Error("interface does not exist: %s (see 'show interfaces')"
                      % ifc)
    # mgmt guard, same rule as titian-fw.sh: default-route iface and
    # protected-ifaces list are never Layer 2 in/out interfaces.
    prot = os.path.join(ROOT, "etc", "protected-ifaces")
    if os.path.isfile(prot):
        with open(prot) as f:
            if ifc in [ln.strip() for ln in f]:
                raise L2Error("interface %s is protected (%s) - MUST NOT "
                              "be used here" % (ifc, prot))
    dflt = ""
    try:
        if IS_LINUX:
            out = subprocess.run(["ip", "route", "show", "default"],
                                 capture_output=True, text=True).stdout
            m = re.search(r"\bdev\s+(\S+)", out)
            dflt = m.group(1) if m else ""
        else:
            out = subprocess.run(["netstat", "-rn"], capture_output=True,
                                 text=True).stdout
            for ln in out.splitlines():
                parts = ln.split()
                if parts and parts[0] == "default":
                    dflt = parts[-1]
                    break
    except OSError:
        dflt = ""
    if dflt and ifc == dflt:
        raise L2Error("interface %s is mgmt (default route) - MUST NOT "
                      "be used here" % ifc)


# ------------------------------------------------------------ CGNAT (PBA)
# Canonical netstate line (cgnat.profiles), one profile per line:
#   profile <name> private <cidr> public <start-end> in <if> out <if>
#           block <resolved-size> ports <lo-hi>
# Allocation is a pure function of the line (deterministic, RFC 6431):
# subscriber index = offset from first usable private address;
# blocks-per-public = floor(port-count / block-size);
# public index = idx // blocks-per-public, block = idx % blocks-per-public;
# port block = [lo + block*size, lo + (block+1)*size - 1].
# No per-flow logging is needed to answer "who had public IP:port at
# time T" as long as the profile line is unchanged - that is the point.

def parse_range(s, what):
    m = re.match(r"^([0-9.]+)-([0-9.]+)$", s or "")
    if not m:
        raise L2Error("%s must be <start>-<end>: %s" % (what, s))
    try:
        a = ipaddress.IPv4Address(m.group(1))
        b = ipaddress.IPv4Address(m.group(2))
    except ValueError:
        raise L2Error("%s is not a valid IPv4 range: %s" % (what, s))
    if int(b) < int(a):
        raise L2Error("%s range end before start: %s" % (what, s))
    return a, b


def subscriber_count(net):
    """Arithmetic count, no list: a /0 or /8 must be rejected in
    O(1), not after materializing millions of host objects."""
    if net.prefixlen >= 31:
        return net.num_addresses
    return net.num_addresses - 2


def usable_hosts(net):
    """Subscriber addresses: usable hosts; /31 both, /32 the one.
    Only call after subscriber_count() passed the cap."""
    if subscriber_count(net) > MAX_SUBSCRIBERS:
        raise L2Error("private pool %s has %d subscribers, max %d per "
                      "profile (split the pool)"
                      % (net, subscriber_count(net), MAX_SUBSCRIBERS))
    if net.prefixlen >= 31:
        return list(net)
    return list(net.hosts())


class CgnatProfile(object):
    def __init__(self, name, private, public, in_if, out_if, block, ports):
        self.name = name
        try:
            self.private = ipaddress.IPv4Network(private, strict=True)
        except ValueError as e:
            raise L2Error("private pool must be a network CIDR "
                          "(host bits zero): %s (%s)" % (private, e))
        self.pub_lo, self.pub_hi = parse_range(public, "public pool")
        self.in_if, self.out_if = in_if, out_if
        m = re.match(r"^(\d+)-(\d+)$", ports or "")
        if not m:
            raise L2Error("ports must be <lo>-<hi>: %s" % ports)
        self.port_lo, self.port_hi = int(m.group(1)), int(m.group(2))
        if not (1 <= self.port_lo <= self.port_hi <= 65535):
            raise L2Error("ports out of range 1-65535: %s" % ports)
        self.n_subscribers = subscriber_count(self.private)
        if self.n_subscribers > MAX_SUBSCRIBERS:
            raise L2Error("private pool %s has %d subscribers, max %d per "
                          "profile (split the pool)" % (private,
                          self.n_subscribers, MAX_SUBSCRIBERS))
        self.subscribers = usable_hosts(self.private)
        self.n_pub = int(self.pub_hi) - int(self.pub_lo) + 1
        if block == "auto":
            self.block = self._auto_block()
        else:
            try:
                self.block = int(block)
            except (TypeError, ValueError):
                raise L2Error("block must be auto or a number: %s" % block)
            if not (16 <= self.block <= 65535):
                raise L2Error("block size out of range 16-65535: %s" % block)
        self.blocks_per_pub = (self.port_hi - self.port_lo + 1) // self.block
        if self.blocks_per_pub < 1:
            raise L2Error("block size %d larger than port range %s"
                          % (self.block, ports))
        self.capacity = self.n_pub * self.blocks_per_pub
        if len(self.subscribers) > self.capacity:
            raise L2Error(
                "CGNAT overflow: %d subscribers in %s but capacity is %d "
                "(%d public IP x %d blocks of %d ports in %s) - add public "
                "IPs, shrink block size, or split the private pool; "
                "profile NOT created" % (len(self.subscribers), private,
                self.capacity, self.n_pub, self.blocks_per_pub,
                self.block, ports))

    def _auto_block(self):
        # Largest power of two in [64, 4096] whose capacity still fits
        # every subscriber; overflow at 64 is a hard error.
        port_count = self.port_hi - self.port_lo + 1
        for size in (4096, 2048, 1024, 512, 256, 128, 64):
            if size <= port_count and \
                    self.n_pub * (port_count // size) >= len(self.subscribers):
                return size
        raise L2Error(
            "CGNAT overflow: %d subscribers in %s do not fit %d public "
            "IP(s) even at minimum auto block 64 (ports %d-%d) - add "
            "public IPs or split the private pool; profile NOT created"
            % (len(self.subscribers), self.private, self.n_pub,
               self.port_lo, self.port_hi))

    def canonical(self):
        return ("profile %s private %s public %s-%s in %s out %s "
                "block %d ports %d-%d" % (self.name, self.private,
                self.pub_lo, self.pub_hi, self.in_if, self.out_if,
                self.block, self.port_lo, self.port_hi))

    def allocation(self, idx):
        pub = ipaddress.IPv4Address(int(self.pub_lo)
                                    + idx // self.blocks_per_pub)
        blk = idx % self.blocks_per_pub
        lo = self.port_lo + blk * self.block
        return {"profile": self.name,
                "private_ip": str(self.subscribers[idx]),
                "public_ip": str(pub),
                "port_lo": lo, "port_hi": lo + self.block - 1,
                "block_index": blk}

    def allocations(self):
        return [self.allocation(i) for i in range(len(self.subscribers))]

    def lookup(self, public_ip, port):
        try:
            pub = ipaddress.IPv4Address(public_ip)
        except ValueError:
            raise L2Error("lookup public IP invalid: %s" % public_ip)
        if not (self.pub_lo <= pub <= self.pub_hi):
            return None
        if not (self.port_lo <= port <= self.port_hi):
            return None
        blk = (port - self.port_lo) // self.block
        if blk >= self.blocks_per_pub:
            return None  # tail ports past last full block: unallocated
        idx = (int(pub) - int(self.pub_lo)) * self.blocks_per_pub + blk
        if idx >= len(self.subscribers):
            return None
        return self.allocation(idx)

    def summary(self):
        return {"name": self.name, "private_pool": str(self.private),
                "public_pool": "%s-%s" % (self.pub_lo, self.pub_hi),
                "in_interface": self.in_if, "out_interface": self.out_if,
                "block_size": self.block,
                "port_range": "%d-%d" % (self.port_lo, self.port_hi),
                "subscribers": len(self.subscribers),
                "capacity": self.capacity,
                "blocks_per_public_ip": self.blocks_per_pub}


def cgnat_profiles():
    out = []
    for ln in read_lines("cgnat.profiles"):
        t = ln.split()
        if len(t) != 14 or t[0] != "profile":
            raise L2Error("corrupt cgnat.profiles line: %s" % ln)
        out.append(CgnatProfile(t[1], t[3], t[5], t[7], t[9], t[11], t[13]))
    total = sum(p.n_subscribers for p in out)
    if total > MAX_TOTAL_SUBSCRIBERS:
        raise L2Error("cgnat profiles total %d subscribers (%d rendered "
                      "rules), max %d subscribers / %d rules - delete "
                      "or split profiles" % (total, 2 * total,
                      MAX_TOTAL_SUBSCRIBERS, MAX_CGNAT_RULES))
    return out


def _overlap(a_lo, a_hi, b_lo, b_hi):
    return int(a_lo) <= int(b_hi) and int(b_lo) <= int(a_hi)


def cgnat_validate(new, existing):
    if not NAME_RE.match(new.name):
        raise L2Error("profile name invalid: %s" % new.name)
    for p in existing:
        if p.name == new.name:
            if p.canonical() == new.canonical():
                return "exists"
            raise L2Error("cgnat profile %s already exists with different "
                          "parameters - delete it first" % new.name)
        if new.private.overlaps(p.private):
            raise L2Error("private pool %s overlaps profile %s private "
                          "pool %s" % (new.private, p.name, p.private))
        if _overlap(new.pub_lo, new.pub_hi, p.pub_lo, p.pub_hi):
            raise L2Error("public pool %s-%s overlaps profile %s public "
                          "pool %s-%s" % (new.pub_lo, new.pub_hi, p.name,
                                          p.pub_lo, p.pub_hi))
    if _overlap(new.pub_lo, new.pub_hi, new.private.network_address,
                new.private.broadcast_address):
        raise L2Error("public pool overlaps its own private pool %s"
                      % new.private)
    total = new.n_subscribers + sum(p.n_subscribers for p in existing)
    if total > MAX_TOTAL_SUBSCRIBERS:
        raise L2Error("cgnat total would be %d subscribers (%d rendered "
                      "rules), max %d subscribers / %d rules across all "
                      "profiles - split or delete profiles first"
                      % (total, 2 * total, MAX_TOTAL_SUBSCRIBERS,
                         MAX_CGNAT_RULES))
    # Conflict with plain firewall NAT: an snat whose srcnet overlaps
    # the subscriber pool would shadow/steal CGNAT traffic; an snat
    # target or dnat target inside either pool steals addresses.
    for ln in read_lines("firewall.rules"):
        t = ln.split()
        if len(t) == 4 and t[0] == "snat":
            try:
                src = ipaddress.IPv4Network(t[1], strict=False)
            except ValueError:
                continue
            if src.overlaps(new.private):
                raise L2Error("snat %s overlaps CGNAT private pool %s - "
                              "delete that snat first" % (ln, new.private))
            try:
                tgt = ipaddress.IPv4Address(t[2])
            except ValueError:
                tgt = None
            if tgt is not None and new.pub_lo <= tgt <= new.pub_hi:
                raise L2Error("snat target %s is inside CGNAT public "
                              "pool %s-%s - delete that snat first"
                              % (tgt, new.pub_lo, new.pub_hi))
        elif len(t) == 6 and t[0] == "dnat":
            try:
                tgt = ipaddress.IPv4Address(t[4])
            except ValueError:
                continue
            if tgt in new.private or new.pub_lo <= tgt <= new.pub_hi:
                raise L2Error("dnat target %s is inside CGNAT pool "
                              "(private %s / public %s-%s) - delete "
                              "that dnat first" % (tgt, new.private,
                              new.pub_lo, new.pub_hi))
    # Overlap vs other known pools in state: hotspot subnet and
    # BRAS PPPoE/IPoE pools (bras.conf sits beside netstate).
    known = []
    for ln in read_lines("hotspot.conf"):
        t = ln.split()
        if len(t) == 13 and t[0] == "server":
            known.append(("hotspot subnet", t[4]))
    bras_conf = os.path.join(os.path.dirname(STATE_DIR.rstrip("/")),
                             "bras.conf")
    try:
        with open(bras_conf) as f:
            for ln in f:
                t = ln.split()
                if len(t) == 3 and t[0] in ("pool", "ipoe-pool"):
                    known.append(("bras %s" % t[0],
                                  "%s-%s" % (t[1], t[2])))
    except OSError:
        pass
    for what, spec in known:
        try:
            if "-" in spec and "/" not in spec:
                lo, hi = parse_range(spec, what)
            else:
                net = ipaddress.IPv4Network(spec, strict=False)
                lo, hi = net.network_address, net.broadcast_address
        except (L2Error, ValueError):
            continue
        if _overlap(lo, hi, new.private.network_address,
                    new.private.broadcast_address):
            raise L2Error("%s %s overlaps CGNAT private pool %s"
                          % (what, spec, new.private))
        if _overlap(lo, hi, new.pub_lo, new.pub_hi):
            raise L2Error("%s %s overlaps CGNAT public pool %s-%s"
                          % (what, spec, new.pub_lo, new.pub_hi))
    return "new"


def cgnat_add(args):
    # args: name private public in out block ports
    if len(args) != 7:
        raise L2Error("usage: cgnat add <name> <private-cidr> "
                      "<pub-start-end> <in> <out> <block|auto> <lo-hi>")
    new = CgnatProfile(*args)
    check_iface(new.in_if, "in")
    check_iface(new.out_if, "out")
    if new.in_if == new.out_if:
        raise L2Error("in and out interface must differ")
    with state_lock():
        return _cgnat_add_locked(new)


def _cgnat_add_locked(new):
    existing = cgnat_profiles()
    if cgnat_validate(new, existing) == "exists":
        print("cgnat: profile already exists (not added again): %s"
              % new.canonical())
        return
    ensure_forwarding()
    old = read_lines("cgnat.profiles")
    write_lines("cgnat.profiles", old + [new.canonical()])
    try:
        fw_apply()
    except L2Error:
        write_lines("cgnat.profiles", old)
        raise
    s = new.summary()
    print("cgnat: profile %s added: %d subscribers -> %d public IP, "
          "block %d ports (%d blocks/IP), capacity %d"
          % (s["name"], s["subscribers"], new.n_pub, s["block_size"],
             s["blocks_per_public_ip"], s["capacity"]))


def cgnat_del(args):
    if len(args) != 7:
        raise L2Error("usage: cgnat del <name> <private-cidr> "
                      "<pub-start-end> <in> <out> <block|auto> <lo-hi>")
    # Resolve auto the same way creation did so the canonical line
    # matches even when the operator repeats `block auto`.
    victim = CgnatProfile(*args)
    with state_lock():
        return _cgnat_del_locked(victim)


def _cgnat_del_locked(victim):
    old = read_lines("cgnat.profiles")
    if victim.canonical() not in old:
        print("cgnat: profile does not exist (nothing deleted): %s"
              % victim.canonical())
        return
    write_lines("cgnat.profiles",
                [ln for ln in old if ln != victim.canonical()])
    try:
        fw_apply()
    except L2Error:
        write_lines("cgnat.profiles", old)
        raise
    print("cgnat: profile %s deleted" % victim.name)


def cgnat_show(args):
    profiles = cgnat_profiles()
    if args and args[0] == "profile":
        if len(args) != 2:
            raise L2Error("usage: show cgnat profile <name>")
        profiles = [p for p in profiles if p.name == args[1]]
        if not profiles:
            raise L2Error("cgnat profile not found: %s" % args[1])
    if not profiles:
        print("cgnat: no profiles")
        return
    for p in profiles:
        s = p.summary()
        print("cgnat profile %s: private %s (%d subscribers) public %s "
              "in %s out %s block %d ports %s capacity %d"
              % (s["name"], s["private_pool"], s["subscribers"],
                 s["public_pool"], s["in_interface"], s["out_interface"],
                 s["block_size"], s["port_range"], s["capacity"]))
        if args and args[0] == "profile":
            for a in p.allocations():
                print("  %s -> %s ports %d-%d" % (a["private_ip"],
                      a["public_ip"], a["port_lo"], a["port_hi"]))


def _parse_lookup_port(s):
    try:
        port = int(s)
    except (TypeError, ValueError):
        raise L2Error("lookup port invalid: %s" % s)
    if not 1 <= port <= 65535:
        raise L2Error("lookup port out of range 1-65535: %s" % s)
    return port


def _parse_lookup_ip(s):
    try:
        return ipaddress.IPv4Address(s)
    except ValueError:
        raise L2Error("lookup public IP invalid: %s" % s)


def cgnat_lookup(args):
    if len(args) != 2:
        raise L2Error("usage: show cgnat lookup <public-ip> <port>")
    port = _parse_lookup_port(args[1])
    _parse_lookup_ip(args[0])
    for p in cgnat_profiles():
        hit = p.lookup(args[0], port)
        if hit:
            print("cgnat lookup %s:%d -> profile %s private %s "
                  "(block %d-%d)" % (args[0], port, hit["profile"],
                  hit["private_ip"], hit["port_lo"], hit["port_hi"]))
            return
    print("cgnat lookup %s:%d -> no allocation (unallocated port/IP)"
          % (args[0], port))


def cgnat_export(args):
    if len(args) != 1:
        raise L2Error("usage: show cgnat export <profile>")
    for p in cgnat_profiles():
        if p.name == args[0]:
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            w.writerow(["profile", "private_ip", "public_ip",
                        "port_lo", "port_hi"])
            for a in p.allocations():
                w.writerow([a["profile"], a["private_ip"], a["public_ip"],
                            a["port_lo"], a["port_hi"]])
            sys.stdout.write(buf.getvalue())
            return
    raise L2Error("cgnat profile not found: %s" % args[0])


def cgnat_json(args):
    what = args[0] if args else "profiles"
    profiles = cgnat_profiles()
    if what == "profiles":
        data = {"profiles": [p.summary() for p in profiles]}
    elif what == "profile" and len(args) == 2:
        for p in profiles:
            if p.name == args[1]:
                data = p.summary()
                data["allocations"] = p.allocations()
                break
        else:
            raise L2Error("cgnat profile not found: %s" % args[1])
    elif what == "lookup" and len(args) == 3:
        _parse_lookup_ip(args[1])
        port = _parse_lookup_port(args[2])
        hit = None
        for p in profiles:
            hit = p.lookup(args[1], port)
            if hit:
                break
        data = {"public_ip": args[1], "port": port,
                "allocation": hit}
    elif what == "export" and len(args) == 2:
        for p in profiles:
            if p.name == args[1]:
                buf = io.StringIO()
                w = csv.writer(buf, lineterminator="\n")
                w.writerow(["profile", "private_ip", "public_ip",
                            "port_lo", "port_hi"])
                for a in p.allocations():
                    w.writerow([a["profile"], a["private_ip"],
                                a["public_ip"], a["port_lo"], a["port_hi"]])
                data = {"profile": p.name, "csv": buf.getvalue()}
                break
        else:
            raise L2Error("cgnat profile not found: %s" % args[1])
    else:
        raise L2Error("usage: cgnat json profiles|profile <n>|"
                      "lookup <ip> <port>|export <n>")
    print(json.dumps(data))


# --- renderers consumed by titian-fw.sh (one rule per line) ---

def iface_exists(ifc):
    if os.environ.get("TITIAN_SKIP_IFACE_CHECK") == "1":
        return True
    if IS_LINUX:
        return os.path.isdir("/sys/class/net/" + ifc)
    return subprocess.run(["ifconfig", ifc],
                          capture_output=True).returncode == 0



def render_nft(chain):
    lines = _hotspot_nft(chain)
    for p in cgnat_profiles():
        # A profile whose interface vanished (ephemeral veth, renamed
        # NIC) must not fail the whole nft load: nft -c rejects the
        # entire ruleset for one missing interface, leaving the box
        # with NO firewall table after reboot (lab 2027-01-01).
        if not (iface_exists(p.in_if) and iface_exists(p.out_if)):
            print("warning: cgnat profile %s skipped in nft render: "
                  "interface %s/%s missing" % (p.name, p.in_if, p.out_if),
                  file=sys.stderr)
            continue
        if chain == "forward":
            # After operator filter rules (fw script appends us last):
            # an explicit operator deny still wins over CGNAT transit.
            lines.append('add rule inet titian forward iif "%s" oif "%s" '
                         'ip saddr %s accept'
                         % (p.in_if, p.out_if, p.private))
        elif chain == "postrouting":
            for a in p.allocations():
                lines.append(
                    'add rule inet titian postrouting oif "%s" '
                    'ip saddr %s meta l4proto { tcp, udp } '
                    'snat ip to %s:%d-%d' % (p.out_if, a["private_ip"],
                    a["public_ip"], a["port_lo"], a["port_hi"]))
                lines.append(
                    'add rule inet titian postrouting oif "%s" '
                    'ip saddr %s meta l4proto != { tcp, udp } '
                    'snat ip to %s' % (p.out_if, a["private_ip"],
                                       a["public_ip"]))
    return lines


def render_pf(kind):
    lines = _hotspot_pf(kind)
    for p in cgnat_profiles():
        if not (iface_exists(p.in_if) and iface_exists(p.out_if)):
            print("warning: cgnat profile %s skipped in pf render: "
                  "interface %s/%s missing" % (p.name, p.in_if, p.out_if),
                  file=sys.stderr)
            continue
        if kind == "nat":
            for a in p.allocations():
                # proto-specific first: pf translation is first-match.
                lines.append("nat on %s inet proto { tcp, udp } from %s "
                             "to any -> %s port %d:%d"
                             % (p.out_if, a["private_ip"], a["public_ip"],
                                a["port_lo"], a["port_hi"]))
                lines.append("nat on %s inet from %s to any -> %s"
                             % (p.out_if, a["private_ip"], a["public_ip"]))
        elif kind == "filter":
            lines.append("pass in quick on %s inet from %s to any"
                         % (p.in_if, p.private))
    return lines


def has_state():
    st = hotspot_state()
    return bool(cgnat_profiles()) or bool(st["enabled"] and st["server"])


# ------------------------------------------------------------ SNMP agent
# net-snmp snmpd is the agent (IF-MIB incl. ifXTable 64-bit counters
# and HOST-RESOURCES-MIB come from its interface/host modules; we do
# not reimplement an SNMP stack). Titian owns the generated config;
# state is netstate/snmp.conf, one canonical line per item:
#   community <name> source <cidr>
#   listen <ip> port <port>
#   location <token> | contact <token> | enable
# Read-only communities only. The community string is a credential:
# CLI show displays it to the root operator, the JSON API never does.

SNMP_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}$")


def snmp_state():
    st = {"communities": [], "listen": None, "location": None,
          "contact": None, "enabled": False}
    for ln in read_lines("snmp.conf"):
        t = ln.split()
        if len(t) == 4 and t[0] == "community" and t[2] == "source":
            st["communities"].append({"name": t[1], "source": t[3]})
        elif len(t) == 4 and t[0] == "listen" and t[2] == "port":
            st["listen"] = {"ip": t[1], "port": int(t[3])}
        elif len(t) == 2 and t[0] == "location":
            st["location"] = t[1]
        elif len(t) == 2 and t[0] == "contact":
            st["contact"] = t[1]
        elif t == ["enable"]:
            st["enabled"] = True
        else:
            raise L2Error("corrupt snmp.conf line: %s" % ln)
    return st


def snmp_render_conf(st):
    listen = st["listen"] or {"ip": "127.0.0.1", "port": 161}
    lines = ["# generated by titian-layer2.py - do not edit manually",
             "# source of truth: netstate/snmp.conf (CLI: configure > snmp)",
             "agentaddress udp:%s:%d" % (listen["ip"], listen["port"]),
             "master agentx",
             "sysServices 72"]
    if st["location"]:
        lines.append("sysLocation %s" % st["location"])
    if st["contact"]:
        lines.append("sysContact %s" % st["contact"])
    # HOST-RESOURCES disk table; interface table (IF-MIB/ifXTable
    # with 64-bit HC counters) is in the agent by default.
    lines.append("includeAllDisks 10%")
    for c in st["communities"]:
        # rocommunity <community> <source-cidr>: read-only, source ACL.
        lines.append("rocommunity %s %s" % (c["name"], c["source"]))
    return "\n".join(lines) + "\n"


def snmp_conf_path():
    if os.environ.get("TITIAN_SNMPD_CONF"):
        return os.environ["TITIAN_SNMPD_CONF"]
    return ("/etc/snmp/snmpd.conf" if IS_LINUX
            else "/usr/local/etc/snmp/snmpd.conf")


def snmp_apply():
    st = snmp_state()
    if not st["enabled"]:
        return "disabled"
    if not st["communities"]:
        raise L2Error("snmp enable needs at least one community "
                      "(community <name> source <cidr>)")
    if os.environ.get("TITIAN_SKIP_SERVICE") != "1":
        import shutil
        if not shutil.which(os.environ.get("TITIAN_SNMPD_BIN", "snmpd")):
            raise L2Error("snmpd binary not found - install net-snmp "
                          "first (Debian: apt install snmpd; FreeBSD: "
                          "pkg install net-snmp), then enable again")
    path = snmp_conf_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.path.isfile(path) and not os.path.isfile(path + ".titian-bak"):
        import shutil
        shutil.copyfile(path, path + ".titian-bak")
    tmp = "%s.tmp-%s" % (path, secrets.token_hex(8))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.fchmod(fd, 0o600)  # contains community strings
    with os.fdopen(fd, "w") as f:
        f.write(snmp_render_conf(st))
    if not IS_LINUX:
        # FreeBSD net-snmp drops to user snmpd and must read the
        # config; root-owned 600 is silently ignored there (lab
        # 2026-12-31: agent listened on *:161 with no communities).
        try:
            import pwd
            os.chown(tmp, pwd.getpwnam("snmpd").pw_uid, -1)
        except (KeyError, OSError):
            pass
    os.replace(tmp, path)
    if os.environ.get("TITIAN_SKIP_SERVICE") == "1":
        return "config-written"
    if IS_LINUX:
        p = subprocess.run(["systemctl", "restart", "snmpd"],
                           capture_output=True, text=True)
        if p.returncode != 0:
            p = subprocess.run(["service", "snmpd", "restart"],
                               capture_output=True, text=True)
    else:
        _rc_conf_enable("snmpd_enable")
        p = subprocess.run(["service", "snmpd", "restart"],
                           capture_output=True, text=True)
    if p.returncode != 0:
        raise L2Error("snmpd restart FAILED: %s"
                      % ((p.stderr or p.stdout).strip().split("\n")[0]
                         if (p.stderr or p.stdout).strip()
                         else "rc=%d" % p.returncode))
    return "running"


def _rc_conf_enable(key):
    # FreeBSD: persist service enable in rc.conf inside a marker block.
    try:
        cur = open("/etc/rc.conf").read() if os.path.isfile(
            "/etc/rc.conf") else ""
    except OSError:
        return
    if key + "=" in cur:
        return
    with open("/etc/rc.conf", "a") as f:
        f.write('\n#-TITIAN-L2-#\n%s="YES"\n#-ENDTITIAN-L2-#\n' % key)


def _snmp_mutate(new_lines):
    with state_lock():
        return _snmp_mutate_locked(new_lines)


def _snmp_mutate_locked(new_lines):
    old = read_lines("snmp.conf")
    write_lines("snmp.conf", new_lines)
    try:
        snmp_apply()
    except L2Error:
        write_lines("snmp.conf", old)
        raise


def snmp_add_community(args):
    if len(args) != 2:
        raise L2Error("usage: snmp community <name> <source-cidr>")
    name, source = args
    if not SNMP_TOKEN_RE.match(name):
        raise L2Error("community name invalid: %s" % name)
    try:
        net = ipaddress.IPv4Network(source, strict=True)
    except ValueError:
        raise L2Error("source must be a network CIDR: %s" % source)
    line = "community %s source %s" % (name, net)
    lines = read_lines("snmp.conf")
    if line in lines:
        print("snmp: community already exists (not added again)")
        return
    for ln in lines:
        t = ln.split()
        if len(t) == 4 and t[0] == "community" and t[1] == name:
            raise L2Error("community %s already exists with source %s - "
                          "delete it first" % (name, t[3]))
    _snmp_mutate(lines + [line])
    print("snmp: community %s allowed from %s (read-only)" % (name, net))


def snmp_del_community(args):
    if len(args) != 2:
        raise L2Error("usage: snmp no-community <name> <source-cidr>")
    line = "community %s source %s" % (args[0], args[1])
    lines = read_lines("snmp.conf")
    if line not in lines:
        print("snmp: community does not exist (nothing deleted)")
        return
    _snmp_mutate([ln for ln in lines if ln != line])
    print("snmp: community %s deleted" % args[0])


def snmp_set_listen(args):
    if len(args) != 2:
        raise L2Error("usage: snmp listen <ip> <port>")
    try:
        ip = ipaddress.IPv4Address(args[0])
        port = int(args[1])
    except ValueError:
        raise L2Error("listen must be <ipv4> <port>: %s %s" % tuple(args))
    if not 1 <= port <= 65535:
        raise L2Error("listen port out of range 1-65535: %s" % args[1])
    line = "listen %s port %d" % (ip, port)
    lines = [ln for ln in read_lines("snmp.conf")
             if not ln.startswith("listen ")]
    _snmp_mutate(lines + [line])
    print("snmp: listen %s:%d (udp)" % (ip, port))


def snmp_del_listen(args):
    line = "listen %s port %s" % (args[0], args[1]) if len(args) == 2 \
        else None
    lines = read_lines("snmp.conf")
    if line not in lines:
        print("snmp: listen does not exist (nothing deleted)")
        return
    _snmp_mutate([ln for ln in lines if ln != line])
    print("snmp: listen deleted (default 127.0.0.1:161 when enabled)")


def snmp_set_token(kind, args):
    if len(args) != 1 or not SNMP_TOKEN_RE.match(args[0]):
        raise L2Error("usage: snmp %s <token> (no spaces)" % kind)
    lines = [ln for ln in read_lines("snmp.conf")
             if not ln.startswith(kind + " ")]
    _snmp_mutate(lines + ["%s %s" % (kind, args[0])])
    print("snmp: %s set" % kind)


def snmp_del_token(kind, args):
    line = "%s %s" % (kind, args[0]) if len(args) == 1 else None
    lines = read_lines("snmp.conf")
    if line not in lines:
        print("snmp: %s does not exist (nothing deleted)" % kind)
        return
    _snmp_mutate([ln for ln in lines if ln != line])
    print("snmp: %s deleted" % kind)


def snmp_enable(args):
    lines = read_lines("snmp.conf")
    if "enable" in lines:
        print("snmp: already enabled")
        snmp_apply()
        return
    _snmp_mutate(lines + ["enable"])
    st = snmp_state()
    listen = st["listen"] or {"ip": "127.0.0.1", "port": 161}
    print("snmp: enabled, agent udp:%s:%d, %d communit%s (read-only)"
          % (listen["ip"], listen["port"], len(st["communities"]),
             "y" if len(st["communities"]) == 1 else "ies"))


def snmp_disable(args):
    lines = read_lines("snmp.conf")
    if "enable" not in lines:
        print("snmp: already disabled")
        return
    write_lines("snmp.conf", [ln for ln in lines if ln != "enable"])
    if os.environ.get("TITIAN_SKIP_SERVICE") != "1":
        cmd = (["systemctl", "stop", "snmpd"] if IS_LINUX
               else ["service", "snmpd", "stop"])
        subprocess.run(cmd, capture_output=True)
    print("snmp: disabled (config kept, agent stopped)")


def snmp_running():
    if os.environ.get("TITIAN_SKIP_SERVICE") == "1":
        return None
    if IS_LINUX:
        p = subprocess.run(["systemctl", "is-active", "snmpd"],
                           capture_output=True, text=True)
        return p.stdout.strip() == "active"
    p = subprocess.run(["service", "snmpd", "status"],
                       capture_output=True, text=True)
    return p.returncode == 0


def snmp_status_data():
    st = snmp_state()
    listen = st["listen"] or {"ip": "127.0.0.1", "port": 161}
    return {"enabled": st["enabled"], "running": snmp_running(),
            "listen": listen,
            # Community values are credentials: API shows ACL only.
            "community_sources": [c["source"] for c in st["communities"]],
            "community_count": len(st["communities"]),
            "location": st["location"], "contact": st["contact"],
            "config_path": snmp_conf_path(),
            "mibs": ["SNMPv2-MIB system", "IF-MIB ifTable/ifXTable "
                     "(64-bit HC counters)", "HOST-RESOURCES-MIB"]}


def snmp_show(args):
    st = snmp_state()
    d = snmp_status_data()
    print("snmp: %s, agent %s, listen udp:%s:%d"
          % ("enabled" if d["enabled"] else "disabled",
             {True: "running", False: "not running",
              None: "unknown"}[d["running"]],
             d["listen"]["ip"], d["listen"]["port"]))
    for c in st["communities"]:
        print("  community %s source %s (read-only)"
              % (c["name"], c["source"]))
    if not st["communities"]:
        print("  (no communities - enable will be rejected)")
    if st["location"]:
        print("  location %s" % st["location"])
    if st["contact"]:
        print("  contact %s" % st["contact"])
    print("  config %s (generated, mode 600)" % d["config_path"])
    print("  MIBs: %s" % "; ".join(d["mibs"]))


def snmp_json(args):
    print(json.dumps(snmp_status_data()))


def snmp_dispatch(args):
    sub, rest = (args[0], args[1:]) if args else ("show", [])
    table = {"community": snmp_add_community,
             "no-community": snmp_del_community,
             "listen": snmp_set_listen, "no-listen": snmp_del_listen,
             "location": lambda a: snmp_set_token("location", a),
             "no-location": lambda a: snmp_del_token("location", a),
             "contact": lambda a: snmp_set_token("contact", a),
             "no-contact": lambda a: snmp_del_token("contact", a),
             "enable": snmp_enable, "disable": snmp_disable,
             "apply-all": lambda a: snmp_apply(),
             "show": snmp_show, "json": snmp_json}
    if sub not in table:
        raise L2Error("usage: snmp {community|no-community|listen|"
                      "no-listen|location|contact|enable|disable|"
                      "show|json} ...")
    table[sub](rest)


# ------------------------------------------------------- captive portal
# Hotspot: dnsmasq (DHCP + DNS) on the hotspot interface, a small
# portal daemon (titian-hotspot-portal.py) for login/logout, and
# firewall rendering in the same nft/pf rebuild as everything else.
# Unauthenticated clients may only DHCP, DNS (gateway), the portal,
# and walled-garden IPs; HTTP is redirected to the portal. HTTPS
# cannot be redirected honestly (certificate/HSTS) - the OS captive
# detection probe over HTTP is what opens the portal; see panduan.
# State: netstate/hotspot.conf (canonical CLI lines),
# hotspot-secrets.conf (mode 600: user/voucher hashes + RADIUS
# secret, never in startup-config), hotspot-sessions.json.

import hashlib
import socket
import struct
import time

HOTSPOT_PORTAL_PORT = 8880
DOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,253}$")
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def hotspot_state():
    st = {"profiles": {}, "server": None, "walled": [], "enabled": False,
          "radius": None}
    for ln in read_lines("hotspot.conf"):
        t = ln.split()
        if len(t) == 10 and t[0] == "profile":
            st["profiles"][t[1]] = {"name": t[1], "download_kbps": int(t[3]),
                                    "upload_kbps": int(t[5]),
                                    "session_seconds": int(t[7]),
                                    "idle_seconds": int(t[9])}
        elif len(t) == 13 and t[0] == "server":
            st["server"] = {"interface": t[2], "subnet": t[4],
                            "gateway": t[6], "pool": t[8], "dns": t[10],
                            "uplink": t[12]}
        elif len(t) == 2 and t[0] == "walled":
            st["walled"].append(t[1])
        elif t == ["enable"]:
            st["enabled"] = True
        else:
            raise L2Error("corrupt hotspot.conf line: %s" % ln)
    sec = _hotspot_secrets()
    if sec["radius"]:
        st["radius"] = {"server": sec["radius"]["server"],
                        "port": sec["radius"]["port"]}
    return st


def _hotspot_secrets():
    out = {"users": {}, "vouchers": {}, "radius": None}
    for ln in read_lines("hotspot-secrets.conf"):
        t = ln.split()
        if len(t) == 6 and t[0] == "user":
            out["users"][t[1]] = {"profile": t[3], "hash": t[5]}
        elif len(t) == 6 and t[0] == "voucher":
            out["vouchers"][t[1]] = {"profile": t[3], "used_by": t[5]}
        elif len(t) == 6 and t[0] == "radius":
            out["radius"] = {"server": t[1], "port": int(t[3]),
                             "secret": t[5]}
    return out


def _write_secrets(sec):
    lines = []
    for name in sorted(sec["users"]):
        u = sec["users"][name]
        lines.append("user %s profile %s hash %s"
                     % (name, u["profile"], u["hash"]))
    for code_hash in sorted(sec["vouchers"]):
        v = sec["vouchers"][code_hash]
        lines.append("voucher %s profile %s used-by %s"
                     % (code_hash, v["profile"], v["used_by"]))
    if sec["radius"]:
        r = sec["radius"]
        lines.append("radius %s port %d secret %s"
                     % (r["server"], r["port"], r["secret"]))
    _atomic_write(state_path("hotspot-secrets.conf"),
                  lambda f: [f.write(ln + "\n") for ln in lines],
                  mode=0o600)


def _hash_secret(salt, value):
    return hashlib.sha256(("%s:%s" % (salt, value)).encode()).hexdigest()


def hotspot_sessions():
    p = state_path("hotspot-sessions.json")
    if not os.path.isfile(p):
        return []
    try:
        with open(p) as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (ValueError, OSError):
        return []


def _write_sessions(sessions):
    _atomic_write(state_path("hotspot-sessions.json"),
                  lambda f: json.dump(sessions, f, indent=1,
                                      sort_keys=True),
                  mode=0o600)


def _session_expired(sess, now=None):
    now = now or time.time()
    if sess.get("expires") and now >= sess["expires"]:
        return "session-timeout"
    idle = sess.get("idle_seconds") or 0
    if idle and now - sess.get("last_seen", sess.get("started", now)) > idle:
        return "idle-timeout"
    return None


def _live_sessions(now=None):
    """Unexpired sessions, read-only. Renderers use this: they run
    inside fw_apply() while a login may hold state_lock, so they
    must never lock, write, or send accounting."""
    now = now or time.time()
    return [s for s in hotspot_sessions()
            if not _session_expired(s, now)]


def hotspot_prune_sessions(now=None):
    """Drop expired/idle sessions; return (kept, dropped)."""
    now = now or time.time()
    with state_lock():
        kept, dropped = [], []
        for s in hotspot_sessions():
            (dropped if _session_expired(s, now) else kept).append(s)
        if dropped:
            _write_sessions(kept)
    for _s in dropped:
        radius_acct(_s, "stop")
    return kept, dropped


def hotspot_touch(session_id, now=None):
    """Refresh last_seen under lock (portal status page / reaper)."""
    with state_lock():
        sessions = hotspot_sessions()
        for s in sessions:
            if s["id"] == session_id:
                s["last_seen"] = int(now or time.time())
        _write_sessions(sessions)


def hotspot_refresh_last_seen(session_ids, now=None):
    if not session_ids:
        return
    with state_lock():
        sessions = hotspot_sessions()
        for s in sessions:
            if s["id"] in session_ids:
                s["last_seen"] = int(now or time.time())
        _write_sessions(sessions)


# --- RADIUS PAP client (own implementation, RFC 2865) ---
def _radius_attr(atype, value):
    if isinstance(value, str):
        value = value.encode()
    return struct.pack("BB", atype, len(value) + 2) + value


def radius_auth(server, port, secret, username, password, client_ip,
                client_mac, timeout=5):
    """Return (ok, attrs_dict). attrs may carry session/idle timeout
    and rate limits (WISPr + vendor rate-limit string)."""
    ident = int(time.time()) & 0xFF
    req_auth = os.urandom(16)
    # User-Password hiding: XOR with MD5(secret + req_auth [+ prev]).
    pw = password.encode()
    pw += b"\x00" * ((16 - len(pw) % 16) % 16 or 16)
    hidden, prev = b"", req_auth
    for i in range(0, len(pw), 16):
        digest = hashlib.md5(secret.encode() + prev).digest()
        block = bytes(a ^ b for a, b in zip(pw[i:i + 16], digest))
        hidden += block
        prev = block
    attrs = b"".join([
        _radius_attr(1, username),                 # User-Name
        _radius_attr(2, hidden),                   # User-Password
        _radius_attr(4, socket.inet_aton("127.0.0.1")),  # NAS-IP (set below)
        _radius_attr(32, "titian-hotspot"),        # NAS-Identifier
        _radius_attr(31, client_mac or ""),        # Calling-Station-Id
        _radius_attr(8, socket.inet_aton(client_ip)),    # Framed-IP
        _radius_attr(61, struct.pack(">I", 19)),   # NAS-Port-Type Wireless
    ])
    # NAS-IP-Address: source address the OS would use toward server.
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect((server, port))
        nas_ip = probe.getsockname()[0]
        probe.close()
        attrs = attrs.replace(socket.inet_aton("127.0.0.1"),
                              socket.inet_aton(nas_ip), 1)
    except OSError:
        pass
    # Message-Authenticator (attr 80, BlastRADIUS mitigation):
    # HMAC-MD5(secret, packet with MA zeroed). FreeRADIUS >=3.2.x
    # auto-requires it once any client sends it; without it the
    # Access-Request is silently dropped (lab 2027-01-01).
    attrs += _radius_attr(80, b"\x00" * 16)
    packet = struct.pack(">BBH", 1, ident, 20 + len(attrs)) + req_auth + attrs
    ma = hmac.new(secret.encode(), packet, hashlib.md5).digest()
    packet = packet[:-16] + ma
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    data = None
    try:
        # Retransmit the identical packet (same Identifier +
        # Request Authenticator) on timeout, RFC 2865 style: one
        # lost UDP datagram must not fail the login.
        for _attempt in range(3):
            sock.sendto(packet, (server, port))
            try:
                data, _ = sock.recvfrom(4096)
                break
            except socket.timeout:
                continue
    except OSError as e:
        raise L2Error("RADIUS server %s:%d unreachable: %s"
                      % (server, port, e))
    finally:
        sock.close()
    if data is None:
        raise L2Error("RADIUS server %s:%d unreachable: no reply "
                      "after 3 attempts" % (server, port))
    if len(data) < 20:
        raise L2Error("RADIUS reply too short")
    code, rident, length = struct.unpack(">BBH", data[:4])
    if rident != ident:
        raise L2Error("RADIUS reply identifier mismatch")
    # Verify Response Authenticator: MD5(code+id+len+req_auth+attrs+secret)
    expect = hashlib.md5(data[:4] + req_auth + data[20:length]
                         + secret.encode()).digest()
    if expect != data[4:20]:
        raise L2Error("RADIUS reply authenticator mismatch "
                      "(wrong secret?)")
    out = {}
    pos = 20
    while pos + 2 <= length:
        atype, alen = data[pos], data[pos + 1]
        if alen < 2 or pos + alen > length:
            break
        val = data[pos + 2:pos + alen]
        if atype == 27 and len(val) == 4:
            out["session_seconds"] = struct.unpack(">I", val)[0]
        elif atype == 28 and len(val) == 4:
            out["idle_seconds"] = struct.unpack(">I", val)[0]
        elif atype == 26 and len(val) >= 6:  # Vendor-Specific
            vendor = struct.unpack(">I", val[:4])[0]
            vtype, vlen = val[4], val[5]
            vval = val[6:4 + vlen]
            if vendor == 14122 and vtype == 7 and len(vval) == 4:
                out["download_kbps"] = struct.unpack(">I", vval)[0] // 1000
            elif vendor == 14122 and vtype == 8 and len(vval) == 4:
                out["upload_kbps"] = struct.unpack(">I", vval)[0] // 1000
            elif vtype == 8:
                # Vendor rate-limit string "rx/tx" (bits/s or with
                # suffix); first value is client upload, second
                # download from the NAS point of view.
                m = re.match(rb"^(\d+)([kKmM]?)/(\d+)([kKmM]?)", vval)
                if m:
                    mult = {b"": 1, b"k": 1000, b"K": 1000,
                            b"m": 1000000, b"M": 1000000}
                    out["upload_kbps"] = (int(m.group(1))
                                          * mult[m.group(2)]) // 1000
                    out["download_kbps"] = (int(m.group(3))
                                            * mult[m.group(4)]) // 1000
        pos += alen
    return code == 2, out  # 2 = Access-Accept, 3 = Access-Reject


def radius_acct(sess, status, timeout=5):
    """RADIUS accounting (RFC 2866) Start/Stop for hotspot sessions
    authenticated via RADIUS. Accounting port = auth port + 1
    (1812 -> 1813 convention). Best-effort: returns True on
    Accounting-Response, False otherwise; never raises, so an
    accounting outage does not block login/logout."""
    try:
        return _radius_acct(sess, status, timeout)
    except Exception:
        return False


def _radius_acct(sess, status, timeout=5):
    if not sess or sess.get("auth") != "radius":
        return False
    sec = _hotspot_secrets()
    if not sec["radius"]:
        return False
    server = sec["radius"]["server"]
    port = sec["radius"]["port"] + 1
    secret = sec["radius"]["secret"]
    # Acct-Status-Type: 1=Start, 2=Stop
    status_code = 1 if status == "start" else 2
    attrs = [
        _radius_attr(1, sess.get("user", "")),            # User-Name
        _radius_attr(40, struct.pack(">I", status_code)), # Acct-Status-Type
        _radius_attr(44, sess.get("id", "")),             # Acct-Session-Id
        _radius_attr(32, "titian-hotspot"),               # NAS-Identifier
        _radius_attr(31, sess.get("mac") or ""),          # Calling-Station-Id
        _radius_attr(8, socket.inet_aton(sess["ip"])),    # Framed-IP
        _radius_attr(61, struct.pack(">I", 19)),          # NAS-Port-Type
        _radius_attr(45, struct.pack(">I", 1)),           # Acct-Authentic RADIUS
    ]
    if status_code == 2:
        elapsed = max(0, int(time.time()) - int(sess.get("started", 0)))
        attrs.append(_radius_attr(46, struct.pack(">I", elapsed)))  # Acct-Session-Time
        attrs.append(_radius_attr(49, struct.pack(">I", 1)))  # Acct-Terminate-Cause User-Request
    # NAS-IP-Address from route toward server (same as radius_auth).
    nas_ip = "127.0.0.1"
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect((server, port))
        nas_ip = probe.getsockname()[0]
        probe.close()
    except OSError:
        pass
    attrs.insert(1, _radius_attr(4, socket.inet_aton(nas_ip)))
    blob = b"".join(attrs)
    ident = int(time.time()) & 0xFF
    # Request Authenticator = MD5(code+id+len+16 zero octets+attrs+secret)
    header = struct.pack(">BBH", 4, ident, 20 + len(blob))
    req_auth = hashlib.md5(header + b"\x00" * 16 + blob
                           + secret.encode()).digest()
    packet = header + req_auth + blob
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        # One retransmit (RFC 2866) before giving up.
        for _ in range(2):
            sock.sendto(packet, (server, port))
            try:
                data, _ = sock.recvfrom(4096)
                break
            except socket.timeout:
                continue
        else:
            return False
    except OSError:
        return False
    finally:
        sock.close()
    if len(data) < 20 or data[0] != 5 or data[1] != ident:  # 5=Accounting-Response
        return False
    length = struct.unpack(">H", data[2:4])[0]
    expect = hashlib.md5(data[:4] + req_auth + data[20:length]
                         + secret.encode()).digest()
    return expect == data[4:20]



def hotspot_authenticate(username, password, voucher, client_ip,
                         client_mac):
    """Return session dict fields or raise L2Error with user message."""
    st = hotspot_state()
    sec = _hotspot_secrets()
    profile_name, auth_kind, display = None, None, None
    overrides = {}
    if voucher:
        code_hash = _hash_secret("voucher", voucher)
        v = sec["vouchers"].get(code_hash)
        if not v:
            raise L2Error("voucher tidak dikenal")
        if v["used_by"] not in ("-", client_mac or "-"):
            raise L2Error("voucher sudah dipakai perangkat lain")
        profile_name, auth_kind, display = v["profile"], "voucher", "voucher"
        # NOT consumed here: hotspot_login claims it atomically
        # under state_lock and rolls the claim back if fw_apply
        # fails, so a failed login never burns a voucher.
    elif username:
        display = username
        local = sec["users"].get(username)
        if local and local["hash"] == _hash_secret(username, password or ""):
            profile_name, auth_kind = local["profile"], "local"
        elif sec["radius"]:
            ok, overrides = radius_auth(
                sec["radius"]["server"], sec["radius"]["port"],
                sec["radius"]["secret"], username, password or "",
                client_ip, client_mac)
            if not ok:
                raise L2Error("login ditolak server RADIUS")
            # RADIUS user without local profile: first profile wins,
            # rate/timeout attributes override it when present.
            profile_name = (local["profile"] if local else
                            sorted(st["profiles"])[0]
                            if st["profiles"] else None)
            auth_kind = "radius"
        else:
            raise L2Error("username/password salah")
    else:
        raise L2Error("isi username+password atau voucher")
    prof = st["profiles"].get(profile_name or "")
    if not prof:
        raise L2Error("profil hotspot belum dikonfigurasi operator")
    now = int(time.time())
    session_seconds = overrides.get("session_seconds") \
        or prof["session_seconds"]
    return {"id": hashlib.sha256(("%s|%s|%d|%s" % (client_ip,
            client_mac, now, os.urandom(8).hex())).encode()
            ).hexdigest()[:12],
            "_voucher_hash": (_hash_secret("voucher", voucher)
                              if voucher else None),
            "user": display, "ip": client_ip, "mac": client_mac or "",
            "profile": profile_name, "auth": auth_kind,
            "download_kbps": overrides.get("download_kbps")
            or prof["download_kbps"],
            "upload_kbps": overrides.get("upload_kbps")
            or prof["upload_kbps"],
            "idle_seconds": overrides.get("idle_seconds")
            or prof["idle_seconds"],
            "started": now, "last_seen": now,
            "expires": now + session_seconds if session_seconds else 0}


def hotspot_login(username, password, voucher, client_ip, client_mac):
    sess = hotspot_authenticate(username, password, voucher,
                                client_ip, client_mac)
    voucher_hash = sess.pop("_voucher_hash", None)
    hotspot_prune_sessions()
    with state_lock():
        prev_used_by = None
        if voucher_hash:
            sec = _hotspot_secrets()
            v = sec["vouchers"].get(voucher_hash)
            if not v:
                raise L2Error("voucher tidak dikenal")
            if v["used_by"] not in ("-", client_mac or "-"):
                raise L2Error("voucher sudah dipakai perangkat lain")
            prev_used_by = v["used_by"]
            v["used_by"] = client_mac or "-"
            _write_secrets(sec)
        kept = [x for x in hotspot_sessions()
                if not (x["ip"] == client_ip
                        and x.get("mac") == sess["mac"])]
        kept.append(sess)
        _write_sessions(kept)
        try:
            fw_apply()
        except L2Error:
            # Roll back session AND voucher claim: the voucher is
            # only consumed once the firewall actually applied.
            _write_sessions([x for x in hotspot_sessions()
                             if x["id"] != sess["id"]])
            if voucher_hash:
                sec = _hotspot_secrets()
                v = sec["vouchers"].get(voucher_hash)
                if v and v["used_by"] == (client_mac or "-"):
                    v["used_by"] = prev_used_by
                    _write_secrets(sec)
            raise
    radius_acct(sess, "start")
    return sess


def hotspot_kick(ip):
    hotspot_prune_sessions()
    with state_lock():
        kept = hotspot_sessions()
        victim = [x for x in kept if x["ip"] == ip]
        if not victim:
            return None
        _write_sessions([x for x in kept if x["ip"] != ip])
        try:
            fw_apply()
        except L2Error:
            _write_sessions(kept)
            raise
    radius_acct(victim[0], "stop")
    return victim[0]


def hotspot_logout(ip, mac):
    with state_lock():
        kept = hotspot_sessions()
        rest = [x for x in kept
                if not (x["ip"] == ip
                        and (not mac or x.get("mac") == mac))]
        if len(rest) == len(kept):
            return False
        dropped = [x for x in kept if x not in rest]
        _write_sessions(rest)
        try:
            fw_apply()
        except L2Error:
            _write_sessions(kept)
            raise
    for _s in dropped:
        radius_acct(_s, "stop")
    return True


def _hotspot_mutate(new_lines):
    with state_lock():
        return _hotspot_mutate_locked(new_lines)


def _hotspot_mutate_locked(new_lines):
    old = read_lines("hotspot.conf")
    write_lines("hotspot.conf", new_lines)
    try:
        if hotspot_state()["enabled"]:
            hotspot_apply()
    except L2Error:
        write_lines("hotspot.conf", old)
        raise


def hotspot_add_profile(args):
    # name download upload session idle
    if len(args) != 5 or not NAME_RE.match(args[0]):
        raise L2Error("usage: hotspot profile <name> <down-kbps> "
                      "<up-kbps> <session-sec> <idle-sec>")
    try:
        down, up, sess, idle = (int(x) for x in args[1:])
    except ValueError:
        raise L2Error("profile values must be numbers")
    if down < 0 or up < 0 or sess < 0 or idle < 0:
        raise L2Error("profile values must be >= 0 (0 = unlimited)")
    line = ("profile %s download %d upload %d session %d idle %d"
            % (args[0], down, up, sess, idle))
    lines = read_lines("hotspot.conf")
    if line in lines:
        print("hotspot: profile already exists (not added again)")
        return
    if any(ln.split()[1] == args[0] for ln in lines
           if ln.startswith("profile ")):
        raise L2Error("hotspot profile %s already exists with different "
                      "parameters - delete it first" % args[0])
    _hotspot_mutate(lines + [line])
    print("hotspot: profile %s download %d kbps upload %d kbps "
          "session %ds idle %ds" % (args[0], down, up, sess, idle))


def hotspot_del_profile(args):
    if len(args) != 5:
        raise L2Error("usage: hotspot no-profile <name> <down> <up> "
                      "<session> <idle>")
    line = ("profile %s download %s upload %s session %s idle %s"
            % tuple(args))
    lines = read_lines("hotspot.conf")
    if line not in lines:
        print("hotspot: profile does not exist (nothing deleted)")
        return
    _hotspot_mutate([ln for ln in lines if ln != line])
    print("hotspot: profile %s deleted" % args[0])


def hotspot_set_server(args):
    # iface subnet gateway pool dns uplink
    if len(args) != 6:
        raise L2Error("usage: hotspot server <iface> <subnet> <gateway> "
                      "<pool-range> <dns> <uplink>")
    iface, subnet, gateway, pool, dns, uplink = args
    check_iface(iface, "hotspot")
    check_iface(uplink, "uplink")
    if iface == uplink:
        raise L2Error("hotspot interface and uplink must differ")
    try:
        net = ipaddress.IPv4Network(subnet, strict=True)
        gw = ipaddress.IPv4Address(gateway)
        dns_ip = ipaddress.IPv4Address(dns)
    except ValueError as e:
        raise L2Error("server subnet/gateway/dns invalid: %s" % e)
    pool_lo, pool_hi = parse_range(pool, "DHCP pool")
    for what, addr in (("gateway", gw), ("pool start", pool_lo),
                       ("pool end", pool_hi)):
        if addr not in net:
            raise L2Error("%s %s outside hotspot subnet %s"
                          % (what, addr, net))
    if pool_lo <= gw <= pool_hi:
        raise L2Error("DHCP pool must not contain the gateway %s" % gw)
    line = ("server interface %s subnet %s gateway %s pool %s dns %s "
            "uplink %s" % (iface, net, gw, pool, dns_ip, uplink))
    lines = [ln for ln in read_lines("hotspot.conf")
             if not ln.startswith("server ")]
    _hotspot_mutate(lines + [line])
    print("hotspot: server %s subnet %s gateway %s pool %s dns %s "
          "uplink %s" % (iface, net, gw, pool, dns_ip, uplink))


def hotspot_del_server(args):
    if len(args) != 6:
        raise L2Error("usage: hotspot no-server <iface> <subnet> "
                      "<gateway> <pool> <dns> <uplink>")
    line = ("server interface %s subnet %s gateway %s pool %s dns %s "
            "uplink %s" % tuple(args))
    lines = read_lines("hotspot.conf")
    if line not in lines:
        print("hotspot: server does not exist (nothing deleted)")
        return
    _hotspot_mutate([ln for ln in lines if ln != line])
    print("hotspot: server deleted")


def hotspot_add_walled(args):
    if len(args) != 1 or not DOMAIN_RE.match(args[0].lower()):
        raise L2Error("usage: hotspot walled <domain>")
    line = "walled %s" % args[0].lower()
    lines = read_lines("hotspot.conf")
    if line in lines:
        print("hotspot: walled domain already exists")
        return
    _hotspot_mutate(lines + [line])
    print("hotspot: walled-garden domain %s (resolved at apply time)"
          % args[0].lower())


def hotspot_del_walled(args):
    line = "walled %s" % (args[0].lower() if args else "")
    lines = read_lines("hotspot.conf")
    if line not in lines:
        print("hotspot: walled domain does not exist")
        return
    _hotspot_mutate([ln for ln in lines if ln != line])
    print("hotspot: walled-garden domain %s deleted" % args[0])


def hotspot_add_user(args):
    with state_lock():
        return _hotspot_add_user_locked(args)


def _hotspot_add_user_locked(args):
    # name password profile - password never printed/stored plain.
    if len(args) != 3 or not NAME_RE.match(args[0]):
        raise L2Error("usage: hotspot user <name> <password> <profile>")
    if args[2] not in hotspot_state()["profiles"]:
        raise L2Error("hotspot profile not found: %s" % args[2])
    sec = _hotspot_secrets()
    sec["users"][args[0]] = {"profile": args[2],
                             "hash": _hash_secret(args[0], args[1])}
    _write_secrets(sec)
    print("hotspot: user %s set (profile %s, password not shown)"
          % (args[0], args[2]))


def hotspot_del_user(args):
    with state_lock():
        return _hotspot_del_user_locked(args)


def _hotspot_del_user_locked(args):
    sec = _hotspot_secrets()
    if not args or args[0] not in sec["users"]:
        print("hotspot: user does not exist (nothing deleted)")
        return
    del sec["users"][args[0]]
    _write_secrets(sec)
    print("hotspot: user %s deleted" % args[0])


def hotspot_add_voucher(args):
    with state_lock():
        return _hotspot_add_voucher_locked(args)


def _hotspot_add_voucher_locked(args):
    if len(args) != 2:
        raise L2Error("usage: hotspot voucher <code> <profile>")
    if args[1] not in hotspot_state()["profiles"]:
        raise L2Error("hotspot profile not found: %s" % args[1])
    sec = _hotspot_secrets()
    sec["vouchers"][_hash_secret("voucher", args[0])] = {
        "profile": args[1], "used_by": "-"}
    _write_secrets(sec)
    print("hotspot: voucher added (profile %s, code not shown)" % args[1])


def hotspot_del_voucher(args):
    with state_lock():
        return _hotspot_del_voucher_locked(args)


def _hotspot_del_voucher_locked(args):
    sec = _hotspot_secrets()
    key = _hash_secret("voucher", args[0]) if args else ""
    if key not in sec["vouchers"]:
        print("hotspot: voucher does not exist (nothing deleted)")
        return
    del sec["vouchers"][key]
    _write_secrets(sec)
    print("hotspot: voucher deleted")


def hotspot_set_radius(args):
    with state_lock():
        return _hotspot_set_radius_locked(args)


def _hotspot_set_radius_locked(args):
    # server port secret - secret never printed, not in startup-config.
    if len(args) != 3:
        raise L2Error("usage: hotspot radius <server-ip> <port> <secret>")
    try:
        ip = ipaddress.IPv4Address(args[0])
        port = int(args[1])
    except ValueError:
        raise L2Error("radius server/port invalid")
    if not args[2] or " " in args[2]:
        raise L2Error("radius secret must not be empty or contain spaces")
    sec = _hotspot_secrets()
    sec["radius"] = {"server": str(ip), "port": port, "secret": args[2]}
    _write_secrets(sec)
    print("hotspot: RADIUS auth server %s:%d set (secret not shown) - "
          "point it at the myRadDASH RADIUS service" % (ip, port))


def hotspot_del_radius(args):
    with state_lock():
        return _hotspot_del_radius_locked(args)


def _hotspot_del_radius_locked(args):
    sec = _hotspot_secrets()
    sec["radius"] = None
    _write_secrets(sec)
    print("hotspot: RADIUS auth deleted (local users/vouchers only)")


def walled_ips(st):
    """Resolve walled-garden domains now; failures are skipped with
    the domain kept in config (next apply retries)."""
    ips = []
    for domain in st["walled"]:
        try:
            for info in socket.getaddrinfo(domain, 80, socket.AF_INET,
                                           socket.SOCK_STREAM):
                ip = info[4][0]
                if ip not in ips:
                    ips.append(ip)
        except OSError:
            continue
    return ips


def dnsmasq_render(st):
    srv = st["server"]
    pool_lo, pool_hi = srv["pool"].split("-")
    net = ipaddress.IPv4Network(srv["subnet"])
    return "\n".join([
        "# generated by titian-layer2.py - do not edit manually",
        "interface=%s" % srv["interface"],
        # bind-interfaces also binds lo; a local DNS cache (unbound)
        # on 127.0.0.1:53 then makes dnsmasq fail to start at boot
        # (lab 2027-01-01). Hotspot DNS/DHCP is gateway-only anyway.
        "except-interface=lo",
        "bind-interfaces",
        "listen-address=%s" % srv["gateway"],
        "dhcp-range=%s,%s,%s,1h" % (pool_lo, pool_hi, net.netmask),
        "dhcp-option=option:router,%s" % srv["gateway"],
        "dhcp-option=option:dns-server,%s" % srv["gateway"],
        "server=%s" % srv["dns"],
        "no-resolv",
        "domain-needed",
        "bogus-priv",
        "log-dhcp",
        ""]) 


def hotspot_apply():
    st = hotspot_state()
    if not st["enabled"]:
        return "disabled"
    if not st["server"]:
        raise L2Error("hotspot enable needs server config first "
                      "(server interface ... subnet ... gateway ...)")
    if not st["profiles"]:
        raise L2Error("hotspot enable needs at least one profile")
    srv = st["server"]
    # Loud, not silent: a vanished server interface (epair/veth not
    # recreated at boot, renamed NIC) used to apply "successfully"
    # with no gateway address, no DHCP and a portal nobody reaches.
    if not iface_exists(srv["interface"]):
        raise L2Error("hotspot interface %s does not exist - hotspot "
                      "NOT applied (recreate the interface or fix "
                      "'hotspot server interface ...', then enable "
                      "again)" % srv["interface"])
    ensure_forwarding()
    hotspot_prune_sessions()
    if os.environ.get("TITIAN_SKIP_SERVICE") == "1":
        # Mock/test path: still render dnsmasq config to state dir.
        with open(state_path("hotspot-dnsmasq.conf"), "w") as f:
            f.write(dnsmasq_render(st))
        return "config-written"
    import shutil
    if not shutil.which("dnsmasq"):
        raise L2Error("dnsmasq not found - install it first (Debian: "
                      "apt install dnsmasq; FreeBSD: pkg install "
                      "dnsmasq), then enable again")
    # Gateway address on the hotspot interface (idempotent).
    net = ipaddress.IPv4Network(srv["subnet"])
    if IS_LINUX:
        p = subprocess.run(["ip", "addr", "add",
                            "%s/%d" % (srv["gateway"], net.prefixlen),
                            "dev", srv["interface"]],
                           capture_output=True, text=True)
        if p.returncode != 0 and "File exists" not in (p.stderr or "") \
                and "Address already assigned" not in (p.stderr or ""):
            raise L2Error("hotspot gateway %s add on %s FAILED: %s"
                          % (srv["gateway"], srv["interface"],
                             (p.stderr or "").strip().split("\n")[0]))
        p = subprocess.run(["ip", "link", "set", srv["interface"],
                            "up"], capture_output=True, text=True)
        if p.returncode != 0:
            raise L2Error("hotspot interface %s up FAILED: %s"
                          % (srv["interface"],
                             (p.stderr or "").strip().split("\n")[0]))
        conf = "/etc/dnsmasq.d/titian-hotspot.conf"
        os.makedirs("/etc/dnsmasq.d", exist_ok=True)
    else:
        p = subprocess.run(["ifconfig", srv["interface"], "inet",
                            srv["gateway"], "netmask",
                            str(net.netmask), "alias"],
                           capture_output=True, text=True)
        if p.returncode != 0 and "File exists" not in (p.stderr or ""):
            raise L2Error("hotspot gateway %s alias on %s FAILED: %s"
                          % (srv["gateway"], srv["interface"],
                             (p.stderr or "").strip().split("\n")[0]))
        # FreeBSD rc.d runs dnsmasq -C /usr/local/etc/dnsmasq.conf
        # and that file has no conf-dir by default, so a drop-in in
        # dnsmasq.d/ is silently ignored (lab 2026-12-31). Write
        # the main file, one-time backup like snmpd.conf.
        conf = "/usr/local/etc/dnsmasq.conf"
        if os.path.isfile(conf) and not os.path.isfile(
                conf + ".titian-bak"):
            import shutil
            shutil.copyfile(conf, conf + ".titian-bak")
        _rc_conf_enable("dnsmasq_enable")
    with open(conf, "w") as f:
        f.write(dnsmasq_render(st))
    svc = (["systemctl", "restart", "dnsmasq"] if IS_LINUX
           else ["service", "dnsmasq", "restart"])
    p = subprocess.run(svc, capture_output=True, text=True)
    if p.returncode != 0:
        raise L2Error("dnsmasq restart FAILED: %s"
                      % ((p.stderr or p.stdout).strip().split("\n")[0]
                         if (p.stderr or p.stdout).strip()
                         else "rc=%d" % p.returncode))
    if not IS_LINUX:
        # pf dnpipe needs the dummynet module; do NOT load ipfw
        # (its default policy denies everything incl. mgmt).
        subprocess.run(["kldload", "dummynet"], capture_output=True)
    fw_apply()
    if not IS_LINUX:
        kept, _ = hotspot_prune_sessions()
        for idx, sess in enumerate(kept):
            if sess["upload_kbps"]:
                subprocess.run(["dnctl", "pipe", str(41000 + 2 * idx),
                                "config", "bw",
                                "%dKbit/s" % sess["upload_kbps"]],
                               capture_output=True)
            if sess["download_kbps"]:
                subprocess.run(["dnctl", "pipe", str(41001 + 2 * idx),
                                "config", "bw",
                                "%dKbit/s" % sess["download_kbps"]],
                               capture_output=True)
    _portal_restart()
    return "running"


def _portal_restart():
    if os.environ.get("TITIAN_SKIP_SERVICE") == "1":
        return
    if IS_LINUX:
        p = subprocess.run(["systemctl", "restart", "--no-block",
                            "titian-hotspot"],
                           capture_output=True, text=True)
        if p.returncode != 0:
            raise L2Error("portal service restart FAILED (unit "
                          "titian-hotspot): %s"
                          % (p.stderr or p.stdout).strip().split("\n")[0])
    else:
        # No rc.d unit in the package yet: daemon(8) + pidfile.
        pidfile = "/var/run/titian-hotspot.pid"
        subprocess.run(["pkill", "-F", pidfile], capture_output=True)
        portal = os.path.join(ROOT, "sbin", "titian-hotspot-portal.py")
        # daemon child must not inherit our stdout/stderr: an SSH
        # session running enable would hang waiting for pipe EOF
        # (lab 2026-12-31).
        p = subprocess.run(["daemon", "-f", "-p", pidfile,
                            "-o", "/var/log/titian-hotspot.log",
                            sys.executable, portal],
                           stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, text=True)
        if p.returncode != 0:
            raise L2Error("portal daemon start FAILED rc=%d "
                          "(see /var/log/titian-hotspot.log)"
                          % p.returncode)


def hotspot_enable(args):
    lines = read_lines("hotspot.conf")
    if "enable" in lines:
        print("hotspot: already enabled")
        hotspot_apply()
        return
    _hotspot_mutate(lines + ["enable"])
    st = hotspot_state()
    print("hotspot: enabled on %s subnet %s gateway %s portal "
          "http://%s:%d/ (unauthenticated HTTP redirects there)"
          % (st["server"]["interface"], st["server"]["subnet"],
             st["server"]["gateway"], st["server"]["gateway"],
             HOTSPOT_PORTAL_PORT))


def hotspot_disable(args):
    with state_lock():
        return _hotspot_disable_locked(args)


def _hotspot_disable_locked(args):
    lines = read_lines("hotspot.conf")
    if "enable" not in lines:
        print("hotspot: already disabled")
        return
    write_lines("hotspot.conf", [ln for ln in lines if ln != "enable"])
    _write_sessions([])
    if os.environ.get("TITIAN_SKIP_SERVICE") != "1":
        if IS_LINUX:
            subprocess.run(["systemctl", "stop", "titian-hotspot"],
                           capture_output=True)
            try:
                os.remove("/etc/dnsmasq.d/titian-hotspot.conf")
            except OSError:
                pass
            subprocess.run(["systemctl", "restart", "dnsmasq"],
                           capture_output=True)
        else:
            subprocess.run(["pkill", "-F", "/var/run/titian-hotspot.pid"],
                           capture_output=True)
            subprocess.run(["service", "dnsmasq", "stop"],
                           capture_output=True)
    fw_apply()
    print("hotspot: disabled (sessions cleared, config kept)")


def hotspot_status_data():
    st = hotspot_state()
    kept, _ = hotspot_prune_sessions()
    sec = _hotspot_secrets()
    srv = st["server"]
    warning = None
    if st["enabled"] and srv and not iface_exists(srv["interface"]):
        warning = ("hotspot interface %s does not exist - hotspot "
                   "is NOT serving clients" % srv["interface"])
    return {"enabled": st["enabled"], "server": st["server"],
            "warning": warning,
            "profiles": [st["profiles"][k] for k in sorted(st["profiles"])],
            "walled_domains": st["walled"],
            "radius": st["radius"],
            "local_users": sorted(sec["users"]),
            "voucher_count": len(sec["vouchers"]),
            "portal_port": HOTSPOT_PORTAL_PORT,
            "sessions": kept}


def hotspot_show(args):
    if args and args[0] == "sessions":
        kept, _ = hotspot_prune_sessions()
        if not kept:
            print("hotspot sessions: none")
            return
        now = int(time.time())
        for s in kept:
            print("  %s user %s ip %s mac %s profile %s auth %s "
                  "uptime %ds down %d kbps up %d kbps"
                  % (s["id"], s["user"], s["ip"], s.get("mac") or "-",
                     s["profile"], s["auth"], now - s["started"],
                     s["download_kbps"], s["upload_kbps"]))
        return
    d = hotspot_status_data()
    srv = d["server"]
    print("hotspot: %s" % ("enabled" if d["enabled"] else "disabled"))
    if d.get("warning"):
        print("  WARNING: %s" % d["warning"])
    if srv:
        print("  server interface %s subnet %s gateway %s pool %s "
              "dns %s uplink %s portal http://%s:%d/"
              % (srv["interface"], srv["subnet"], srv["gateway"],
                 srv["pool"], srv["dns"], srv["uplink"], srv["gateway"],
                 HOTSPOT_PORTAL_PORT))
    for p in d["profiles"]:
        print("  profile %s download %d kbps upload %d kbps "
              "session %ds idle %ds" % (p["name"], p["download_kbps"],
              p["upload_kbps"], p["session_seconds"], p["idle_seconds"]))
    if d["walled_domains"]:
        print("  walled-garden: %s" % ", ".join(d["walled_domains"]))
    if d["radius"]:
        print("  RADIUS auth: %s:%d (secret not shown)"
              % (d["radius"]["server"], d["radius"]["port"]))
    print("  local users: %s; vouchers: %d; active sessions: %d"
          % (", ".join(d["local_users"]) or "-", d["voucher_count"],
             len(d["sessions"])))


def hotspot_json(args):
    if args and args[0] == "sessions":
        kept, _ = hotspot_prune_sessions()
        print(json.dumps({"sessions": kept}))
    else:
        print(json.dumps(hotspot_status_data()))


def hotspot_dispatch(args):
    sub, rest = (args[0], args[1:]) if args else ("show", [])
    table = {"profile": hotspot_add_profile,
             "no-profile": hotspot_del_profile,
             "server": hotspot_set_server, "no-server": hotspot_del_server,
             "walled": hotspot_add_walled, "no-walled": hotspot_del_walled,
             "user": hotspot_add_user, "no-user": hotspot_del_user,
             "voucher": hotspot_add_voucher,
             "no-voucher": hotspot_del_voucher,
             "radius": hotspot_set_radius, "no-radius": hotspot_del_radius,
             "enable": hotspot_enable, "disable": hotspot_disable,
             "apply-all": lambda a: hotspot_apply(),
             "show": hotspot_show, "json": hotspot_json,
             "kick": lambda a: _hotspot_kick_cli(a)}
    if sub not in table:
        raise L2Error("usage: hotspot {profile|server|walled|user|"
                      "voucher|radius|enable|disable|show|kick|json} ...")
    table[sub](rest)


def _hotspot_kick_cli(args):
    if len(args) != 1:
        raise L2Error("usage: hotspot kick <client-ip>")
    victim = hotspot_kick(args[0])
    if victim:
        print("hotspot: session %s (%s %s) kicked - client is back "
              "behind the portal" % (victim["id"], victim["user"],
                                     victim["ip"]))
    else:
        print("hotspot: no session for %s (nothing kicked)" % args[0])
def _hotspot_nft(chain):
    st = hotspot_state()
    if not st["enabled"] or not st["server"]:
        return []
    srv = st["server"]
    kept = _live_sessions()
    gw, subnet, iface, uplink = (srv["gateway"], srv["subnet"],
                                 srv["interface"], srv["uplink"])
    lines = []
    if chain != "sets" and not iface_exists(iface):
        print("warning: hotspot skipped in nft render: interface %s "
              "missing" % iface, file=sys.stderr)
        return []
    if chain == "forward" and not iface_exists(uplink):
        # Keep the unauthenticated drop, skip uplink transit rules.
        return ['add rule inet titian forward iif "%s" '
                'ip saddr %s drop' % (iface, subnet)]
    if chain == "sets":
        lines.append("add set inet titian hotspot_auth "
                     "{ type ipv4_addr . ether_addr; flags timeout; }")
        # nft flush table does NOT clear set elements: without this,
        # a kicked/expired client's element (and transit) survives
        # until its timeout (live lab proof 2027-01-01).
        lines.append("flush set inet titian hotspot_auth")
        now = int(time.time())
        for s in kept:
            if MAC_RE.match(s.get("mac") or ""):
                # Element timeout is the captive expiry gate: the
                # forward accept below matches this set, so transit
                # stops at min(session expiry, idle deadline) even
                # if no fw rebuild/reaper runs again. The portal
                # reaper re-applies on traffic to extend idle.
                deadlines = []
                if s.get("expires"):
                    deadlines.append(s["expires"])
                if s.get("idle_seconds"):
                    deadlines.append(s.get("last_seen", now)
                                     + s["idle_seconds"])
                timeout = (" timeout %ds" % max(1, min(deadlines) - now)
                           if deadlines else "")
                lines.append("add element inet titian hotspot_auth "
                             "{ %s . %s%s }" % (s["ip"], s["mac"], timeout))
    elif chain == "input":
        # DHCP + DNS + portal for everyone on the hotspot subnet;
        # everything else to the gateway itself is dropped.
        lines.append('add rule inet titian input iif "%s" ip saddr %s '
                     'udp dport { 67, 53 } accept' % (iface, subnet))
        lines.append('add rule inet titian input iif "%s" ip saddr %s '
                     'tcp dport { 53, %d } accept'
                     % (iface, subnet, HOTSPOT_PORTAL_PORT))
        lines.append('add rule inet titian input iif "%s" ip saddr %s '
                     'ip daddr %s drop' % (iface, subnet, gw))
    elif chain == "prerouting":
        walled = walled_ips(st)
        not_walled = (" ip daddr != { %s }" % ", ".join(walled)
                      if walled else "")
        lines.append(
            'add rule inet titian prerouting iif "%s" ip saddr %s '
            'ip daddr != %s%s tcp dport 80 '
            'ip saddr . ether saddr != @hotspot_auth '
            'dnat ip to %s:%d' % (iface, subnet, gw, not_walled, gw,
                                  HOTSPOT_PORTAL_PORT))
    elif chain == "forward":
        # Walled garden + DNS upstream for unauthenticated clients.
        for ip in walled_ips(st):
            lines.append('add rule inet titian forward iif "%s" '
                         'ip saddr %s ip daddr %s accept'
                         % (iface, subnet, ip))
            lines.append('add rule inet titian forward iif "%s" '
                         'ip saddr %s ip daddr %s accept'
                         % (uplink, ip, subnet))
        # Per-session policing (limit rate) then accept, MAC+IP bound.
        for s in kept:
            mac = s.get("mac") or ""
            bind = (" ether saddr %s" % mac) if MAC_RE.match(mac) else ""
            if s["upload_kbps"]:
                lines.append(
                    'add rule inet titian forward iif "%s" oif "%s" '
                    'ip saddr %s%s limit rate over %d kbytes/second drop '
                    'comment "hotspot-%s-up"'
                    % (iface, uplink, s["ip"], bind,
                       max(1, s["upload_kbps"] // 8), s["id"]))
            if s["download_kbps"]:
                lines.append(
                    'add rule inet titian forward iif "%s" oif "%s" '
                    'ip daddr %s limit rate over %d kbytes/second drop '
                    'comment "hotspot-%s-down"'
                    % (uplink, iface, s["ip"],
                       max(1, s["download_kbps"] // 8), s["id"]))
            if not bind:
                # No MAC known: cannot use the auth set, fall back
                # to a plain per-IP accept (reaper rebuild expires
                # it; documented weaker path).
                lines.append(
                    'add rule inet titian forward iif "%s" oif "%s" '
                    'ip saddr %s accept comment "hotspot-%s"'
                    % (iface, uplink, s["ip"], s["id"]))
                lines.append(
                    'add rule inet titian forward iif "%s" oif "%s" '
                    'ip daddr %s accept' % (uplink, iface, s["ip"]))
        # MAC-bound sessions: accept only while the auth-set element
        # lives (its timeout = session/idle deadline, see "sets").
        lines.append(
            'add rule inet titian forward iif "%s" oif "%s" '
            'ip saddr . ether saddr @hotspot_auth accept'
            % (iface, uplink))
        lines.append(
            'add rule inet titian forward iif "%s" oif "%s" '
            'ip daddr . ether daddr @hotspot_auth accept'
            % (uplink, iface))
        # Everyone else on the subnet: no transit.
        lines.append('add rule inet titian forward iif "%s" '
                     'ip saddr %s drop' % (iface, subnet))
    return lines


def _hotspot_pf(kind):
    st = hotspot_state()
    if not st["enabled"] or not st["server"]:
        return []
    srv = st["server"]
    kept = _live_sessions()
    gw, subnet, iface, uplink = (srv["gateway"], srv["subnet"],
                                 srv["interface"], srv["uplink"])
    lines = []
    if kind == "tables":
        # pf.conf table syntax is table <name> persist { addr... };
        # "table <name> add addr" is pfctl CLI syntax and fails
        # parse in a ruleset file (lab 2026-12-31).
        auth = " ".join(s["ip"] for s in kept)
        lines.append("table <titian_hotspot_auth> persist { %s }"
                     % auth if auth else
                     "table <titian_hotspot_auth> persist")
        walled = " ".join(walled_ips(st))
        lines.append("table <titian_hotspot_walled> persist { %s }"
                     % walled if walled else
                     "table <titian_hotspot_walled> persist")
    elif kind == "nat":
        # Unauthenticated HTTP -> portal. pf table negation in the
        # source is the mechanism; lab must verify on the guest.
        lines.append("rdr on %s inet proto tcp "
                     "from !<titian_hotspot_auth> to ! %s port 80 "
                     "-> %s port %d" % (iface, gw, gw,
                                        HOTSPOT_PORTAL_PORT))
    elif kind == "filter":
        lines.append("pass in quick on %s inet proto udp from %s "
                     "to %s port { 67, 53 }" % (iface, subnet, gw))
        lines.append("pass in quick on %s inet proto tcp from %s "
                     "to %s port { 53, %d }"
                     % (iface, subnet, gw, HOTSPOT_PORTAL_PORT))
        lines.append("pass in quick on %s inet from %s "
                     "to <titian_hotspot_walled>" % (iface, subnet))
        for idx, s in enumerate(kept):
            # dummynet pipes: 41000+2n up / 41001+2n down, configured
            # by hotspot_apply on FreeBSD (dnctl pipe ... config bw).
            up_pipe, down_pipe = 41000 + 2 * idx, 41001 + 2 * idx
            dn_up = " dnpipe %d" % up_pipe if s["upload_kbps"] else ""
            dn_down = " dnpipe %d" % down_pipe if s["download_kbps"] else ""
            lines.append("pass in quick on %s inet from %s to any%s"
                         % (iface, s["ip"], dn_up))
            lines.append("pass out quick on %s inet from any to %s%s"
                         % (iface, s["ip"], dn_down))
        lines.append("block in quick on %s inet from %s to any"
                     % (iface, subnet))
    return lines


def main(argv):
    if len(argv) < 2:
        print("Usage: titian-layer2.py {cgnat|render-nft|render-pf|"
              "has-state} ...", file=sys.stderr)
        return 2
    try:
        cmd, args = argv[1], argv[2:]
        if cmd == "cgnat":
            sub, rest = (args[0], args[1:]) if args else ("show", [])
            {"add": cgnat_add, "del": cgnat_del, "show": cgnat_show,
             "lookup": cgnat_lookup, "export": cgnat_export,
             "json": cgnat_json}[sub](rest)
        elif cmd == "snmp":
            snmp_dispatch(args)
        elif cmd == "hotspot":
            hotspot_dispatch(args)
        elif cmd == "render-nft":
            for ln in render_nft(args[0]):
                print(ln)
        elif cmd == "render-pf":
            for ln in render_pf(args[0]):
                print(ln)
        elif cmd == "has-state":
            return 0 if has_state() else 1
        else:
            print("unknown command: %s" % cmd, file=sys.stderr)
            return 2
    except L2Error as e:
        print("Error(layer2): %s" % e, file=sys.stderr)
        return 33
    except KeyError:
        print("Usage: titian-layer2.py cgnat "
              "{add|del|show|lookup|export|json} ...", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
