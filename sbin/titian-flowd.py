#!/usr/bin/env python3
# TITIAN flow exporter: NetFlow v5/v9 + IPFIX from raw capture.
# softflowd 1.1.1 in the lab processed 0 live packets on virtio
# (pcap-file mode worked), so Titian ships its own exporter:
# AF_PACKET on Linux, /dev/bpf on FreeBSD, 5-tuple aggregation,
# export on idle/active expiry. Config from netstate/services.conf.
import importlib.util, os, socket, struct, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "titian_services", os.path.join(HERE, "titian-services.py"))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

BOOT = time.time()


def parse_packet(frame):
    """Ethernet frame -> flow tuple or None."""
    if len(frame) < 14:
        return None
    ethertype = struct.unpack(">H", frame[12:14])[0]
    off = 14
    if ethertype == 0x8100:  # VLAN
        if len(frame) < 18:
            return None
        ethertype = struct.unpack(">H", frame[16:18])[0]
        off = 18
    if ethertype != 0x0800:
        return None
    ip = frame[off:]
    if len(ip) < 20 or ip[0] >> 4 != 4:
        return None
    ihl = (ip[0] & 0x0F) * 4
    total = struct.unpack(">H", ip[2:4])[0] or len(ip)
    proto = ip[9]
    src = socket.inet_ntoa(ip[12:16])
    dst = socket.inet_ntoa(ip[16:20])
    sport = dport = 0
    tcp_flags = 0
    l4 = ip[ihl:]
    if proto in (6, 17) and len(l4) >= 4:
        sport, dport = struct.unpack(">HH", l4[:4])
        if proto == 6 and len(l4) >= 14:
            tcp_flags = l4[13]
    elif proto == 1 and len(l4) >= 2:
        sport = l4[0] << 8 | l4[1]
    return (src, dst, sport, dport, proto, total, tcp_flags)


class Flows:
    def __init__(self):
        self.flows = {}
        self.seq = 0

    def add(self, pkt, now):
        src, dst, sport, dport, proto, total, flags = pkt
        key = (src, dst, sport, dport, proto)
        f = self.flows.get(key)
        if f is None:
            f = {"src": src, "dst": dst, "sport": sport,
                 "dport": dport, "proto": proto, "packets": 0,
                 "octets": 0, "first": now, "last": now,
                 "tcp_flags": 0}
            self.flows[key] = f
        f["packets"] += 1
        f["octets"] += total
        f["last"] = now
        f["tcp_flags"] |= flags

    def expired(self, now, idle=15, active=60):
        out = [f for f in self.flows.values()
               if now - f["last"] >= idle or now - f["first"] >= active]
        for f in out:
            del self.flows[(f["src"], f["dst"], f["sport"],
                            f["dport"], f["proto"])]
        return out


def uptime_ms(now):
    return int((now - BOOT) * 1000) & 0xFFFFFFFF


def export_v5(flows, seq, now):
    hdr = struct.pack(">HHIIIIBBH", 5, len(flows), uptime_ms(now),
                      int(now), 0, seq, 0, 0, 0)
    recs = b""
    for f in flows:
        recs += struct.pack(
            ">IIIHHIIIIHHBBBBHHBBH",
            struct.unpack(">I", socket.inet_aton(f["src"]))[0],
            struct.unpack(">I", socket.inet_aton(f["dst"]))[0],
            0, 0, 0, f["packets"], f["octets"],
            uptime_ms(f["first"]), uptime_ms(f["last"]),
            f["sport"], f["dport"], 0, f["tcp_flags"], f["proto"],
            0, 0, 0, 0, 0)
    return hdr + recs


# v9/IPFIX share the template record layout used here.
FIELDS = [(8, 4), (12, 4), (7, 2), (11, 2), (4, 1), (6, 1),
          (2, 4), (1, 4), (22, 4), (21, 4)]  # src,dst,sport,dport,
# proto,tcpflags,packets,octets,first,last (sysUpTime ms for v9;
# IPFIX uses same IEs here with uptime values, documented)


def _template_set(version):
    fields = b"".join(struct.pack(">HH", t, ln) for t, ln in FIELDS)
    rec = struct.pack(">HH", 256, len(FIELDS)) + fields
    if version == 9:
        return struct.pack(">HH", 0, 4 + len(rec)) + rec
    return struct.pack(">HH", 2, 4 + len(rec)) + rec


def _data_set(flows):
    recs = b""
    for f in flows:
        recs += socket.inet_aton(f["src"]) + socket.inet_aton(f["dst"])
        recs += struct.pack(">HHBBIIII", f["sport"], f["dport"],
                            f["proto"], f["tcp_flags"], f["packets"],
                            f["octets"], uptime_ms(f["first"]),
                            uptime_ms(f["last"]))
    pad = (4 - len(recs) % 4) % 4
    return struct.pack(">HH", 256, 4 + len(recs) + pad) + recs + \
        b"\0" * pad


def export_v9(flows, seq, now):
    body = _template_set(9) + _data_set(flows)
    hdr = struct.pack(">HHIII", 9, 2, uptime_ms(now), int(now), seq)
    return hdr + body


def export_ipfix(flows, seq, now):
    body = _template_set(10) + _data_set(flows)
    hdr = struct.pack(">HHII", 10, 16 + len(body), int(now), seq)
    return hdr + body


EXPORTERS = {"5": export_v5, "9": export_v9, "ipfix": export_ipfix}


def capture_linux(iface):
    sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW,
                         socket.htons(0x0003))
    sock.bind((iface, 0))
    sock.settimeout(1.0)
    while True:
        try:
            frame, _ = sock.recvfrom(65535)
        except socket.timeout:
            yield None
            continue
        yield frame


def parse_bpf_buffer(data):
    """Yield frames from one BPF read. Malformed headers (hdrlen or
    caplen 0, or running past the buffer) stop parsing this buffer:
    advancing by (0+0+3)&~3 forever / re-reading the same bytes is
    the CPU-spin path on an idle or misconfigured interface."""
    off = 0
    while off + 18 <= len(data):
        # struct bpf_hdr: timeval(16) caplen(4) datalen(4) hdrlen(2)
        caplen, datalen, hdrlen = struct.unpack(
            "IIH", data[off + 16:off + 26])
        if hdrlen < 18 or caplen == 0 or off + hdrlen + caplen > len(data):
            break
        yield data[off + hdrlen:off + hdrlen + caplen]
        step = (hdrlen + caplen + 3) & ~3
        if step <= 0:
            break
        off += step


def capture_freebsd(iface):
    import fcntl
    fd = None
    for i in range(16):
        try:
            fd = os.open("/dev/bpf%d" % i, os.O_RDONLY)
            break
        except OSError:
            continue
    if fd is None:
        raise RuntimeError("no /dev/bpf device available")
    # struct ifreq: name[16] + padding
    ifreq = struct.pack("16s16s", iface.encode(), b"")
    fcntl.ioctl(fd, 0x8020426C, ifreq)  # BIOCSETIF
    fcntl.ioctl(fd, 0x80044270, struct.pack("I", 1))  # BIOCIMMEDIATE
    # BPF read length must match the kernel buffer length.
    buf = struct.pack("I", 0)
    res = fcntl.ioctl(fd, 0x40044266, buf, True)  # BIOCGBLEN
    blen = struct.unpack("I", res[:4])[0] or 32768
    os.set_blocking(fd, False)
    empty_streak = 0
    while True:
        try:
            data = os.read(fd, blen)
        except BlockingIOError:
            data = b""
        except OSError:
            data = b""
        if not data:
            # Empty read / EAGAIN: back off instead of spinning.
            empty_streak += 1
            time.sleep(min(1.0, 0.05 * (2 ** min(empty_streak, 5))))
            yield None
            continue
        empty_streak = 0
        frames = list(parse_bpf_buffer(data))
        if not frames:
            time.sleep(0.05)
            yield None
            continue
        for frame in frames:
            yield frame


def main():
    try:
        open("/var/run/titian-flow.pid", "w").write(str(os.getpid()))
    except OSError:
        pass
    cfg = S.flow_cfg()
    if not cfg:
        print("flowd: no config", file=sys.stderr)
        return 2
    exporter = EXPORTERS[cfg["version"]]
    dest = (cfg["exporter"], cfg["port"])
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    flows = Flows()
    sampling = max(1, cfg["sampling"])
    counter = 0
    last_export = time.time()
    print("titian-flowd: %s -> %s:%d version %s sampling 1-in-%d"
          % (cfg["interface"], dest[0], dest[1], cfg["version"],
             sampling), flush=True)
    capture = (capture_linux(cfg["interface"]) if S.IS_LINUX
               else capture_freebsd(cfg["interface"]))
    for frame in capture:
        now = time.time()
        if frame:
            counter += 1
            if counter % sampling == 0:
                pkt = parse_packet(frame)
                if pkt:
                    flows.add(pkt, now)
        if now - last_export >= 5:
            last_export = now
            out = flows.expired(now)
            if out:
                flows.seq += len(out)
                udp.sendto(exporter(out, flows.seq, now), dest)
                print("exported %d flow(s)" % len(out), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
