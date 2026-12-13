import urllib.request, json, time

for i in range(3):
    r = json.load(urllib.request.urlopen('http://localhost:8000/api/state', timeout=5))
    loc = r.get('localization', {})
    print(f'--- sample {i+1} ---')
    print('count=', loc.get('count'), 'reliable=', loc.get('reliable'))
    print('persons=', loc.get('persons'))
    print('zone_probs=', loc.get('zone_probs'))
    nd = loc.get('node_debug', {})
    for k, v in nd.items():
        me = v.get('me30', 0)
        ps = v.get('ps30', 0)
        ev = v.get('evidence', 0)
        print(f'  {k} me30={me:.2f} ps30={ps:.2f} evidence={ev:.2f}')
    if i < 2:
        time.sleep(1)
