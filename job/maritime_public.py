"""海事公務船（海巡01、06、08、09、東海救113）的不尋常集結研判：GFW 公開停靠與滯留事件 → dict(updated, maritime, gathering)。

由 job/db_to_live.py 每次發布時呼叫，結果放進 live/latest.json 的 "maritime_live"。單獨執行：python3 job/maritime_public.py 只印出摘要，加 --json 印出全部。
評分規則見 job/gather.py。抓不到資料就丟出例外，由呼叫端沿用上一次的結果。只用 Python 標準函式庫與 curl。"""
import concurrent.futures, datetime as dt, json, os, subprocess, sys, urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gather

API = 'https://gateway.api.globalfishingwatch.org/v3/'
SHIPS = {'412379930': ('海巡01', '上海海事局'), '413294310': ('海巡06', '福建海事局'), '413393570': ('海巡08', ''), '413269590': ('海巡09', ''), '413046020': ('東海救113', '東海救助局')}
DS = {'port': 'public-global-port-visits-events:latest', 'loiter': 'public-global-loitering-events:latest'}
START = '2025-01-01'
OPEN_H = 6.0                    # 停靠結束時間離資料截止不到這個時數：可能只是資料還沒更新，視為仍在停靠，不算離港
STALE_H = 6.0
PZ = {'XIAMEN': '廈門', 'PINGTAN': '平潭', 'SHANGHAI': '上海', 'LIANJIANG': '連江', 'FUZHOU': '福州', 'SONGXIA': '松下', 'ZHANGZHOU': '漳州', 'SHENZHEN': '深圳', 'ZHUHAI': '珠海', 'SANYA': '三亞', 'GUANGZHOU': '廣州'}
TW = [(121.0,25.3),(121.55,25.3),(121.95,25.0),(121.85,24.6),(121.6,24.0),(121.4,23.2),(121.0,22.4),(120.85,21.9),(120.7,22.0),(120.6,22.4),(120.25,22.65),(120.1,23.0),(120.15,23.6),(120.35,24.2),(120.7,24.65),(121.0,25.05)]


def dist_tw(la, lo):
    """離台灣本島海岸（簡化輪廓）的公里數；在陸地內為 0。"""
    c = False
    for i in range(len(TW)):
        (x1, y1), (x2, y2) = TW[i], TW[(i + 1) % len(TW)]
        if (y1 > la) != (y2 > la) and lo < (x2 - x1) * (la - y1) / (y2 - y1) + x1: c = not c
    if c: return 0.0
    return min(gather.km(la, lo, y1 + (y2 - y1) * k / 10, x1 + (x2 - x1) * k / 10) for (x1, y1), (x2, y2) in zip(TW, TW[1:] + TW[:1]) for k in range(11))


def tpe(s): return (gather.T(s) + dt.timedelta(hours=8)).strftime('%Y-%m-%d %H:%M')


def get(path, q):
    err = ''
    for _ in range(3):
        r = subprocess.run(['curl', '-sS', '-m', '30', API + path + '?' + urllib.parse.urlencode(q)], capture_output=True, text=True)
        try:
            j = json.loads(r.stdout)
            if 'entries' in j: return j
            err = r.stdout[:120]
        except ValueError: err = (r.stderr or r.stdout)[:120]
    raise RuntimeError('GFW 沒有回應：' + err)


def events(m, end):
    """一艘船的全部停靠與滯留事件 [[開始, 結束, 類別, 緯度, 經度, 港名], …]。"""
    ids = {s['id'] for e in get('vessels/search', {'query': m, 'datasets[0]': 'public-global-vessel-identity:latest', 'limit': 20})['entries'] for s in e.get('selfReportedInfo') or [] if s.get('ssvid') == m}
    if not ids: raise RuntimeError('找不到船舶 ' + m)
    E = []
    for i in ids:
        for k, ds in DS.items():
            off = 0
            while True:
                j = get('events', {'datasets[0]': ds, 'vessels[0]': i, 'start-date': START, 'end-date': end, 'limit': 200, 'offset': off})
                for e in j['entries']: E.append([e['start'][:16], e['end'][:16], k, round(e['position']['lat'], 3), round(e['position']['lon'], 3), ((e.get('port_visit') or {}).get('startAnchorage') or {}).get('name') or ''])
                off = j.get('nextOffset')
                if off is None or not j['entries']: break
    return sorted(E)


def data_end(end):
    """公開資料目前的截止時間：全球停靠事件最晚的結束時間。"""
    a = (dt.datetime.strptime(end, '%Y-%m-%d') - dt.timedelta(days=7)).strftime('%Y-%m-%d')
    return max(e['end'][:16] for e in get('events', {'datasets[0]': DS['port'], 'start-date': a, 'end-date': end, 'limit': 5, 'offset': 0, 'sort': '-end'})['entries'])


def public(g, R, now=None):
    """集結結果加上每艘船的離開時間、目前船位與離台灣距離，供輸出。"""
    g = json.loads(json.dumps(g)); L = g.pop('left', None) or {}; txt = []
    for m in g['ships']:
        k = m.pop('key'); m.pop('stop', None); m['mmsi'] = k; m['departed'] = (L.get('times') or {}).get(k) or m.get('departed'); r = R.get(k) or {}
        if r: m['now'] = dict(t=r['t'], lat=r['lat'], lon=r['lon'], state=r['state'], dist_tw_nm=r['dist_tw_nm'])
        m['approaching'] = False
        if m['departed'] and r and r['t'] > m['departed'] and r['state'] == '航行':
            if now and (now - gather.T(r['t'])).total_seconds() > STALE_H * 3600:
                txt.append(f"{m['name']} 最後船位（{tpe(r['t'])} 台北）距台灣本島海岸約 {r['dist_tw_nm']:.0f} 浬，之後沒有新船位"); continue
            d0 = dist_tw(m['lat'], m['lon']); d1 = dist_tw(r['lat'], r['lon']); q = r.get('prev')
            m['approaching'] = gather.approach(d0, d1, dist_tw(q[1], q[2]) if q and q[0] >= m['departed'] else None)
            if m['approaching']: txt.append(f"{m['name']} 朝台灣方向接近，{tpe(r['t'])}（台北）的船位距台灣本島海岸約 {d1 / 1.852:.0f} 浬（出港處 {d0 / 1.852:.0f} 浬）")
    for m in g.get('gone') or []: m['mmsi'] = m.pop('key')
    g['departed_at'] = L.get('at'); g['departed_n'] = len(L.get('keys') or []); g['toward_taiwan'] = txt
    return g


def evaluate(stops, R, now, hist, pz=None):
    """(目前的集結, 更新後的歷史)；hist：先前算好的歷史（本函式的輸出格式）。"""
    if len(stops) < 2: return [], hist
    cur, H = gather.Gather(stops, pz).evaluate(now, hist); return [public(g, R, now) for g in cur], [public(h, {}) if 'left' in h else h for h in H]


def assess(EV, asof, pz=None):
    """EV：{MMSI: 事件}；asof：資料截止（UTC）。"""
    R, S = {}, {}; pz = pz or (lambda p: PZ.get(p, p)); now = gather.T(asof)
    for m, E in EV.items():
        E = [e for e in E if e[0] <= asof]; P = [e for e in E if e[2] == 'port']
        if not P: continue
        last = max(E, key=lambda e: e[1]); p = P[-1]; opn = last is p and (now - gather.T(p[1])).total_seconds() <= OPEN_H * 3600; nm, un = SHIPS[m]
        S[m] = dict(name=nm, unit=un, open=opn, stops=[[e[0], e[1], e[3], e[4], e[5]] for e in P])
        R[m] = dict(mmsi=m, name=nm, unit=un, t=min(last[1], asof), lat=last[3], lon=last[4], state='停靠' if opn else '航行', port=gather.port_label(p[5], p[3], p[4], pz),
                    arrived=p[0] if opn else None, departed=None if opn else p[1], dist_tw_nm=round(dist_tw(last[3], last[4]) / 1.852, 1))
    hist = [public(h, {}) for h in gather.Gather(S, pz).history(t1=now)] if len(S) > 1 else []
    cur, hist = evaluate(S, R, now, hist, pz)
    return R, dict(asof=asof, note=gather.NOTE, thresholds=dict(high=gather.HIGH, medium=gather.WATCH, settle_hours=gather.SETTLE_H), current=cur, history=hist, notices=[])


def port_names():
    try: Z = dict(PZ, **(json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'baseline.json'), encoding='utf-8'))['pred'].get('pz') or {}))
    except Exception: Z = PZ
    return lambda p: Z.get(p, p)


def run(pz=None):
    pz = pz or port_names()
    now = dt.datetime.now(dt.timezone.utc); end = (now + dt.timedelta(days=1)).strftime('%Y-%m-%d')
    with concurrent.futures.ThreadPoolExecutor(6) as ex:
        fe = ex.submit(data_end, end); fs = {m: ex.submit(events, m, end) for m in SHIPS}
        asof = min(fe.result(), now.strftime('%Y-%m-%dT%H:%M')); EV = {m: f.result() for m, f in fs.items()}
    R, G = assess(EV, asof, pz)
    return dict(updated=now.strftime('%Y-%m-%dT%H:%M'), maritime=R, gathering=G)


if __name__ == '__main__':
    r = run()
    if '--json' in sys.argv: print(json.dumps(r, ensure_ascii=False)); sys.exit()
    g = r['gathering']; print('資料至', g['asof'], '船', len(r['maritime']), '歷史', len(g['history']))
    for c in g['current']: print(c['level_text'], c['score'], c['place'], c['state_text'], c['departed_at'], [m['name'] for m in c['ships']])
