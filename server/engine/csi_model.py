"""深度学习通道：官方预训练 CSI 对比编码器（纯 NumPy 推理，零框架依赖）。

模型来源：Hugging Face 公开预训练权重（MIT 协议）
  - csi-embed-v2.safetensors   8→64→128 对比编码器（fc + BatchNorm + GELU，9280 参数）
      官方 v2 文档：InfoNCE 自监督训练，held-out 时间三元组准确率 82.3%
      （原始 8 维特征基线 66.4%，随机初始化编码器 69.6%）
  - presence-head.json         存在检测头（128→1 线性层）
      官方已公开撤回该头"单类录像 100% 准确率"的声明（issue #882）；
      本工程只把它作为辅助置信度展示，不参与人数/占位判决。

输入契约（官方 ADR-069 特征包，48B / 0xC5110003 / 1Hz）：
  dim0 存在得分(0~1)  dim1 运动能量(0~1)  dim2 呼吸(÷30)  dim3 心率(÷120)
  dim4 相位方差(0~1)  dim5 人数(÷4)      dim6 跌倒(0/1)  dim7 RSSI((rssi+100)/100)
  8 维特征由固件在板端归一化，桥接器原样透传，本模块只消费、不改造。

实现说明：不依赖 torch / tensorflow / onnxruntime —— safetensors 头部是
JSON，权重张量按 row-major 直接 np.frombuffer 读取；前向仅两处矩阵乘 +
两组 BN，单节点单次推理 < 0.1 ms（官方 M4 Pro 实测 0.008 ms/嵌入）。
"""
from __future__ import annotations

import json
import logging
import math
import os
import struct
import time
from collections import deque

log = logging.getLogger("csi_model")

try:
    import numpy as np
    _HAS_NUMPY = True
except Exception:  # pragma: no cover - 环境缺依赖时降级
    np = None
    _HAS_NUMPY = False

# 模型文件所在目录（server/models/），可用环境变量覆盖
_MODEL_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "models")
ENCODER_PATH = os.environ.get(
    "CSI_EMBED_PATH", os.path.join(_MODEL_DIR, "csi-embed-v2.safetensors"))
HEAD_PATH = os.environ.get(
    "CSI_HEAD_PATH", os.path.join(_MODEL_DIR, "presence-head.json"))

# safetensors dtype 字符串 → numpy dtype
_DTYPES = {
    "F32": np.float32, "F16": np.float16, "BF16": np.float32,
    "I64": np.int64, "I32": np.int32, "I16": np.int16, "I8": np.int8, "U8": np.uint8,
    "F64": np.float64, "BOOL": np.bool_,
}


def _load_safetensors(path: str) -> dict:
    """极简 safetensors 读取器：8B 头长 + JSON 头 + 原始张量数据。"""
    with open(path, "rb") as f:
        header_len = struct.unpack("<Q", f.read(8))[0]
        header = json.loads(f.read(header_len).decode("utf-8"))
        data = f.read()
    tensors = {}
    for name, info in header.items():
        if name == "__metadata__" or name.startswith("__"):
            continue
        dtype = _DTYPES.get(info["dtype"])
        if dtype is None:
            raise ValueError(f"不支持的 safetensors dtype: {info['dtype']}")
        start, end = info["data_offsets"]
        arr = np.frombuffer(data[start:end], dtype=dtype)
        tensors[name] = arr.reshape(info["shape"]).astype(np.float32)
    return tensors


def _gelu(x):
    """PyTorch 默认 GELU（精确 erf 形式）：0.5x(1+erf(x/√2))。"""
    erf = np.vectorize(math.erf)
    return 0.5 * x * (1.0 + erf(x / math.sqrt(2.0)))


class CsiEmbedEncoder:
    """官方 csi-embed-v2 编码器（eval 模式）的 NumPy 实现。

    结构：Linear(8→64) → BatchNorm1d(64) → GELU → Linear(64→128) → BatchNorm1d(128) → L2 归一化。
    eval 模式下 BN 使用 running_mean/running_var，与官方推理路径一致。
    """

    def __init__(self, tensors: dict):
        w = tensors
        self.eps = 1e-5
        # PyTorch Linear: y = x @ W.T + b（W 存的是 [out, in]）
        self.w1 = w["w1.weight"].T          # [8, 64]
        self.b1 = w["w1.bias"]              # [64]
        self.bn1_w = w["bn1.weight"]; self.bn1_b = w["bn1.bias"]
        self.bn1_mean = w["bn1.running_mean"]; self.bn1_var = w["bn1.running_var"]
        self.w2 = w["w2.weight"].T          # [64, 128]
        self.b2 = w["w2.bias"]              # [128]
        self.bn2_w = w["bn2.weight"]; self.bn2_b = w["bn2.bias"]
        self.bn2_mean = w["bn2.running_mean"]; self.bn2_var = w["bn2.running_var"]
        # 可训练参数（官方口径 9280）：Linear 权重/偏置 + BN 仿射参数，
        # 不含 running_mean/var 等统计缓冲
        self.n_params = sum(
            int(a.size) for k, a in w.items() if k.rsplit(".", 1)[-1] in ("weight", "bias"))

    @staticmethod
    def _bn(x, mean, var, weight, bias, eps):
        return (x - mean) / np.sqrt(np.maximum(var, 0.0) + eps) * weight + bias

    def encode(self, x):
        """x: [8] 或 [B,8] → 128 维 L2 归一化嵌入。"""
        single = x.ndim == 1
        if single:
            x = x[None, :]
        h = x @ self.w1 + self.b1
        h = self._bn(h, self.bn1_mean, self.bn1_var, self.bn1_w, self.bn1_b, self.eps)
        h = _gelu(h)
        z = h @ self.w2 + self.b2
        z = self._bn(z, self.bn2_mean, self.bn2_var, self.bn2_w, self.bn2_b, self.eps)
        norm = np.linalg.norm(z, axis=-1, keepdims=True)
        z = z / np.maximum(norm, 1e-12)
        return z[0] if single else z


class CsiDlEngine:
    """深度学习感知通道（辅助层）。

    与统计管线（z-score 定位 / 融合 / 评分）并行运行：
      - 接收桥接器转发的官方 ADR-069 特征包 → 实时 128 维嵌入；
      - presence_head 输出存在概率（官方披露为单类受限头，仅辅助展示）；
      - 相邻样本余弦相似度刻画无线电环境时序稳定性。
    模型缺失 / numpy 缺失时自动降级为空（available=False），绝不影响统计主链路。
    """

    SIM_HISTORY = 32  # 保留最近 32 个相似度点（约 32 秒 @1Hz）

    def __init__(self, encoder_path: str = ENCODER_PATH, head_path: str = HEAD_PATH):
        self.available = False
        self.reason = ""
        self.encoder = None
        self.head_w = None
        self.head_b = 0.0
        self.n_params = 0
        self._nodes: dict = {}

        if not _HAS_NUMPY:
            self.reason = "numpy 未安装（pip install numpy）；深度学习通道未启用"
            log.warning(self.reason)
            return
        try:
            tensors = _load_safetensors(encoder_path)
            self.encoder = CsiEmbedEncoder(tensors)
            self.n_params = self.encoder.n_params
            with open(head_path, "r", encoding="utf-8") as f:
                head = json.load(f)
            self.head_w = np.asarray(head["weights"], dtype=np.float32)
            self.head_b = float(head["bias"])
            assert self.head_w.shape == (128,), "presence-head 权重形状异常"
            self.available = True
            log.info(
                "深度学习通道已启用：csi-embed-v2（%d 参数，官方 82.3%% 时间三元组准确率）"
                " + presence-head", self.n_params)
        except FileNotFoundError as e:
            self.reason = f"模型文件缺失：{e.filename}"
            log.warning(self.reason)
        except Exception as e:  # 模型损坏等——降级，不阻塞主链路
            self.reason = f"模型加载失败：{e}"
            log.warning(self.reason)

    # ------------------------------------------------------------------ #
    def handle_features(self, node_id: str, features) -> None:
        """数据源回调：处理一条官方 8 维特征帧（同步，成本 <0.1ms）。"""
        if not self.available:
            return
        try:
            x = np.asarray(list(features), dtype=np.float32)
        except Exception:
            return
        if x.shape != (8,) or not np.all(np.isfinite(x)):
            return

        z = self.encoder.encode(x)
        logit = float(np.dot(z, self.head_w)) + self.head_b
        prob = 1.0 / (1.0 + math.exp(-logit))

        st = self._nodes.get(node_id)
        if st is None:
            st = {
                "z": None, "prob": 0.0, "sim": None,
                "sim_history": deque(maxlen=self.SIM_HISTORY),
                "last_ts": 0.0, "feat_seen": 0,
            }
            self._nodes[node_id] = st
        sim = None
        if st["z"] is not None:
            sim = float(np.dot(st["z"], z))  # 均 L2 归一化，点积即余弦相似度
        st["z"] = z
        st["prob"] = prob
        st["sim"] = sim
        if sim is not None:
            st["sim_history"].append(sim)
        st["last_ts"] = time.time()
        st["feat_seen"] += 1

    # ------------------------------------------------------------------ #
    def snapshot(self) -> dict:
        """并入 /api/state 快照的深度学习通道状态。"""
        if not self.available:
            return {"available": False, "reason": self.reason, "nodes": {}}
        now = time.time()
        nodes = {}
        for nid, st in self._nodes.items():
            nodes[nid] = {
                # 官方存在检测头输出（公开声明为单类受限头，仅辅助参考）
                "presence_prob": round(st["prob"], 3),
                # 相邻特征帧嵌入余弦相似度：环境时序一致性
                "temporal_sim": None if st["sim"] is None else round(st["sim"], 3),
                "sim_history": [round(s, 3) for s in st["sim_history"]],
                "active": now - st["last_ts"] < 5.0,
                "frame_count": int(st["feat_seen"]),
            }
        return {
            "available": True,
            "model": "csi-embed-v2",
            "params": self.n_params,
            "emb_dim": 128,
            "nodes": nodes,
        }