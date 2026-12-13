"""连续 12 秒抓取原始报文，统计每节点 me/ps 的 min/P50/max，用于调阈值。"""
import asyncio
import json
import statistics
import websockets

URL = "ws://192.168.58.165:8765"
ID_MAP = {"1": "n1", "2": "n2", "5": "ext1", "6": "ext2"}


async def main():
    print(f"[DUMP] connecting {URL} ...", flush=True)
    async with websockets.connect(URL, ping_interval=None) as ws:
        print("[DUMP] connected, 12s sampling ...", flush=True)
        # 每节点收集 me/ps 序列
        series: dict[str, list[tuple[float, float]]] = {
            nid: [] for nid in ["n1", "n2", "ext1", "ext2"]
        }
        start = asyncio.get_event_loop().time()
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if msg.get("type") != "vitals":
                continue
            nid = ID_MAP.get(str(msg.get("node_id")))
            if not nid:
                continue
            me = float(msg.get("motion_energy", 0) or 0)
            ps = min(max(float(msg.get("presence_score", 0) or 0), 0.0), 1.0)
            series[nid].append((me, ps))
            if asyncio.get_event_loop().time() - start > 12:
                break

    print("\n=== 12秒连续采样统计 ===")
    print(f"{'节点':<6}{'样本数':<8}{'me_min':<8}{'me_P50':<8}{'me_max':<10}"
          f"{'ps_min':<8}{'ps_P50':<8}{'ps_max':<8}")
    for nid in ["n1", "n2", "ext1", "ext2"]:
        data = series[nid]
        if not data:
            print(f"{nid:<6}{'-':<8}")
            continue
        mes = [d[0] for d in data]
        pss = [d[1] for d in data]
        print(f"{nid:<6}{len(data):<8}"
              f"{min(mes):<8.2f}{statistics.median(mes):<8.2f}{max(mes):<10.2f}"
              f"{min(pss):<8.3f}{statistics.median(pss):<8.3f}{max(pss):<8.3f}")


asyncio.run(asyncio.wait_for(main(), timeout=20))
