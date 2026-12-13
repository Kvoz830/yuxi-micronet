#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sensing_bridge.py — UDP 到 WebSocket 桥接服务器（纯标准库版）

部署目标：Jetson Nano（aarch64 / Ubuntu 18.04 / Python 3.6.9）
零第三方依赖，仅用 Python 标准库实现 WebSocket。

职责：
  1. 监听 UDP 5005 端口，接收 ESP32-S3 WiFi CSI 节点上报的 60 字节数据包；
  2. 解析二进制包（magic 0xC5110006），提取呼吸 / 心率 / 在场 / 跌倒等体征；
  3. 通过 WebSocket 8765 端口向仪表盘实时广播 JSON 消息（支持多客户端）；
  4. 提供 8766 端口的 HTTP 状态查询接口。
"""

import asyncio
import json
import logging
import os
import struct
import sys
import time
import hashlib
import base64

# --------------------------------------------------------------------------- #
# 运行配置
# --------------------------------------------------------------------------- #
HOST = os.environ.get("BIND_HOST", "0.0.0.0")
UDP_PORT = int(os.environ.get("UDP_PORT", "5005"))
WEBSOCKET_PORT = int(os.environ.get("WEBSOCKET_PORT", "8765"))
HTTP_PORT = int(os.environ.get("HTTP_PORT", "8766"))

# 协议常量
MAGIC = 0xC5110006
PACKET_SIZE = 60

# 60 字节数据包格式（小端紧凑封装）
PACKET_FORMAT = "<IBBHfIfffffffffII"
assert struct.calcsize(PACKET_FORMAT) == PACKET_SIZE

# 标志位
FLAG_PRESENCE = 0x01
FLAG_FALL = 0x02
FLAG_MOTION = 0x04

# 在线判定
NODE_TIMEOUT = 30.0
STATUS_INTERVAL = 5.0

# WebSocket 协议常量
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
WS_OPCODE_TEXT = 0x1

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger("sensing-bridge")


# --------------------------------------------------------------------------- #
# 数据包解析
# --------------------------------------------------------------------------- #
def parse_packet(data, addr):
    """解析 ESP32-S3 CSI 数据包，返回结构化字典；无法解析时返回 None。

    注意：早期感知节点固件在填充 60 字节报文时，字段语义与本
    桥接器 PACKET_FORMAT 的定义存在不一致。下面在解析后对受影响字段做了
    语义修正，以保证下游拿到的数据符合生理范围与 0~1 置信度约定。
    """
    if len(data) != PACKET_SIZE:
        # 固件还会发出长度 148/48/32 等非 vitals 报文（状态/调试等），
        # 降级到 DEBUG，避免日志被刷屏
        logger.debug("丢弃数据包：来自 %s 长度 %d（期望 %d）", addr[0], len(data), PACKET_SIZE)
        return None

    try:
        fields = struct.unpack(PACKET_FORMAT, data)
    except struct.error as exc:
        logger.warning("解析失败（来自 %s）：%s", addr[0], exc)
        return None

    (magic, node_id, flags, breathing_rate_fp, presence_confidence,
     _reserved1, signal_quality, breathing_bpm, motion_energy,
     breathing_confidence, heart_rate_bpm, heartbeat_confidence,
     _reserved2, _reserved3, overall_quality, rssi_or_meta,
     timestamp_or_crc) = fields

    if magic != MAGIC:
        logger.warning("丢弃数据包：来自 %s magic=0x%08X（期望 0x%08X）", addr[0], magic, MAGIC)
        return None

    # 临时调试：打印固件原始字段值，用于诊断
    if node_id in (5, 6):
        logger.warning(
            "[RAW] 节点%d flags=0x%02X sig_q=%.4f br_bpm=%.4f br_conf=%.4f hr_bpm=%.4f hr_conf=%.4f overall=%.4f meta=%d",
            node_id, flags, signal_quality, breathing_bpm, breathing_confidence,
            heart_rate_bpm, heartbeat_confidence, overall_quality, rssi_or_meta,
        )

    presence = bool(flags & FLAG_PRESENCE)
    fall = bool(flags & FLAG_FALL)
    motion = bool(flags & FLAG_MOTION)

    # ====== 字段语义修正（针对早期感知节点固件） ======
    # 1) breathing_confidence 修正：
    #    固件把 breathing_bpm 副本误填到此字段（实测两者数值完全相同且 > 1.0）
    #    因此改用 hr_confidence（固件此字段输出正常，实测稳定在 0.8）作为真实置信度
    if breathing_confidence > 1.0:
        # 用 hr_confidence 作为 breathing 置信度的代理
        breathing_confidence_norm = float(heartbeat_confidence)
    else:
        breathing_confidence_norm = float(breathing_confidence)

    # 2) signal_quality 修正：固件填的是 0/1 布尔标志而非真实质量分
    if signal_quality in (0.0, 1.0):
        signal_quality_norm = 0.85 if signal_quality > 0.5 else 0.0
    else:
        signal_quality_norm = max(0.0, min(1.0, float(signal_quality)))

    # 3) heartbeat_confidence 保留（固件此字段输出正常）
    heartbeat_confidence_norm = float(heartbeat_confidence)

    # 4) 生理范围合理性过滤：
    #    呼吸 6~30 BPM（放宽到 6，覆盖弱呼吸/儿童）
    #    心率 40~120 BPM（放宽到 40，覆盖深度睡眠/运动员水平）
    BR_MIN, BR_MAX = 6.0, 30.0
    HR_MIN, HR_MAX = 40.0, 120.0
    br_valid = (BR_MIN <= breathing_bpm <= BR_MAX)
    hr_valid = (HR_MIN <= heart_rate_bpm <= HR_MAX)

    if not br_valid:
        breathing_bpm = 0.0
        breathing_confidence_norm = 0.0
    if not hr_valid:
        heart_rate_bpm = 0.0
        heartbeat_confidence_norm = 0.0

    # 5) presence 软推断：固件自适应阈值未校准时 presence=False，
    #    但若呼吸/心率在合理范围内且非零，则强制视为在场
    if not presence and (breathing_bpm > 0.1 or heart_rate_bpm > 0.1):
        presence = True

    # 6) 若呼吸心率都被过滤掉，则强制 presence=False，避免误导
    if breathing_bpm < 0.1 and heart_rate_bpm < 0.1:
        presence = False

    return {
        "node_id": node_id,
        "flags": flags,
        "presence": presence,
        "fall": fall,
        "motion": motion,
        "breathing_bpm": round(breathing_bpm, 2),
        "heart_rate_bpm": round(heart_rate_bpm, 2),
        "breathing_confidence": round(breathing_confidence_norm, 4),
        "signal_quality": round(signal_quality_norm, 4),
        "rssi": rssi_or_meta,  # 注意：固件填的不是真实 RSSI，保留原值作为元数据
        "ip": addr[0],
        "timestamp": time.time(),
        "presence_confidence": round(presence_confidence, 4),
        "motion_energy": round(motion_energy, 4),
        "heartbeat_confidence": round(heartbeat_confidence_norm, 4),
        "overall_quality": round(overall_quality, 4),
        "breathing_rate_fp": breathing_rate_fp,
        "timestamp_or_crc": timestamp_or_crc,
    }


# --------------------------------------------------------------------------- #
# 节点注册表
# --------------------------------------------------------------------------- #
class NodeRegistry(object):
    """按 node_id 跟踪节点最新状态。

    为消除固件呼吸/心率瞬时跳变，对每个节点维护最近 SMOOTH_WINDOW 次
    采样的滑动窗口，build_*_message 时输出中位数。
    """

    SMOOTH_WINDOW = 8  # 滑动窗口大小

    def __init__(self):
        self.nodes = {}
        # 滑动窗口：node_id -> {"br": deque, "hr": deque, "br_conf": deque, "hr_conf": deque}
        from collections import deque
        self._windows = {}

    def update(self, parsed):
        nid = parsed["node_id"]
        # 更新最新状态
        self.nodes[nid] = parsed
        # 更新滑动窗口
        if nid not in self._windows:
            from collections import deque
            self._windows[nid] = {
                "br": deque(maxlen=self.SMOOTH_WINDOW),
                "hr": deque(maxlen=self.SMOOTH_WINDOW),
                "br_conf": deque(maxlen=self.SMOOTH_WINDOW),
                "hr_conf": deque(maxlen=self.SMOOTH_WINDOW),
            }
        w = self._windows[nid]
        w["br"].append(parsed["breathing_bpm"])
        w["hr"].append(parsed["heart_rate_bpm"])
        w["br_conf"].append(parsed["breathing_confidence"])
        w["hr_conf"].append(parsed["heartbeat_confidence"])

    @staticmethod
    def _median(values):
        """返回列表中位数；空列表返回 0。"""
        if not values:
            return 0.0
        s = sorted(values)
        n = len(s)
        mid = n // 2
        if n % 2 == 1:
            return float(s[mid])
        return (s[mid - 1] + s[mid]) / 2.0

    def _smoothed(self, node_id, parsed):
        """对单节点返回滑动中位数平滑后的字段。"""
        w = self._windows.get(node_id)
        if not w or len(w["br"]) < 2:
            # 窗口未填满，直接返回原值
            return parsed["breathing_bpm"], parsed["heart_rate_bpm"], \
                   parsed["breathing_confidence"], parsed["heartbeat_confidence"]
        br = self._median(w["br"])
        hr = self._median(w["hr"])
        br_conf = self._median(w["br_conf"])
        hr_conf = self._median(w["hr_conf"])
        return br, hr, br_conf, hr_conf

    def build_vitals_message(self, parsed):
        nid = parsed["node_id"]
        br, hr, br_conf, hr_conf = self._smoothed(nid, parsed)
        return {
            "type": "vitals",
            "node_id": nid,
            "flags": parsed["flags"],
            "presence": parsed["presence"],
            "fall": parsed["fall"],
            "motion": parsed["motion"],
            "breathing_bpm": round(br, 2),
            "heart_rate_bpm": round(hr, 2),
            "breathing_confidence": round(br_conf, 4),
            "signal_quality": parsed["signal_quality"],
            "rssi": parsed["rssi"],
            "ip": parsed["ip"],
            "timestamp": parsed["timestamp"],
        }

    def build_status_message(self):
        now = time.time()
        nodes = []
        for node_id in sorted(self.nodes.keys()):
            state = self.nodes[node_id]
            online = (now - state["timestamp"]) < NODE_TIMEOUT
            br, hr, br_conf, hr_conf = self._smoothed(node_id, state)
            nodes.append({
                "node_id": node_id,
                "online": online,
                "ip": state["ip"],
                "last_seen": round(state["timestamp"], 3),
                "presence": state["presence"],
                "fall": state["fall"],
                "motion": state["motion"],
                "breathing_bpm": round(br, 2),
                "heart_rate_bpm": round(hr, 2),
                "breathing_confidence": round(br_conf, 4),
                "signal_quality": state["signal_quality"],
                "rssi": state["rssi"],
                "seconds_since_seen": round(now - state["timestamp"], 2),
            })
        return {
            "type": "node_status",
            "timestamp": now,
            "node_count": len(nodes),
            "nodes": nodes,
        }


# --------------------------------------------------------------------------- #
# 纯标准库 WebSocket 实现
# --------------------------------------------------------------------------- #
def ws_accept_key(client_key):
    """计算 WebSocket 握手 accept key。"""
    digest = hashlib.sha1((client_key + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def ws_encode_frame(message):
    """编码 WebSocket 文本帧（服务端发送，无需 mask）。"""
    payload = message.encode("utf-8")
    header = bytearray()
    header.append(0x80 | WS_OPCODE_TEXT)  # FIN + text opcode

    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header += struct.pack("!H", length)
    else:
        header.append(127)
        header += struct.pack("!Q", length)

    return bytes(header) + payload


async def ws_read_frame(reader):
    """读取一个 WebSocket 帧，返回 payload bytes 或 None（连接关闭）。"""
    # 读取帧头前 2 字节
    header = await reader.readexactly(2)
    opcode = header[0] & 0x0F
    masked = (header[1] & 0x80) != 0
    payload_len = header[1] & 0x7F

    if payload_len == 126:
        ext = await reader.readexactly(2)
        payload_len = struct.unpack("!H", ext)[0]
    elif payload_len == 127:
        ext = await reader.readexactly(8)
        payload_len = struct.unpack("!Q", ext)[0]

    if masked:
        mask = await reader.readexactly(4)

    payload = await reader.readexactly(payload_len) if payload_len > 0 else b""

    if masked:
        payload = bytes(payload[i] ^ mask[i % 4] for i in range(len(payload)))

    # 处理关闭帧
    if opcode == 0x8:
        return None

    return payload


# --------------------------------------------------------------------------- #
# UDP 协议端点
# --------------------------------------------------------------------------- #
class CSIDatagramProtocol(asyncio.DatagramProtocol):
    """接收 ESP32-S3 节点 UDP 数据报。"""

    def __init__(self, bridge):
        self.bridge = bridge
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport
        sock = transport.get_extra_info("socket")
        local = sock.getsockname() if sock else (HOST, UDP_PORT)
        logger.info("UDP socket 就绪：%s", local)

    def datagram_received(self, data, addr):
        parsed = parse_packet(data, addr)
        if parsed is None:
            return
        self.bridge.registry.update(parsed)
        message = json.dumps(
            self.bridge.registry.build_vitals_message(parsed),
            ensure_ascii=False,
        )
        self.bridge.broadcast_raw(message)
        logger.info(
            "节点%d %s | 在场=%s 跌倒=%s 运动=%s | 呼吸=%.2f 心率=%.2f | 置信=%.2f 质量=%.2f RSSI=%d",
            parsed["node_id"], parsed["ip"],
            parsed["presence"], parsed["fall"], parsed["motion"],
            parsed["breathing_bpm"], parsed["heart_rate_bpm"],
            parsed["breathing_confidence"], parsed["signal_quality"],
            parsed["rssi"],
        )

    def error_received(self, exc):
        logger.error("UDP 接收错误：%s", exc)


# --------------------------------------------------------------------------- #
# 桥接服务主体
# --------------------------------------------------------------------------- #
class Bridge(object):
    """聚合 UDP 输入、WebSocket 广播、HTTP 状态端点的桥接服务。"""

    def __init__(self):
        self.registry = NodeRegistry()
        self.ws_clients = set()  # 存储 (reader, writer) 元组

    def broadcast_raw(self, message_str):
        """同步广播原始字符串到所有 WS 客户端（在事件循环线程中调用）。"""
        if not self.ws_clients:
            return
        frame = ws_encode_frame(message_str)
        dead = []
        for client in list(self.ws_clients):
            writer = client[1]
            try:
                writer.write(frame)
            except Exception:
                dead.append(client)
        for client in dead:
            self.ws_clients.discard(client)

    async def broadcast(self, message_str):
        """异步广播（兼容旧调用路径）。"""
        self.broadcast_raw(message_str)

    # —— WebSocket 连接处理 —— #
    async def ws_handler(self, reader, writer):
        """处理 WebSocket 握手 + 数据帧循环。"""
        peer = writer.get_extra_info("peername")

        try:
            # 1. 读取 HTTP 升级请求
            request_line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            headers = {}
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=5.0)
                if line in (b"\r\n", b"\n", b""):
                    break
                try:
                    decoded = line.decode("latin-1").strip()
                    if ":" in decoded:
                        key, val = decoded.split(":", 1)
                        headers[key.strip().lower()] = val.strip()
                except Exception:
                    pass

            # 2. 验证 WebSocket 升级请求
            ws_key = headers.get("sec-websocket-key")
            if not ws_key:
                # 不是 WebSocket 请求，返回 400
                body = b"Not a WebSocket request"
                resp = (
                    "HTTP/1.1 400 Bad Request\r\n"
                    "Content-Length: %d\r\n"
                    "Connection: close\r\n\r\n" % len(body)
                ).encode("latin-1")
                writer.write(resp + body)
                await writer.drain()
                writer.close()
                return

            # 3. 发送 101 Switching Protocols 响应
            accept_key = ws_accept_key(ws_key)
            response = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Accept: %s\r\n"
                "\r\n" % accept_key
            ).encode("latin-1")
            writer.write(response)
            await writer.drain()

            # 4. 注册客户端
            self.ws_clients.add((reader, writer))
            logger.info("WebSocket 客户端已连接：%s（当前 %d 个）", peer, len(self.ws_clients))

            # 5. 发送初始状态
            status_msg = json.dumps(self.registry.build_status_message(), ensure_ascii=False)
            writer.write(ws_encode_frame(status_msg))
            await writer.drain()

            # 6. 持续读取客户端消息（忽略内容），直到连接关闭
            while True:
                payload = await ws_read_frame(reader)
                if payload is None:
                    break  # 客户端关闭连接

        except asyncio.TimeoutError:
            pass
        except (ConnectionResetError, BrokenPipeError):
            pass
        except Exception as exc:
            logger.debug("WebSocket 处理异常：%s", exc)
        finally:
            self.ws_clients.discard((reader, writer))
            logger.info("WebSocket 客户端已断开：%s（剩余 %d 个）", peer, len(self.ws_clients))
            try:
                writer.close()
            except Exception:
                pass

    # —— HTTP 状态端点 —— #
    async def http_handler(self, reader, writer):
        """极简 HTTP：/status 返回节点状态，/health 返回存活探针。"""
        try:
            request_line = await asyncio.wait_for(reader.readline(), timeout=2.0)
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=2.0)
                if line in (b"\r\n", b"\n", b""):
                    break

            parts = request_line.decode("latin-1").split()
            path = parts[1] if len(parts) >= 2 else "/"

            if path in ("/", "/status", "/nodes"):
                payload_dict = self.registry.build_status_message()
                payload_dict["service"] = "sensing-bridge"
                payload_dict["udp_port"] = UDP_PORT
                payload_dict["websocket_port"] = WEBSOCKET_PORT
                body = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
                status_line = "HTTP/1.1 200 OK"
            elif path == "/health":
                body = b'{"status":"ok","service":"sensing-bridge"}'
                status_line = "HTTP/1.1 200 OK"
            else:
                body = b'{"error":"not found"}'
                status_line = "HTTP/1.1 404 Not Found"

            header = (
                "%s\r\n"
                "Content-Type: application/json; charset=utf-8\r\n"
                "Content-Length: %d\r\n"
                "Access-Control-Allow-Origin: *\r\n"
                "Cache-Control: no-store\r\n"
                "Connection: close\r\n"
                "\r\n" % (status_line, len(body))
            ).encode("latin-1")
            writer.write(header + body)
            await writer.drain()
        except (asyncio.TimeoutError, Exception):
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass

    # —— 周期性节点状态广播 —— #
    async def run_periodic_status(self):
        """每 STATUS_INTERVAL 秒向所有客户端广播一次全量节点状态。"""
        while True:
            await asyncio.sleep(STATUS_INTERVAL)
            message = json.dumps(self.registry.build_status_message(), ensure_ascii=False)
            self.broadcast_raw(message)
            logger.info("已广播节点状态：%d 个节点", len(self.registry.nodes))

    # —— 服务编排 —— #
    async def serve_forever(self):
        loop = asyncio.get_event_loop()

        # 1) UDP 监听
        await loop.create_datagram_endpoint(
            lambda: CSIDatagramProtocol(self),
            local_addr=(HOST, UDP_PORT),
        )
        logger.info("UDP 监听已启动 %s:%d（ESP32 CSI 数据包）", HOST, UDP_PORT)

        # 2) WebSocket 服务（纯 asyncio TCP 实现）
        ws_server = await asyncio.start_server(self.ws_handler, HOST, WEBSOCKET_PORT)
        logger.info("WebSocket 服务已启动 ws://%s:%d（仪表盘接入）", HOST, WEBSOCKET_PORT)

        # 3) HTTP 状态端点
        http_server = await asyncio.start_server(self.http_handler, HOST, HTTP_PORT)
        logger.info("HTTP 状态端点已启动 http://%s:%d/status", HOST, HTTP_PORT)

        # 4) 周期状态广播
        status_task = asyncio.ensure_future(self.run_periodic_status())

        logger.info("=" * 60)
        logger.info("感知桥接服务器就绪 | UDP:%d -> WS:%d | HTTP:%d", UDP_PORT, WEBSOCKET_PORT, HTTP_PORT)
        logger.info("=" * 60)

        try:
            # 永久阻塞以维持服务运行
            while True:
                await asyncio.sleep(3600)
        except asyncio.CancelledError:
            pass
        finally:
            status_task.cancel()
            ws_server.close()
            http_server.close()


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def main():
    bridge = Bridge()
    if hasattr(asyncio, "run"):
        try:
            asyncio.run(bridge.serve_forever())
        except KeyboardInterrupt:
            logger.info("收到中断信号，服务退出")
    else:
        loop = asyncio.get_event_loop()
        try:
            loop.run_until_complete(bridge.serve_forever())
        except KeyboardInterrupt:
            logger.info("收到中断信号，服务退出")
        finally:
            loop.close()


if __name__ == "__main__":
    main()
