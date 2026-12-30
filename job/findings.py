"""重點發現, rebuilt every day for latest.json "findings".

Days are Taipei dates, like the ship and area pages. Totals since 2021-11 = data/findings_base.json (site data up to `through`) + events after it. The totals are rolled
forward in "state" once events are 60 days old, so the fetch window never has to reach back to the base file.
Statements that rest on public reports or on the yearly study are kept apart in "fixed", with their own date.

  python3 job/findings.py <index.html> <out.json>      build the base file from the site data"""
import collections, datetime as dt, json, os, sys

D = dt.date.fromisoformat
AREAS = ('釣魚台', '台灣東部海域', '海峽中線', '中線以東', '金門', '馬祖', '澎湖', '台灣西南海域', '東沙', '南沙', '黃岩島')
ITEMS = (('釣魚台', ('釣魚台',)), ('台灣東部海域', ('台灣東部海域',)), ('海峽中線與中線以東', ('海峽中線', '中線以東')), ('金門、馬祖、澎湖', ('金門', '馬祖', '澎湖')),
         ('台灣西南與東沙', ('台灣西南海域', '東沙')), ('南沙與黃岩島', ('南沙', '黃岩島')))
SETTLE = 60
TP = lambda s: (dt.datetime.strptime(s[:16], '%Y-%m-%dT%H:%M') + dt.timedelta(hours=8)).date().isoformat()


def days(B, a, b):
    """Loitering events starting on days a..b: {area: {(hull, day)}} and ships with loitering or a confirmed departure"""
    import daily, trend_events
    out = collections.defaultdict(set); act = set()
    for h, L in B.items():
        for e, nx, V in trend_events.voyages(L, None):       # by the day it was confirmed: that can be long after the departure
            if TP(e) <= b and TP(min([v[1] for v in V] + ([nx] if nx else []))) >= a: act.add(h)
        for k, s, e, la, lo in L:
            if k != 'loiter': continue
            d = TP(s)
            if not a <= d <= b: continue
            act.add(h)
            if la is not None:
                for x in daily.areas(la, lo): out[x].add((h, d))
    return out, act


def add(st, B, to):
    """The totals `st` extended to day `to`"""
    a = (D(st['through']) + dt.timedelta(1)).isoformat()
    if to < a: return st
    W, act = days(B, a, to); n = dict(through=to, active=sorted(set(st['active']) | act), fleet=dict(st['fleet']), ships={k: dict(v) for k, v in st['ships'].items()})
    for x, P in W.items():
        n['fleet'][x] = n['fleet'].get(x, 0) + len({d for _, d in P}); c = n['ships'].setdefault(x, {})
        for h, _ in P: c[h] = c.get(h, 0) + 1
    return n


def top(c, n=3): return '、'.join(f'{h}（{v} 天）' for h, v in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:n])


def build(B, end, base, ships, view, old=None):
    import trend
    e = D(end); f = lambda n: (e - dt.timedelta(n)).isoformat()
    st = old['state'] if old and (old.get('state') or {}).get('through', '') >= base['through'] and old['state']['through'] <= end else {k: base[k] for k in ('through', 'active', 'fleet', 'ships')}
    first = min(TP(x[1]) for L in B.values() for x in L if x[0] == 'loiter')
    if (D(st['through']) + dt.timedelta(1)).isoformat() < first: raise ValueError('events do not reach back to the stored totals')
    st = add(st, B, f(SETTLE)); al = add(st, B, end); W, act = days(B, f(29), end); V, _ = days(B, f(59), f(30)); items = []
    sail = {h for h, L in B.items() for x in L if x[0] == 'loiter' and f(29) <= TP(x[1]) <= end}
    items.append(dict(title='資料規模', text=f"{base['hulls']} 個海警舷號中，{len(al['active'])} 艘自 2021-11 起有出港或滯留紀錄；近 30 天有海上滯留紀錄的有 {len(sail)} 艘。"))
    for title, A in ITEMS:
        T = []; none = []
        for x in A:
            P, Q = W.get(x, set()), V.get(x, set()); n, m = len({d for _, d in P}), len({d for _, d in Q}); c = collections.Counter(h for h, _ in P); tot = al['ships'].get(x) or {}
            pre = f'{x}：' if len(A) > 1 else ''
            hist = f"2021-11 起累計 {len(tot)} 艘、{al['fleet'].get(x, 0)} 天，最常出現 {top(tot)}" if tot else ''
            if not P and not Q and not tot: none.append(x); continue
            if P:
                w = trend.way(n, m); ju = collections.Counter((ships.get(h) or {}).get('ju') or '單位不明' for h in c)
                t = f"近 30 天 {len(c)} 艘、{n} 天有紀錄，{('與' if w == trend.SAME else '比')}前 30 天（{m} 天）{'相近' if w == trend.SAME else w}；最常出現 {top(c)}；單位為{'、'.join(j for j, _ in sorted(ju.items(), key=lambda x: (-x[1], x[0]))[:3])}{'等' if len(ju) > 3 else ''}"
            else: t = f'近 30 天沒有紀錄（前 30 天 {m} 天）' if m else '近 60 天沒有紀錄'
            T.append(pre + t + '。' + (hist + '。' if hist else ''))
        if none: T.append('、'.join(none) + '：2021-11 起沒有 AIS 滯留紀錄。')
        items.append(dict(title=title, text=' '.join(T)))
    c = view['compare']['anomaly_ships']; K = [(k, len(v)) for k, v in view['weeks'][-1]['anomalies'].items() if v]
    import trend_detail
    items.append(dict(title='近期異常', text=f"近 7 天 {c['now']} 艘出現異常活動，前 4 週平均 {c['refs'][0]['value']} 艘" + ('：' + '、'.join(f'{trend_detail.SAY.get(k, k)} {n} 艘' for k, n in sorted(K, key=lambda x: -x[1])) if K else '') + '。'))
    return dict(end=end, items=items, fixed=base['fixed'], fixed_date=base['through'], state=st)


if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    s = open(sys.argv[1], encoding='utf-8').read(); X, _ = json.JSONDecoder().raw_decode(s[s.index('const DATA=') + 11:]); P = X['points']; T = '2026-11-04'       # last complete day of the site data
    W = collections.defaultdict(set)
    for p in P:
        if TP(p[4]) <= T:
            for i in p[8]: W[AREAS[i]].add((p[3], TP(p[4])))
    act = sorted(x['hull'] for x in X['ships'] if x['loiter_n'] or x['n_voy'])
    fixed = [dict(title='金門', text='公開報告顯示 2024-02 起以福建海警局 145xx／146xx 四船編組、兩方向進入，14603、14609 幾乎每次都在。'),
             dict(title='東沙', text='台灣海巡署報告 3102 曾兩度關閉 AIS 進入東沙限制水域。'),
             dict(title='科研船同行', text=f"{X['stats']['rv_with_ccg']} 艘科研／調查船曾與海警船在 30 公里內同時滯留。公開報告記錄 2026 年起出現科研船、海警船與民兵船三方同行，並由南海轉向台灣以東。"),
             dict(title='MMSI 切換', text=f"偵測到 {X['stats']['sw']} 起「舊 MMSI 消失、同地點出現新 MMSI」，以 2023-10 全面換用 41387 號段時最集中；其中 {X['stats']['sw_sea']} 起發生在海上，{X['stats']['sw_cross']} 起為不同舷號接手。")]
    json.dump(dict(through=T, hulls=X['stats']['hulls'], active=act, fleet={a: len({d for _, d in v}) for a, v in W.items()}, ships={a: dict(collections.Counter(h for h, _ in v).most_common()) for a, v in W.items()}, fixed=fixed), open(sys.argv[2], 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print(len(act), 'active;', {a['name']: (a['fleet_days'], len({d for _, d in W[a['name']]}), a['top'][0]['days'] if a['top'] else 0, max(collections.Counter(h for h, _ in W[a['name']]).values(), default=0)) for a in X['areas']})
