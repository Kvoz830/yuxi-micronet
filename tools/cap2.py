#!/usr/bin/env python3
"""在 Nano 上用 sudo 运行：tcpdump 被动抓 UDP 5005（不影响桥接器），然后解析 pcap。"""
import shutil
import struct
import subprocess
import sys
import time
from collections import Counter

DUR = 15
PCAP = "/tmp/cap.pcap"

def ensure_tcpdump():
    if shutil.which("tcpdump"):
        return True
    print("[CAP] tcpdump 未安装，尝试 apt 安装 ...", flush=True)
    r = subprocess.run(["apt-get", "install", "-y", "tcpdump"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=180)
    print((r.stdout or "")[-500:], flush=True)
    if r.returncode != 0:
        print("[CAP] apt 失败:", (r.stderr or "")[-500:], flush=True)
        return False
    return bool(shutil.which("tcpdump"))

def capture():
    subprocess.run(["rm", "-f", PCAP])
    print(f"[CAP] tcpdump 抓包 {DUR}s (udp port 5005) ...", flush=True)
    try:
        p = subprocess.Popen(["tcpdump", "-i", "any", "-nn", "-w", PCAP,
                              "udp", "port", "5005"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(DUR)
        p.terminate()
        p.wait(timeout=5)
    except Exception as e:
        print("[CAP] tcpdump 异常:", e, flush=True)

def parse_pcap(path):
    data = open(path, "rb").read()
    if len(data) < 24:
        return None, []
    magic = data[:4]
    end = "<" if magic == b"\xd4\xc3\xb2\xa1" else ">"
    linktype = struct.unpack(end + "I", data[20:24])[0]
    off, payloads = 24, []
    while off + 16 <= len(data):
        ts_sec, ts_usec, incl, orig = struct.unpack(end + "IIII", data[off:off+16])
        off += 16
        pkt = data[off:off+incl]
        off += incl
        l2 = 14 if linktype == 1 else 16   # Ethernet vs Linux-cooked
        ipb = pkt[l2:]
        if len(ipb) < 20 or (ipb[0] >> 4) != 4:
            continue
        ihl = (ipb[0] & 0x0f) * 4
        if ipb[9] != 17:  # UDP
            continue
        udp = ipb[ihl:]
        if len(udp) < 8:
            continue
        sport, dport, ulen, _ = struct.unpack("!HHHH", udp[:8])
        if sport == 5005 or dport == 5005:
            payloads.append((sport, dport, udp[8:ulen], ts_sec, ts_usec))
    return linktype, payloads

def hexdump(b):
    for i in range(0, len(b), 16):
        chunk = b[i:i+16]
        hx = " ".join(f"{x:02x}" for x in chunk)
        print(f"   {i:>3}: {hx}", flush=True)

def decode_fields(b):
    if len(b) < 5:
        return
    mg = struct.unpack("<I", b[0:4])[0]
    nid = b[4]
    flags = b[5] if len(b) > 5 else 0
    print(f"   magic=0x{mg:08X} node={nid} flags=0b{flags:08b} "
          f"(pres={flags&1} fall={(flags>>1)&1} motion={(flags>>2)&1})", flush=True)
    print("   偏移  u32(LE)        i32          f32", flush=True)
    for o in range(0, len(b) - 3, 4):
        u = struct.unpack("<I", b[o:o+4])[0]
        i = struct.unpack("<i", b[o:o+4])[0]
        f = struct.unpack("<f", b[o:o+4])[0]
        fs = f"{f:.4f}" if 1e-6 < abs(f) < 1e9 else "-"
        mark = ""
        if o == 6: mark = " <- br_u16?"
        if o == 8: mark = " <- hr?"
        if o == 12: mark = " <- rssi/persons?"
        if o == 16: mark = " <- motion_energy?"
        if o == 20: mark = " <- presence_score?"
        if o == 24: mark = " <- timestamp?"
        print(f"   @{o:>3}  {u:>11}  {i:>11}  {fs:>12}{mark}", flush=True)

def main():
    if not ensure_tcpdump():
        sys.exit(1)
    capture()
    linktype, payloads = parse_pcap(PCAP)
    print(f"\n[CAP] linktype={linktype} 抓到 UDP 包: {len(payloads)}", flush=True)
    if not payloads:
        print("[CAP] 没抓到包！", flush=True)
        return

    len_c = Counter(len(p[2]) for p in payloads)
    magic_c = Counter()
    node_c = Counter()
    for _, _, b, _, _ in payloads:
        if len(b) >= 5:
            magic_c[f"0x{struct.unpack('<I', b[0:4])[0]:08X}"] += 1
            node_c[b[4]] += 1

    print(f"[CAP] 长度分布: {dict(len_c)}", flush=True)
    print(f"[CAP] magic 分布: {dict(magic_c)}", flush=True)
    print(f"[CAP] 每节点包数: {dict(sorted(node_c.items()))}", flush=True)

    # 每种长度取一个样本完整解码
    seen = set()
    for sport, dport, b, ts_s, ts_u in payloads:
        if len(b) in seen:
            continue
        seen.add(len(b))
        print(f"\n========== 样本: 长度={len(b)} src_port={sport} dst_port={dport} "
              f"到达={ts_s}.{ts_u:06d} ==========", flush=True)
        hexdump(b)
        decode_fields(b)

    # 同一节点连续包的时间间隔（数据刷新率）
    print("\n[CAP] 各节点包到达间隔(秒):", flush=True)
    last = {}
    gaps = {}
    for sport, dport, b, ts_s, ts_u in payloads:
        if len(b) < 5:
            continue
        nid = b[4]
        t = ts_s + ts_u / 1_000_000
        if nid in last:
            gaps.setdefault(nid, []).append(t - last[nid])
        last[nid] = t
    for nid in sorted(gaps):
        gs = gaps[nid]
        if gs:
            print(f"   节点{nid}: 平均间隔={sum(gs)/len(gs):.2f}s 最小={min(gs):.2f}s 最大={max(gs):.2f}s "
                  f"(共{len(gs)+1}包)", flush=True)

    print("\n[CAP] 完成", flush=True)

if __name__ == "__main__":
    main()
