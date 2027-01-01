#!/usr/bin/env python3
# TITIAN DHCP relay with Option 82 (circuit-id / remote-id).
# Listens UDP/67, forwards client broadcasts to the configured
# server with giaddr = relay interface address + Option 82, and
# returns server replies to the client (broadcast or yiaddr).
# Config from netstate/services.conf via titian-services.py state.
import importlib.util, os, select, socket, struct, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "titian_services", os.path.join(HERE, "titian-services.py"))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

def iface_ip(iface):
    if S.IS_LINUX:
        out = S.run(["ip", "-4", "-o", "addr", "show", "dev", iface]).stdout
        for tok in out.split():
            if "/" in tok and tok[0].isdigit():
                return tok.split("/")[0]
    else:
        out = S.run(["ifconfig", iface]).stdout
        for ln in out.splitlines():
            t = ln.split()
            if len(t) > 1 and t[0] == "inet":
                return t[1]
    return None

def iface_broadcast(iface, giaddr):
    """Subnet broadcast of the relay interface. Sending to
    255.255.255.255 fails with ENETUNREACH on FreeBSD (no route);
    the interface broadcast address routes out the client segment
    on both OSes (lab 2027-01-01)."""
    if S.IS_LINUX:
        out = S.run(["ip", "-4", "-o", "addr", "show", "dev", iface]).stdout
        toks = out.split()
        for i, tok in enumerate(toks):
            if tok == "brd" and i + 1 < len(toks):
                return toks[i + 1]
    else:
        out = S.run(["ifconfig", iface]).stdout
        for ln in out.splitlines():
            t = ln.split()
            if len(t) > 5 and t[0] == "inet" and "broadcast" in t:
                return t[t.index("broadcast") + 1]
    # Fallback: /24 broadcast of giaddr (hotspot/relay pools are /24
    # in practice); better than 255.255.255.255 which is unroutable
    # on FreeBSD.
    parts = giaddr.split(".")
    return ".".join(parts[:3] + ["255"]) if len(parts) == 4 else "255.255.255.255"


def add_option82(pkt, circuit, remote):
    # BOOTP fixed part 236 bytes + magic cookie, then options.
    if len(pkt) < 240:
        return pkt
    head, opts = pkt[:240], pkt[240:]
    # Strip existing option 82 and end option.
    out, i = b"", 0
    while i < len(opts):
        code = opts[i]
        if code == 0:
            i += 1
            continue
        if code == 255:
            break
        if i + 1 >= len(opts):
            break
        ln = opts[i + 1]
        if code != 82:
            out += opts[i:i + 2 + ln]
        i += 2 + ln
    sub = (bytes([1, len(circuit)]) + circuit.encode() +
           bytes([2, len(remote)]) + remote.encode())
    out += bytes([82, len(sub)]) + sub + b"\xff"
    return head + out

def write_pid():
    try:
        open("/var/run/titian-dhcprelay.pid", "w").write(str(os.getpid()))
    except OSError:
        pass

def main():
    write_pid()
    cfg = S.relay_cfg()
    if not cfg:
        print("dhcprelay: no config", file=sys.stderr)
        return 0  # unconfigured: exit clean, unit must not restart-loop
    giaddr = iface_ip(cfg["interface"])
    if not giaddr:
        print("dhcprelay: interface %s has no IPv4 address"
              % cfg["interface"], file=sys.stderr)
        return 2
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    if sys.platform.startswith("linux"):
        # Bind to the relay interface only: hotspot/BRAS DHCP servers
        # may already own UDP/67 on other interfaces.
        sock.setsockopt(socket.SOL_SOCKET, 25,  # SO_BINDTODEVICE
                        (cfg["interface"] + "\0").encode())
    sock.bind(("0.0.0.0", 67))
    # Separate TX socket: SO_BINDTODEVICE on the RX socket would also
    # force server-bound packets out the client interface.
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    # Reply socket bound to giaddr: server replies arrive on the
    # server-facing interface, not the client interface, so the
    # device-bound client socket would never see them.
    rsock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    rsock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        rsock.bind((giaddr, 67))
    except OSError:
        rsock = None
    counters = {"forwarded": 0, "replies": 0}
    print("titian-dhcprelay: %s giaddr %s -> server %s circuit %s "
          "remote %s" % (cfg["interface"], giaddr, cfg["server"],
                         cfg["circuit"], cfg["remote"]), flush=True)
    socks = [sock] + ([rsock] if rsock else [])
    while True:
        ready, _, _ = select.select(socks, [], [], 5)
        if not ready:
            continue
        data, addr = ready[0].recvfrom(4096)
        if len(data) < 240:
            continue
        op, hops = data[0], data[3]
        if op == 1:  # BOOTREQUEST from client
            if hops > 16:
                continue
            pkt = bytearray(data)
            pkt[3] = hops + 1
            pkt[24:28] = socket.inet_aton(giaddr)  # giaddr
            pkt = add_option82(bytes(pkt), cfg["circuit"],
                               cfg["remote"])
            try:
                tx.sendto(pkt, (cfg["server"], 67))
            except OSError as e:
                print("titian-dhcprelay: forward to %s failed: %s"
                      % (cfg["server"], e), file=sys.stderr, flush=True)
                continue
            counters["forwarded"] += 1
        elif op == 2:  # BOOTREPLY from server
            yiaddr = socket.inet_ntoa(data[16:20])
            flags = struct.unpack(">H", data[10:12])[0]
            # Always broadcast on the client segment: the client may
            # not have yiaddr configured yet, so unicast ARP fails.
            dest = iface_broadcast(cfg["interface"], giaddr)
            try:
                sock.sendto(data, (dest, 68))
            except OSError as e:
                print("titian-dhcprelay: reply send to %s failed: %s"
                      % (dest, e), file=sys.stderr, flush=True)
                continue
            counters["replies"] += 1
        try:
            with open(S.sp("dhcp-relay-counters.json"), "w") as f:
                import json
                json.dump({**counters, "updated": int(time.time())}, f)
        except OSError:
            pass

if __name__ == "__main__":
    sys.exit(main())
