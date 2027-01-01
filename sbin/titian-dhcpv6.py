#!/usr/bin/env python3
# TITIAN DHCPv6 prefix-delegation server (IA_PD only).
# Listens ff02::1:2 UDP/547 on the configured interface, allocates
# a delegated prefix per client DUID from the pool (persisted in
# netstate/dhcpv6-leases.json), installs a route to the delegated
# prefix via the client link-local, and answers Solicit/Request/
# Renew/Rebind/Release/Confirm. DNS option included.
import hashlib, importlib.util, ipaddress, json, os, socket
import struct, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "titian_services", os.path.join(HERE, "titian-services.py"))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

# DHCPv6 message types / options (RFC 8415)
SOLICIT, ADVERTISE, REQUEST, CONFIRM, RENEW, REBIND, REPLY, RELEASE = \
    1, 2, 3, 4, 5, 6, 7, 8
OPT_CLIENTID, OPT_SERVERID, OPT_IA_PD, OPT_IA_PREFIX, OPT_DNS = \
    1, 2, 25, 26, 23
OPT_ELAPSED, OPT_ORO, OPT_STATUS = 8, 6, 13

def parse_options(data):
    out, i = {}, 0
    while i + 4 <= len(data):
        code, ln = struct.unpack(">HH", data[i:i + 4])
        out.setdefault(code, []).append(data[i + 4:i + 4 + ln])
        i += 4 + ln
    return out

def opt(code, value):
    return struct.pack(">HH", code, len(value)) + value

def server_duid():
    p = S.sp("dhcpv6-server-duid")
    if os.path.isfile(p):
        return bytes.fromhex(open(p).read().strip())
    duid = struct.pack(">HHI", 3, 1, int(time.time())) + os.urandom(6)
    with open(p, "w") as f:
        f.write(duid.hex())
    return duid

def load_leases():
    p = S.sp("dhcpv6-leases.json")
    try:
        return json.load(open(p)) if os.path.isfile(p) else []
    except ValueError:
        return []

def save_leases(leases):
    with open(S.sp("dhcpv6-leases.json"), "w") as f:
        json.dump(leases, f, indent=1)

def allocate(cfg, duid_hex, client_ll):
    pool = ipaddress.IPv6Network(cfg["pool"])
    delegate = cfg["delegate"]
    leases = load_leases()
    for lease in leases:
        if lease["duid"] == duid_hex:
            lease["client"] = client_ll
            lease["interface"] = cfg["interface"]
            lease["updated"] = int(time.time())
            save_leases(leases)
            return ipaddress.IPv6Network(lease["prefix"]), leases
    used = {lease["prefix"] for lease in leases}
    for subnet in pool.subnets(new_prefix=delegate):
        if str(subnet) not in used:
            leases.append({"duid": duid_hex, "prefix": str(subnet),
                           "client": client_ll,
                           "interface": cfg["interface"],
                           "updated": int(time.time())})
            save_leases(leases)
            return subnet, leases
    return None, leases

def install_route(prefix, client_ll, iface):
    if S.IS_LINUX:
        S.run(["ip", "-6", "route", "replace", str(prefix),
               "via", client_ll, "dev", iface])
    else:
        S.run(["route", "add", "-inet6", str(prefix),
               "%s%%%s" % (client_ll.split("%")[0], iface)])

def remove_route(prefix):
    if S.IS_LINUX:
        S.run(["ip", "-6", "route", "del", str(prefix)])
    else:
        S.run(["route", "delete", "-inet6", str(prefix)])

def handle(cfg, data, addr):
    if len(data) < 4:
        return None
    msg, xid = data[0], data[1:4]
    opts = parse_options(data[4:])
    client_id = (opts.get(OPT_CLIENTID) or [b""])[0]
    duid_hex = client_id.hex()
    reply_type = {SOLICIT: ADVERTISE}.get(msg, REPLY)
    body = opt(OPT_SERVERID, server_duid())
    if client_id:
        body += opt(OPT_CLIENTID, client_id)
    if msg == RELEASE:
        leases = [l for l in load_leases() if l["duid"] != duid_hex]
        for lease in load_leases():
            if lease["duid"] == duid_hex:
                remove_route(lease["prefix"])
        save_leases(leases)
        return bytes([REPLY]) + xid + body
    ia_pd = (opts.get(OPT_IA_PD) or [None])[0]
    if ia_pd and len(ia_pd) >= 12:
        iaid = ia_pd[:4]
        prefix, _ = allocate(cfg, duid_hex, addr[0])
        if prefix is None:
            status = opt(OPT_STATUS, struct.pack(">H", 6) +
                         b"NoPrefixAvail")
            ia = iaid + struct.pack(">II", 1800, 2880) + status
        else:
            install_route(prefix, addr[0], cfg["interface"])
            ia_prefix = (struct.pack(">IIB", 3600, 7200,
                                     prefix.prefixlen) +
                         prefix.network_address.packed)
            ia = (iaid + struct.pack(">II", 1800, 2880) +
                  opt(OPT_IA_PREFIX, ia_prefix))
        body += opt(OPT_IA_PD, ia)
    body += opt(OPT_DNS, ipaddress.IPv6Address(cfg["dns"]).packed)
    return bytes([reply_type]) + xid + body

def write_pid():
    try:
        open("/var/run/titian-dhcpv6.pid", "w").write(str(os.getpid()))
    except OSError:
        pass

def main():
    write_pid()
    cfg = S.dhcpv6_cfg()
    if not cfg:
        print("dhcpv6: no config", file=sys.stderr)
        return 0  # unconfigured: exit clean, unit must not restart-loop
    try:
        ifindex = socket.if_nametoindex(cfg["interface"])
    except OSError:
        # Configured for an interface this host does not have
        # (stale/cross-OS config): clean config-error exit, the
        # unit RestartPreventExitStatus=2 must not restart-loop.
        print("dhcpv6: interface %s tidak ada" % cfg["interface"],
              file=sys.stderr)
        return 2
    sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    mreq = socket.inet_pton(socket.AF_INET6, "ff02::1:2") + \
        struct.pack("@I", ifindex)
    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, mreq)
    sock.bind(("::", 547))
    print("titian-dhcpv6: pool %s delegate /%d iface %s dns %s"
          % (cfg["pool"], cfg["delegate"], cfg["interface"],
             cfg["dns"]), flush=True)
    while True:
        data, addr = sock.recvfrom(4096)
        reply = handle(cfg, data, addr)
        if reply:
            sock.sendto(reply, (addr[0], 546, 0, addr[3]))

if __name__ == "__main__":
    sys.exit(main())
