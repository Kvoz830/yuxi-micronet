#!/usr/bin/env python3
"""第二轮：在 Nano 上 sudo 运行。分类解析所有 magic 的包，每类每节点取 3 个样本。"""
import struct
import subprocess
import time
from collections import defaultdict, Counter

DUR = 15
PCAP = "/tmp/cap3.pcap"

def capture():
    subprocess.run(["rm", "-f", PCAP])
    print(f"[CAP] tcpdump {DUR}s ...", flush=True)
    p = subprocess.Popen(["tcpdump", "-i", "any", "-nn", "-w", PCAP, "udp", "port", "5005"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(DUR)
    p.terminate()
    p.wait(timeout=5)

def parse_pcap(path):
    data = open(path, "rb").read()
    if len(data) < 24:
        return None, []
    magic = data[:4]
    end = "<" if magic == b"\xd4\xc3\xb2\xa1" else ">"
    linktype = struct.unpack(end + "I", data[20:24])[0]
    off, out = 24, []
    while off + 16 <= len(data):
        ts_sec, ts_usec, incl, orig = struct.unpack(end + "IIII", data[off:off+16])
        off += 16
        pkt = data[off:off+incl]
        off += incl
        l2 = 14 if linktype == 1 else 16
        ipb = pkt[l2:]
        if len(ipb) < 20 or (ipb[0] >> 4) != 4 or ipb[9] != 17:
            continue
        ihl = (ipb[0] & 0x0f) * 4
        udp = ipb[ihl:]
        if len(udp) < 8:
            continue
        sport, dport, ulen, _ = struct.unpack("!HHHH", udp[:8])
        if sport == 5005 or dport == 5005:
            out.append((udp[8:ulen], ts_sec + ts_usec/1e6))
    return linktype, out

def f(b, o):
    return struct.unpack("<f", b[o:o+4])[0]

def u(b, o):
    return struct.unpack("<I", b[o:o+4])[0]

def main():
    capture()
    linktype, pkts = parse_pcap(PCAP)
    print(f"[CAP] 共 {len(pkts)} 包", flush=True)

    by_magic = defaultdict(list)
    counts = Counter()
    for b, ts in pkts:
        if len(b) >= 5:
            mg = struct.unpack("<I", b[0:4])[0]
            nid = b[4]
            by_magic[mg].append((nid, b, ts))
            counts[(f"0x{mg:08X}", len(b), nid)] += 1

    print("\n=== 各 magic 类型每节点包数 ===", flush=True)
    types = defaultdict(set)
    for (mg, ln, nid), c in sorted(counts.items()):
        types[mg].add(ln)
        print(f"  {mg} len={ln:>3} 节点{nid}: {c}包", flush=True)

    # ---- 官方 vitals: C5110002 (32B, ADR-018) ----
    print("\n########## magic=0xC5110002 官方 Vitals Packet (32B) ##########", flush=True)
    samples = defaultdict(list)
    for nid, b, ts in by_magic.get(0xC5110002, []):
        if len(samples[nid]) < 3:
            samples[nid].append((b, ts))
    for nid in sorted(samples):
        for b, ts in samples[nid]:
            flags = b[5]
            br_u16 = struct.unpack("<H", b[6:8])[0]
            hr_u32 = struct.unpack("<I", b[8:12])[0]
            rssi = struct.unpack("<b", b[12:13])[0]
            persons = b[13]
            me = f(b, 16)
            ps = f(b, 20)
            tstamp = u(b, 24)
            print(f"  节点{nid} flags=0b{flags:08b}(p={flags&1},f={(flags>>1)&1},m={(flags>>2)&1}) "
                  f"br_u16={br_u16}(/{100}={br_u16/100:.2f}) hr_u32={hr_u32}(/{10000}={hr_u32/10000:.2f}) "
                  f"rssi={rssi} persons={persons} motionE={me:.4f} presScore={ps:.4f} ts={tstamp}ms", flush=True)
            print(f"         hex={b.hex()}", flush=True)

    # ---- 扩展 vitals: C5110006 (60B) ----
    print("\n########## magic=0xC5110006 扩展 Vitals (60B) ##########", flush=True)
    samples = defaultdict(list)
    for nid, b, ts in by_magic.get(0xC5110006, []):
        if len(samples[nid]) < 3:
            samples[nid].append((b, ts))
    for nid in sorted(samples):
        for b, ts in samples[nid]:
            flags = b[5]
            print(f"  节点{nid} flags=0b{flags:08b}(p={flags&1},f={(flags>>1)&1},m={(flags>>2)&1}) "
                  f"fp_u16@6={struct.unpack('<H',b[6:8])[0]} "
                  f"f@8={f(b,8):.3f} f@16={f(b,16):.3f} || "
                  f"f@20={f(b,20):.2f} f@24={f(b,24):.2f} f@28={f(b,28):.2f} "
                  f"f@32={f(b,32):.2f} f@36={f(b,36):.3f} || "
                  f"f@40={f(b,40):.3f} f@44={f(b,44):.3f} f@48={f(b,48):.3f} "
                  f"u@52={u(b,52)} u@56={u(b,56)}(f={f(b,56):.1f})", flush=True)

    # ---- 质量包: C5110003 (48B) ----
    print("\n########## magic=0xC5110003 质量包 (48B) ##########", flush=True)
    samples = defaultdict(list)
    for nid, b, ts in by_magic.get(0xC5110003, []):
        if len(samples[nid]) < 2:
            samples[nid].append((b, ts))
    for nid in sorted(samples):
        for b, ts in samples[nid]:
            print(f"  节点{nid}: f@16={f(b,16):.3f} f@20={f(b,20):.3f} f@24={f(b,24):.3f} "
                  f"f@28={f(b,28):.3f} f@32={f(b,32):.3f} f@36={f(b,36):.3f} f@44={f(b,44):.3f}", flush=True)

    # ---- 轻量定点包: C511A110 (32B) ----
    print("\n########## magic=0xC511A110 轻量包 (32B) ##########", flush=True)
    samples = defaultdict(list)
    for nid, b, ts in by_magic.get(0xC511A110, []):
        if len(samples[nid]) < 3:
            samples[nid].append((b, ts))
    for nid in sorted(samples):
        for b, ts in samples[nid]:
            print(f"  节点{nid} flags=0b{b[5]:08b} u16@6={struct.unpack('<H',b[6:8])[0]} "
                  f"u32@8={u(b,8)} u32@12={u(b,12)} u32@16={u(b,16)} "
                  f"u32@20={u(b,20)} u32@24={u(b,24)} u32@28={u(b,28)}", flush=True)

    print("\n[CAP] done", flush=True)

if __name__ == "__main__":
    main()
