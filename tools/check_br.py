import asyncio, json, websockets, sys

async def main():
    async with websockets.connect('ws://192.168.58.165:8765', ping_interval=None) as ws:
        seen = {}
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except:
                continue
            if msg.get('type') != 'vitals':
                continue
            nid = str(msg.get('node_id'))
            seen[nid] = {
                'br': msg.get('breathing_bpm', 0),
                'br_c': msg.get('breathing_confidence', 0),
                'hr': msg.get('heart_rate_bpm', 0),
                'hr_c': msg.get('heartbeat_confidence', 0),
                'ps': msg.get('presence_score', 0),
                'me': msg.get('motion_energy', 0),
            }
            if len(seen) >= 4:
                break
    print('空房原始字段:')
    for k in sorted(seen.keys(), key=lambda x: int(x) if x.isdigit() else 99):
        v = seen[k]
        print(f'  node{k}: br={v["br"]} br_c={v["br_c"]} hr={v["hr"]} hr_c={v["hr_c"]} ps={v["ps"]} me={v["me"]}')

asyncio.run(asyncio.wait_for(main(), timeout=15))
