"""Which ships, units and areas account for a change in the weekly trend, and the likely reasons (rules only).

data/trend_ships.json: {"zones": [...], "seen": {hull: [months with any record]}, "days": {end: {hull: [departures, days at sea,
days at sea for 7+ days, anomaly bits, zone index]}}} - the per-ship part of every 7-day value."""
import collections, datetime as dt, json

D = dt.date.fromisoformat
BITS = {'少見海域': 1, '異常遠航': 2, '出港時段異常': 4, '群體出港': 8}
SAY = {'少見海域': '低頻海域', '異常遠航': '超出歷史活動範圍', '出港時段異常': '非常用出港時段', '群體出港': '群體出港'}
NAME = dict(departures_per_day='出航數量', at_sea='出海規模', long_at_sea='出航天數', anomaly_ships='異常活動')
COL = dict(departures_per_day=0, at_sea=1, long_at_sea=2)
MIN = dict(departures_per_day=.7, at_sea=2, long_at_sea=2)      # per ship and week: smaller differences are not listed
UP, DOWN = '增加', '減少'
_n = lambda v: int(v) if v == int(v) else v
r1 = lambda v: _n(round(v, 1))


def windows(end):
    """The days whose 7-day values make up each reference (the same days as trend_events.refs)."""
    e = D(end); q = (e.month - 1) // 3; y = e.year; q, y = (3, y - 1) if q == 0 else (q - 1, y)
    a = dt.date(y, q * 3 + 1, 1); b = dt.date(y + (q == 3), (q * 3 + 3) % 12 + 1, 1) - dt.timedelta(1); a += dt.timedelta(6)
    try: p = e.replace(year=e.year - 1)
    except ValueError: p = dt.date(e.year - 1, 2, 28)
    L = lambda a, b: [(a + dt.timedelta(i)).isoformat() for i in range((b - a).days + 1)]
    return dict(quarter=L(a, b), year=L(p - dt.timedelta(7), p + dt.timedelta(7)))


def mean(P):
    """Per-ship mean of several 7-day values: hull -> [dep, sea, long, {kind: share}, Counter(zone)]"""
    n = len(P); O = {}
    for p in P:
        for h, (a, b, c, m, z) in p.items():
            o = O.setdefault(h, [0, 0, 0, collections.Counter(), collections.Counter()])
            o[0] += a / n; o[1] += b / n; o[2] += c / n
            for k, x in BITS.items():
                if m & x: o[3][k] += 1 / n
            if z: o[4][z] += 1
    return O


def by_zone(H, O, more=14):
    """「黃岩島 3301、3302；黃海/渤海 6308」, most ships first"""
    left = max(0, len(H) - more); z = lambda h: O[h][4].most_common(1)[0][0] if h in O and O[h][4] else '海域不明'
    def grp(X):
        G = collections.OrderedDict()
        for h in X: G.setdefault(z(h), []).append(h)
        return sorted(G.items(), key=lambda g: (g[0] == '海域不明', -len(g[1])))
    L = grp(H[:more])
    return '；'.join(f"{z.replace('列嶼', '')} {'、'.join(v)}" for z, v in L) + (f'；另有 {left} 艘' if left else ''), grp(H)      # counts use every ship, not only the listed ones


def detail(compare, now, ref, ships, hist, end, seen, idle):
    """now: per-ship values of the last 7 days; ref: {quarter|year: [per-ship values, ...]}; idle: hull -> days since the last sea record."""
    N = mean([now]); out = []; W = windows(end)
    ch = {(k, r['key']): (r['value'], compare[k]['now'], r['change']) for k in NAME for r in compare[k]['refs']}
    ju = lambda h: (ships.get(h) or {}).get('ju') or '單位不明'
    for k in NAME:
        for r in compare[k]['refs']:
            if r['key'] not in ref or r['change'] not in (UP, DOWN): continue
            R = mean(ref[r['key']]); up = r['change'] == UP; rows = []; why = []; A = sorted(set(N) | set(R)); zero = [0, 0, 0, {}, {}]
            if k in COL:
                c = COL[k]; dv = {h: N.get(h, zero)[c] - R.get(h, zero)[c] for h in A}; sg = 1 if up else -1; J = collections.defaultdict(lambda: [0, 0])
                for h in A: J[ju(h)][0] += R.get(h, zero)[c] / 7; J[ju(h)][1] += N.get(h, zero)[c] / 7
                T = [(j, a, b) for j, (a, b) in sorted(J.items(), key=lambda x: -sg * (x[1][1] - x[1][0])) if sg * (b - a) >= .3][:4]
                if T: rows.append(['單位', '、'.join(f'{j}（{r1(a)} → {r1(b)}）' for j, a, b in T)])
                H = sorted((h for h in A if sg * dv[h] >= MIN[k]), key=lambda h: (-sg * dv[h], h)); txt, G = by_zone(H, N if up else R)
                if H: rows.append(['增加的船與目前海域' if up else '減少的船與原本海域', txt])
                known = [g for g in G if g[0] != '海域不明']
                if not up:
                    Z = [h for h in H if not N.get(h, zero)[1] and not N.get(h, zero)[4]]; z = len(Z); t = sum(1 for h in Z if idle.get(h, 999) > 14)
                    if z: why.append(f'減少的 {len(H)} 艘中，{z} 艘近 7 天沒有海上紀錄' + (f'（{t} 艘已超過 14 天）' if t else '') + '，可能在港整備、輪替，或關閉 AIS')
            else:
                K = [(x, sum(v[3].get(x, 0) for v in R.values()), sum(1 for v in N.values() if v[3].get(x))) for x in BITS]; sg = 1 if up else -1
                K = sorted((x for x in K if sg * (x[2] - x[1]) >= 1), key=lambda x: -sg * (x[2] - x[1]))
                if K: rows.append(['種類', '、'.join(f'{SAY[x]}（{r1(a)} → {b} 艘）' for x, a, b in K)])
                for x, a, b in K:
                    H = [h for h in sorted(N) if N[h][3].get(x)]
                    if up and H: rows.append([SAY[x] + '的船與目前海域', by_zone(H, N)[0]])
                known = []
                dp = ch.get(('departures_per_day', r['key']))
                if dp and dp[2] == r['change'] and any(x[0] in ('出港時段異常', '群體出港') for x in K): why.append(f"出航數量同時{r['change']}（{dp[0]} → {dp[1]}），出港類異常隨之{r['change']}")
            sea = ch.get(('at_sea', r['key']))
            if k == 'departures_per_day' and sea and up and sea[2] not in (UP, DOWN): why.append(f'在海上的艘數相近（{sea[0]} → {sea[1]}），增加的是進出港次數')
            if k == 'long_at_sea' and sea and up and sea[2] not in (UP, DOWN) and sea[0] and sea[1]: why.append(f"在海上的艘數相近，其中連續出海滿 7 天的比例由 {100 * r['value'] / sea[0]:.0f}% 變為 {100 * compare[k]['now'] / sea[1]:.0f}%")
            if known and len(known[0][1]) >= 3 and len(known[0][1]) >= .25 * len(H):
                why.append(f"{'增加' if up else '減少'}的船以{known[0][0].replace('列嶼', '')}最多（{len(known[0][1])} 艘），可能是該海域勤務{'增加' if up else '減少'}")
            if r['key'] == 'quarter' and k in COL:
                # the same step one year earlier: that quarter -> the same days last year
                prev = [d.replace(year=d.year - 1).isoformat() for d in map(D, W['quarter']) if not (d.month == 2 and d.day == 29)]; i = ('departures_per_day', 'at_sea', 'long_at_sea').index(k)
                a = [hist[d][i] for d in prev if d in hist]; b = [hist[d][i] for d in W['year'] if d in hist]
                if len(a) >= 25 and len(b) == 15:
                    a, b = sum(a) / len(a), sum(b) / 15
                    if a and (b / a >= 1.1 if up else b / a <= .9): why.append(f"去年同一段時間也{r['change']}（{r1(a)} → {r1(b)}），可能與季節有關")
            if r['key'] == 'year' and up and k in COL:
                e = D(end); M = set()
                for d in (-31, 0, 31): M.add((D(W['year'][7]) + dt.timedelta(d)).isoformat()[:7])
                x = [h for h in H if not M & set(seen.get(h) or [])]
                old = [h for h in x if any(m < min(M) for m in seen.get(h) or [])]; new = [h for h in x if h not in old]
                if old: why.append(f"{'、'.join(old)} 去年同期沒有任何紀錄，但更早有紀錄，可能當時未開啟 AIS")
                if new: why.append(f"{'、'.join(new)} 去年同期及更早都沒有紀錄，可能未開啟 AIS 或尚未服役")
            rows.append(['可能原因', '；'.join(why) + '。' if why else '資料中看不出明顯原因。'])
            out.append(dict(key=k, title=NAME[k], ref=r['key'], short=r['short'], change=r['change'], before=r['value'], now=compare[k]['now'], rows=rows))
    return out
