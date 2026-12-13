"""抓取 Nano 桥接器原始报文，打印关键字段，用于诊断2人静止场景下各证据通道的实际值。"""
import asyncio
import json
import websockets

URL = "ws://192.168.58.165:8765"
ID_MAP = {"1": "n1", "2": "n2", "5": "ext1", "6": "ext2"}


async def main():
    print(f"[DUMP] connecting {URL} ...", flush=True)
    async with websockets.connect(URL, ping_interval=None) as ws:
        print("[DUMP] connected, 15s sample ...", flush=True)
        seen = {}
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if msg.get("type") != "vitals":
                continue
            nid = ID_MAP.get(str(msg.get("node_id")), str(msg.get("node_id")))
            seen[nid] = {
                "br": msg.get("breathing_bpm", 0),
                "hr": msg.get("heart_rate_bpm", 0),
                "br_c": msg.get("breathing_confidence", 0),
                "hr_c": msg.get("heartbeat_confidence", 0),
                "sig_q": msg.get("signal_quality", 0),
                "ps": msg.get("presence_score", 0),
                "me": msg.get("motion_energy", 0),
                "prs": msg.get("presence", 0),
                "persons": msg.get("persons", 0),
            }
            if len(seen) == 4:
                break

    print("\n=== 真机原始字段（请人工核对当前真值） ===")
    for nid in ["n1", "n2", "ext1", "ext2"]:
        v = seen.get(nid, {})
        print(f"{nid}: br={v.get('br')} hr={v.get('hr')} br_c={v.get('br_c')} "
              f"hr_c={v.get('hr_c')} sig_q={v.get('sig_q')} ps={v.get('ps')} "
              f"me={v.get('me')} presence={v.get('prs')} persons={v.get('persons')}")


asyncio.run(asyncio.wait_for(main(), timeout=20))
