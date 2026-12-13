#!/usr/bin/env python3
"""ESP32 感知节点桥接器（v0.8.8 基线）：UDP 5005 → WebSocket 8765 + HTTP 8766。

按 ADR-018 Vitals Packet (32 bytes, magic 0xC5110002) 解析。
"""
import asyncio, json, logging, socket, struct, time
from collections import defaultdict
from websocket_server import WebsocketServer

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s')
log = logging.getLogger("bridge")

# ===== Vitals Packet 格式（v0.8.8 官方 32 字节）=====
# Offset  Size  Field
# 0       4     Magic: 0xC5110002
# 4       1     Node ID
# 5       1     Flags (bit0=presence, bit1=fall, bit2=motion)
# 6       2     Breathing rate (BPM * 100, fixed-point u16)
# 8       4     Heart rate (BPM * 10000, fixed-point u32)
# 12      1     RSSI (i8 有符号)
# 13      1     Number of detected persons
# 14      2     Reserved
# 16      4     Motion energy (f32)
# 20      4     Presence score (f32)
# 24      4     Timestamp (ms since boot)
# 28      4     Reserved

VITALS_MAGIC = 0xC5110002
VITALS_SIZE = 32
VITALS_FORMAT = '<IBBHI BBHffII'  # little-endian

# 节点 IP → node_id 映射（实际部署 4 节点：n1 左前角 / n2 右后角 / ext1 左后角 / ext2 右前角）
NODE_IP_MAP = {
    "192.168.58.126": 1,
    "192.168.58.208": 2,
    "192.168.58.176": 5,
    "192.168.58.40": 6,
}

# node_id → 名称
NODE_NAMES = {1: "n1", 2: "n2", 5: "ext1", 6: "ext2"}

# 全局状态
nodes_status = {}
packet_stats = defaultdict(int)
last_vitals = {}

# WebSocket 服务器
ws_server = None


def parse_vitals(data: bytes, ip: str):
    """解析 32 字节 Vitals Packet。"""
    if len(data) < VITALS_SIZE:
        return None

    magic, node_id, flags, br_raw, hr_raw, rssi, n_persons, \
        _reserved, motion_e, presence_score, timestamp, _reserved2 = \
        struct.unpack_from(VITALS_FORMAT, data, 0)

    if magic != VITALS_MAGIC:
        return None

    # 字段解析
    presence = bool(flags & 0x01)
    fall = bool(flags & 0x02)
    motion_flag = bool(flags & 0x04)

    breathing = br_raw / 100.0  # BPM * 100 → BPM
    heart = hr_raw / 10000.0   # BPM * 10000 → BPM
    rssi_signed = struct.unpack('b', bytes([rssi]))[0]  # i8 有符号

    # 节点状态
    now = time.time()
    node_id = NODE_IP_MAP.get(ip, node_id)

    vitals = {
        "node_id": node_id,
        "name": NODE_NAMES.get(node_id, f"n{node_id}"),
        "ip": ip,
        "presence": presence,
        "fall": fall,
        "motion": motion_flag,
        "motion_energy": round(motion_e, 4),
        "breathing_bpm": round(breathing, 2),
        "heart_rate_bpm": round(heart, 2),
        "rssi": rssi_signed,
        "n_persons": n_persons,
        "presence_score": round(presence_score, 4),
        "timestamp_ms": timestamp,
        "ts": now,
    }

    nodes_status[node_id] = vitals
    last_vitals[node_id] = vitals
    packet_stats[node_id] += 1

    return vitals


def handle_udp():
    """接收 ESP32 UDP 报文。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(('0.0.0.0', 5005))
    sock.setblocking(False)
    log.info("UDP 监听 0.0.0.0:5005")

    loop = asyncio.get_event_loop()

    def on_readable():
        try:
            data, addr = sock.recvfrom(2048)
            ip = addr[0]
            vitals = parse_vitals(data, ip)
            if vitals:
                # 推送到 WebSocket
                msg = json.dumps({"type": "vitals", "data": vitals})
                if ws_server:
                    ws_server.send_message_to_all(msg)
        except BlockingIOError:
            pass
        except Exception as e:
            log.warning(f"解析错误: {e}")

    loop.add_reader(sock.fileno(), on_readable)


def broadcast_status():
    """每 5 秒广播全量节点状态。"""
    global ws_server
    if ws_server:
        status = {
            "type": "node_status",
            "data": {
                str(nid): {
                    "online": time.time() - s.get("ts", 0) < 30,
                    "ip": s.get("ip", ""),
                    **{k: v for k, v in s.items() if k not in ("ts", "ip")}
                }
                for nid, s in nodes_status.items()
            }
        }
        ws_server.send_message_to_all(json.dumps(status))


async def status_loop():
    while True:
        await asyncio.sleep(5)
        broadcast_status()


# WebSocket 回调
def ws_new_client(client, server):
    log.info(f"WebSocket 客户端连接: {client['id']}")


def ws_client_left(client, server):
    log.info(f"WebSocket 客户端断开: {client['id']}")


def main():
    global ws_server

    # 启动 WebSocket 服务器
    ws_server = WebsocketServer(host='0.0.0.0', port=8765)
    ws_server.set_fn_new_client(ws_new_client)
    ws_server.set_fn_client_left(ws_client_left)

    # 启动 UDP 接收
    handle_udp()

    # 启动状态广播
    loop = asyncio.get_event_loop()
    asyncio.ensure_future(status_loop())

    log.info("桥接器启动完成: UDP:5005 → WS:8765 + HTTP:8766")

    # 启动 HTTP 状态端点（简单 socket）
    import threading
    def http_server():
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(('0.0.0.0', 8766))
        s.listen(5)
        while True:
            conn, addr = s.accept()
            try:
                req = conn.recv(1024)
                body = json.dumps({"nodes": nodes_status, "stats": dict(packet_stats)})
                resp = f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n{body}"
                conn.sendall(resp.encode())
            except:
                pass
            finally:
                conn.close()
    threading.Thread(target=http_server, daemon=True).start()

    # 运行 WebSocket 服务器
    ws_server.run_forever()


if __name__ == '__main__':
    main()
