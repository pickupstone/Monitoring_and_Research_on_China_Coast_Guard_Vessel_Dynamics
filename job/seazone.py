"""海域態勢：把每艘出海中的海警船歸到一個區塊，統計各區船數、告警、駛入非預測海域、去向不明。

區塊（每艘船只算一區，依序判斷）：
  1. 六大偵巡區（北部、東北、東南、西南、峽南、峽北）；澎湖在峽南內，另記 sub='澎湖'
  2. 偵巡區外：釣魚台、金門、馬祖、澎湖、東沙、南沙
  3. 海峽中線以西：中線以西、北緯 22.5～27 度、東經 116.5～121.5 度的海峽水域
  4. 其他：細分用原本的預測海域（funcs.zone）
只算出海中（在港不算）。出海中超過 silent_h 小時沒有 AIS＝去向不明（算在最後出現的區塊）；
超過 7 天＝AIS 停發（不算進各區，另外列）。"""
import datetime as dt, math

PATROL = [   # (名稱, [(經度, 緯度), ...])
    ('北部偵巡區', [(123.2, 29.44), (123.46, 29.44), (123.4, 26.67), (121.45, 25.26), (120.93, 25.23), (120.72, 26.18)]),
    ('東北偵巡區', [(123.4, 26.67), (123.3, 23.49), (122.7, 22.86), (121.12, 23.44), (121.65, 24.0), (121.95, 25.0), (121.45, 25.26)]),
    ('東南偵巡區', [(122.7, 22.86), (121.1, 21.04), (120.52, 22.2), (120.85, 21.9), (121.15, 22.75), (121.12, 23.44)]),
    ('西南偵巡區', [(121.1, 21.04), (117.53, 20.98), (117.53, 21.38), (119.98, 22.68), (120.3, 22.6), (120.52, 22.2)]),
    ('峽南偵巡區', [(117.53, 21.38), (117.53, 23.06), (119.0, 24.28), (119.98, 23.87), (120.1, 23.0), (119.98, 22.68)]),
    ('峽北偵巡區', [(119.0, 24.28), (119.82, 24.91), (120.72, 26.18), (120.93, 25.23), (120.9, 24.85), (120.5, 24.25), (119.98, 23.87)]),
]
KEY = ['釣魚台', '金門', '馬祖', '澎湖', '東沙', '南沙']
WEST = '海峽中線以西'
OTHER = '其他'
GROUPS = [('六大偵巡區', [n for n, _ in PATROL]), ('偵巡區外的重點海域', KEY + [WEST]), (OTHER, [])]
DEV_KINDS = ('偏離預測區塊', '駛入非預測敏感海域')
LEVEL = {3: 'high', 2: 'medium', 1: 'low'}


def km(a, b, c, d):
    p = math.pi / 180
    x = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(x))


def pip(lo, la, poly):
    inside = False; j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]; xj, yj = poly[j]
        if (yi > la) != (yj > la) and lo < (xj - xi) * (la - yi) / (yj - yi) + xi: inside = not inside
        j = i
    return inside


def key_area(la, lo):
    if min(km(la, lo, 25.745, 123.47), km(la, lo, 25.925, 124.56)) <= 60: return '釣魚台'
    if km(la, lo, 24.44, 118.37) <= 25: return '金門'
    if km(la, lo, 26.16, 119.95) <= 30 or km(la, lo, 26.37, 120.48) <= 20: return '馬祖'
    if km(la, lo, 23.57, 119.58) <= 40: return '澎湖'
    if km(la, lo, 20.70, 116.73) <= 60: return '東沙'
    if 4 <= la <= 12.5 and 109 <= lo <= 118.5: return '南沙'
    return None


def west_of_median(la, lo):
    """海峽中線（27N 122E – 23N 118E）以西的海峽水域。"""
    return 22.5 <= la <= 27.0 and 116.5 <= lo <= 121.5 and lo < 118.0 + (la - 23.0)


def region(la, lo):
    """(區塊, 細分) — 細分：峽南內的澎湖為 '澎湖'；其他為原本的預測海域名稱。"""
    for n, poly in PATROL:
        if pip(lo, la, poly):
            return n, ('澎湖' if n == '峽南偵巡區' and km(la, lo, 23.57, 119.58) <= 40 else None)
    k = key_area(la, lo)
    if k: return k, None
    if west_of_median(la, lo): return WEST, None
    import funcs
    return OTHER, funcs.zone(la, lo)


def _t(s):
    try: return dt.datetime.strptime(str(s)[:16], '%Y-%m-%dT%H:%M')
    except (TypeError, ValueError): return None


def build(pos, alert_items, data_end=None, silent_h=6.0, stop_days=7.0, others=None):
    """pos: live positions {hull: rec}; alert_items: alerts['items']; others: 科研船／民兵船 {MMSI: rec}.
    Returns the situation summary (JSON-ready). 海警船的統計在最上層；科研船、民兵船以同樣規則另算在 others[group]。"""
    ends = [r['t'] for r in pos.values() if r.get('t')]
    now = _t(data_end) or _t(max(ends) if ends else None) or dt.datetime.utcnow()
    out = _one(pos, [a for a in alert_items or [] if not a.get('group')], now, silent_h, stop_days)
    out.update(data_end=now.strftime('%Y-%m-%dT%H:%M'), silent_hours=silent_h, stop_days=stop_days,
               patrol=[dict(name=n, polygon=[[la, lo] for lo, la in p]) for n, p in PATROL])
    O = {}
    for g in ('research', 'militia'):
        sub = {m: r for m, r in (others or {}).items() if r.get('group') == g}
        if sub: O[g] = _one(sub, [a for a in alert_items or [] if a.get('group') == g], now, silent_h, stop_days)
    out['others'] = O
    return out


def _one(pos, alert_items, now, silent_h, stop_days):
    lv = {}
    for a in alert_items or []:
        h = a.get('hull')
        if h: lv[h] = max(lv.get(h, 0), int(a.get('level') or 0))
    dev_alert = {a['hull'] for a in alert_items or [] if a.get('hull') and a.get('kind') in DEV_KINDS}
    ships = {}; stopped = []; dark = []; anom = []
    for h, r in pos.items():
        if r.get('state') != '出航' or r.get('lat') is None or not r.get('t'): continue
        t = _t(r['t']); gap = (now - t).total_seconds() / 3600 if t else 0
        reg, sub = region(r['lat'], r['lon'])
        if gap >= stop_days * 24:
            stopped.append(dict(hull=h, last=r['t'], lat=r['lat'], lon=r['lon'], region=reg, sub=sub, gap_h=round(gap, 1), dep=r.get('dep'), port=r.get('port')))
            continue
        z = r.get('zone') or ''
        dev = h in dev_alert                     # 與圖台「偏離預測」同一判斷：在低機率海域滯留，或駛入非預測的敏感海域
        s = dict(region=reg, sub=sub, level=lv.get(h, 0), dark=gap >= silent_h, anomaly=dev, gap_h=round(gap, 1))
        ships[h] = s
        if s['dark']: dark.append(dict(hull=h, last=r['t'], lat=r['lat'], lon=r['lon'], region=reg, sub=sub, gap_h=round(gap, 1), dep=r.get('dep'), port=r.get('port'),
                                       pred=(r.get('pred') or {}).get('top', [])[:3]))
        if dev: anom.append(dict(hull=h, zone=z, region=reg, sub=sub, t=r['t'], dep=r.get('dep'), port=r.get('port'), level=lv.get(h, 0),
                                 pred=(r.get('pred') or {}).get('top', [])[:3]))

    def row(name, hs, sub=False):
        L = [ships[h] for h in hs]
        return dict(name=name, sub=sub, count=len(L), high=sum(1 for s in L if s['level'] >= 3), medium=sum(1 for s in L if s['level'] == 2),
                    low=sum(1 for s in L if s['level'] == 1), anomaly=sum(1 for s in L if s['anomaly']), dark=sum(1 for s in L if s['dark']), hulls=sorted(hs))
    by = {}
    for h, s in ships.items(): by.setdefault(s['region'], []).append(h)
    groups = []
    for g, names in GROUPS:
        rows = []
        if g == OTHER:
            subs = {}
            for h in by.get(OTHER, []): subs.setdefault(ships[h]['sub'] or OTHER, []).append(h)
            for n, hs in sorted(subs.items(), key=lambda x: -len(x[1])): rows.append(row(n, hs, True))
            groups.append(dict(name=OTHER, total=row(OTHER, by.get(OTHER, [])), rows=rows))
            continue
        for n in names:
            rows.append(row(n, by.get(n, [])))
            if n == '峽南偵巡區':
                ph = [h for h in by.get(n, []) if ships[h]['sub'] == '澎湖']
                if ph: rows.append(row('其中 澎湖', ph, True))
        groups.append(dict(name=g, rows=rows))
    tot = row('合計', list(ships))
    dark.sort(key=lambda x: x['gap_h']); anom.sort(key=lambda x: (-x['level'], x['hull'])); stopped.sort(key=lambda x: x['gap_h'])
    return dict(total=tot, groups=groups, ships=ships, anomalies=anom, dark=dark, stopped=stopped,
                in_port=sum(1 for r in pos.values() if r.get('state') == '在港'))
