#!/usr/bin/env python3
"""在 Nano 上运行：抓取 UDP 5005 原始包，打印长度分布和前几个包的十六进制。"""
import socket
import struct
import time
from collections import Counter

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
sock.bind(("0.0.0.0", 5005))
sock.settimeout(18)

print("[CAP] listening on UDP 5005 for 18s ...", flush=True)
len_counter = Counter()
samples = {}      # length -> (hex, src)
magic_counter = Counter()
per_node = Counter()
start = time.time()
count = 0

while time.time() - start < 18:
    try:
        data, addr = sock.recvfrom(512)
    except socket.timeout:
        break
    count += 1
    ln = len(data)
    len_counter[ln] += 1
    magic = struct.unpack("<I", data[0:4])[0] if ln >= 4 else 0
    magic_counter[f"0x{magic:08X}"] += 1
    node_id = data[4] if ln >= 5 else -1
    per_node[(node_id, ln, f"0x{magic:08X}")] += 1
    if ln not in samples:
        samples[ln] = (data.hex(), addr[0], node_id, f"0x{magic:08X}")

print(f"\n[CAP] total packets: {count}", flush=True)
print(f"[CAP] length distribution: {dict(len_counter)}", flush=True)
print(f"[CAP] magic distribution: {dict(magic_counter)}", flush=True)
print(f"\n[CAP] per-node (node_id, length, magic) -> count:", flush=True)
for k, v in sorted(per_node.items()):
    print(f"   node={k[0]:>3} len={k[1]:>3} magic={k[2]} count={v}", flush=True)

print("\n[CAP] one sample per packet length (HEX):", flush=True)
for ln, (hx, src, nid, mg) in sorted(samples.items()):
    print(f"\n--- len={ln} src={src} node={nid} magic={mg} ---", flush=True)
    # 每行 16 字节打印
    for i in range(0, len(hx), 32):
        chunk = hx[i:i+32]
        # ASCII 标记偏移
        print(f"  off={i//2:>3}: {chunk}", flush=True)
    # 尝试按官方 ADR-018 32字节格式解析
    if ln >= 32:
        b = bytes.fromhex(hx)
        magic, = struct.unpack("<I", b[0:4])
        nid2 = b[4]
        flags = b[5]
        br_raw, = struct.unpack("<H", b[6:8])
        hr_raw, = struct.unpack("<I", b[8:12])
        rssi = struct.unpack("<b", b[12:13])[0]
        persons = b[13]
        motion_e, = struct.unpack("<f", b[16:20])
        pres_score, = struct.unpack("<f", b[20:24])
        ts, = struct.unpack("<I", b[24:28])
        print(f"  [ADR018-32] node={nid2} flags=0b{flags:08b}(pres={flags&1},fall={(flags>>1)&1},motion={(flags>>2)&1})", flush=True)
        print(f"              br_raw={br_raw}(/{100}={br_raw/100:.2f}BPM) hr_raw={hr_raw}(/{10000}={hr_raw/10000:.2f}BPM)", flush=True)
        print(f"              rssi={rssi} persons={persons} motion_energy={motion_e:.4f} presence_score={pres_score:.4f} ts={ts}ms", flush=True)
    # 尝试按 60 字节格式解析（旧桥接器）
    if ln >= 60:
        b = bytes.fromhex(hx)
        print(f"  [60B] node={b[4]} flags=0b{b[5]:08b} br_u16={struct.unpack('<H',b[6:8])[0]} hr_f={struct.unpack('<f',b[8:12])[0]:.2f}", flush=True)
        print(f"        u8@12={b[12]} u8@13={b[13]} f@16={struct.unpack('<f',b[16:20])[0]:.4f} f@20={struct.unpack('<f',b[20:24])[0]:.4f}", flush=True)
        print(f"        f@24={struct.unpack('<f',b[24:28])[0]:.4f} f@28={struct.unpack('<f',b[28:32])[0]:.4f} f@32={struct.unpack('<f',b[32:36])[0]:.4f}", flush=True)
        print(f"        f@36={struct.unpack('<f',b[36:40])[0]:.4f} u32@40={struct.unpack('<I',b[40:44])[0]} tail={b[44:].hex()}", flush=True)

print("\n[CAP] done", flush=True)
