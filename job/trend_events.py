"""Weekly trend for the public page, computed from confirmed port-visit and loitering events.

A port visit that is still open carries a provisional end time in the source, so the daily snapshot can
show a ship as departed while it is still in port. Here a departure counts only when a later event of the
same ship confirms it. Every 7-day value uses only what was known at the end of those 7 days, so recent and
past weeks are on the same basis.

  python3 job/trend_events.py <events.json> <first day> <last day> <out.json>   rebuild the history file (data/trend_base.json)
"""
import collections, datetime as dt, json, os, sys, time
import trend

BACK, NW = 120, 7                      # days of events used for one 7-day value; weeks shown
D = dt.date.fromisoformat
F = lambda s: dt.datetime.strptime(s[:16], '%Y-%m-%dT%H:%M')
KEYS = ('departures_per_day', 'at_sea', 'long_at_sea', 'anomaly_ships', 'concern', 'near24')
_zone = {}


def zone(la, lo):
    import daily
    k = (la, lo)
    if k not in _zone: _zone[k] = daily.zone(la, lo)
    return _zone[k]


def fetch(base, start, end, workers=6, size=20, budget=75):
    """Events per ship: hull -> [(kind, start, end, lat, lon)], many vessels per request. Raises when any request failed or
    the time budget is over (a partial set would look like a decrease)."""
    import daily
    from concurrent.futures import ThreadPoolExecutor
    DS = {'port': 'public-global-port-visits-events:latest', 'loiter': 'public-global-loitering-events:latest'}; t0 = time.time()
    own = {v: h for h, s in base['ships'].items() for v in s['vids']}; V = sorted(own); J = [(k, V[i:i + size]) for k in DS for i in range(0, len(V), size)]

    def one(j):
        k, vs = j; out = []; off = 0; q = {'datasets[0]': DS[k], 'start-date': start, 'end-date': end, 'limit': 500}; q.update({f'vessels[{i}]': v for i, v in enumerate(vs)})
        while True:
            if time.time() - t0 > budget: raise TimeoutError('time budget over')
            r = daily.get('/events', dict(q, offset=off)); out += r['entries']
            if r.get('nextOffset') is None or not r['entries']: return k, out
            off = r['nextOffset']
    out = {}
    with ThreadPoolExecutor(workers) as ex:
        for k, L in ex.map(one, J):
            for e in L:
                h = own.get(e['vessel']['id'])
                if h is None: raise ValueError('event of an unknown vessel')
                p = (e['port_visit'].get('startAnchorage') or {}) if k == 'port' else e['position']
                out[e['id']] = [h, k, e['start'][:16], e['end'][:16], p.get('lat'), p.get('lon')]
    return group(out.values())


def group(rows):
    B = collections.defaultdict(list)
    for h, k, s, e, la, lo, *_ in rows: B[h].append((k, s, e, la, lo))
    return {h: sorted(L, key=lambda x: x[1]) for h, L in B.items()}


def voyages(L, cut):
    """Confirmed departures up to `cut`: [(left port, next port visit or None, loitering events)]. Port calls less than 6 h apart are one call."""
    M = []; Q = [x for x in L if x[0] == 'loiter']
    for k, s, e, *_ in L:
        if k != 'port': continue
        if M and (F(s) - F(M[-1][1])).total_seconds() < 6 * 3600: M[-1][1] = max(M[-1][1], e)
        else: M.append([s, e])
    R = []
    for i, (s, e) in enumerate(M):
        nx = M[i + 1][0] if i + 1 < len(M) else None; V = [x for x in Q if x[1] >= e and (nx is None or x[1] < nx)]
        if nx or V: R.append((e, nx, V))
    return R


def week(B, end, base):
    """The 7 days ending on `end` (UTC), using only events known at that moment."""
    cut = end + 'T23:59'; b = D(end); K = [(b - dt.timedelta(6 - i)).isoformat() for i in range(7)]; lo_ = (b - dt.timedelta(BACK)).isoformat()
    dep = collections.defaultdict(list); sea = collections.Counter(); lng = collections.Counter(); ar = {}; n24 = set(); an = {}; homes = collections.defaultdict(list); P = {}
    me = lambda h: P.setdefault(h, [0, 0, 0, 0, collections.Counter()])      # per ship, for trend_detail.py
    put = lambda k, h: an.setdefault(k, set()).add(h)
    for h, L0 in B.items():
        L = [(k, s, min(e, cut), la, lo) for k, s, e, la, lo in L0 if s <= cut and e >= lo_]
        if not L: continue
        bs = base['ships'].get(h) or {}
        for k, s, e, la, lo in L:
            if k != 'loiter' or s[:10] < K[0]: continue
            z = zone(la, lo); r = trend.region(la, lo, z); me(h)[4][z] += 1
            if r: ar.setdefault(r, set()).add(h)
            if z == trend.Z24: n24.add(h)
            if (bs.get('nloi') or 0) >= 15 and z != '其他' and (bs.get('zshare') or {}).get(z, 0) < .03: put('少見海域', h)
            hc = bs.get('hc')
            if hc and hc[0] is not None and bs.get('p95'):
                import daily
                if daily.km(la, lo, hc[0], hc[1]) > max(150, bs['p95'] * 1.15): put('異常遠航', h)
        for e, nx, V in voyages(L, cut):
            if e[:10] >= K[0]:
                dep[e[:10]].append(h); me(h)[0] += 1; homes[bs.get('home') or ''].append((F(e), h)); H = bs.get('dep_hours'); hh = (F(e) + dt.timedelta(hours=8)).hour
                if (bs.get('nvoy') or 0) >= 20 and H and not ({hh, (hh + 1) % 24, (hh - 1) % 24} & set(H)): put('出港時段異常', h)
            for k in K:
                t = k + 'T23:59'
                if k < e[:10] or (nx and nx < t): continue
                last = max([min(x[2], t) for x in V if x[1] <= t] + [e])
                if (F(t) - F(last)).total_seconds() > 7 * 86400: continue          # no signal for a week: not counted as at sea
                sea[k] += 1; me(h)[1] += 1
                if (D(k) - D(e[:10])).days >= 7: lng[k] += 1; me(h)[2] += 1
    for home, L in homes.items():
        L.sort()
        for t0, _ in L:
            g = {h for t, h in L if 0 <= (t - t0).total_seconds() <= 3 * 3600}
            if home and len(g) >= 3:
                for h in g: put('群體出港', h)
    import trend_detail
    for k, v in an.items():
        for h in v: me(h)[3] |= trend_detail.BITS[k]
    P = {h: v[:4] + [v[4].most_common(1)[0][0] if v[4] else ''] for h, v in P.items()}
    n = sum(map(len, dep.values())); con = {h for r, v in ar.items() if r in trend.CONCERN for h in v}
    return dict(start=K[0], end=end, days=7, departures=n, departures_per_day=trend._n(n / 7), at_sea=trend._n(sum(sea.values()) / 7), long_at_sea=trend._n(sum(lng.values()) / 7),
                anomaly_ships=len(set().union(*an.values())) if an else 0, anomalies={k: sorted(v) for k, v in sorted(an.items())}, areas={r: sorted(ar[r]) for r in trend.CONCERN + (trend.SK,) if r in ar},
                concern=sorted(con), near24=sorted(n24), partial=False, partial_items=[], note='', _ships=P)


def row(w): return [len(w[k]) if isinstance(w[k], list) else w[k] for k in KEYS]


def refs(hist, end):
    """Previous calendar quarter (mean of every 7-day value ending in it) and last year's 7-day values ending within a week of the same date (one week alone varies too much)."""
    e = D(end); q = (e.month - 1) // 3; y = e.year
    q, y = (3, y - 1) if q == 0 else (q - 1, y); a = dt.date(y, q * 3 + 1, 1); b = (dt.date(y + (q == 3), (q * 3 + 3) % 12 + 1, 1) - dt.timedelta(1)).isoformat(); a = (a + dt.timedelta(6)).isoformat(); R = {}
    L = [v for k, v in hist.items() if a <= k <= b]
    if len(L) >= 80: R['quarter'] = dict(label=f'上一季（{y} 年第 {q + 1} 季）', short='上一季', values={k: trend._n(sum(v[i] for v in L) / len(L)) for i, k in enumerate(KEYS)})
    try: p = e.replace(year=e.year - 1)
    except ValueError: p = dt.date(e.year - 1, 2, 28)
    L = [hist[k] for k in ((p + dt.timedelta(i)).isoformat() for i in range(-7, 8)) if k in hist]; s, x = p - dt.timedelta(13), p + dt.timedelta(7)
    if len(L) == 15: R['year'] = dict(label=f'去年同期（{s:%Y/%m/%d} 至 {x:%Y/%m/%d}）', short='去年同期', values={k: trend._n(sum(v[i] for v in L) / 15) for i, k in enumerate(KEYS)})
    return R


def update(repo, end, old=None, found=None):
    """Trend for latest.json, the 7-day values of days after the history file, the confirmed departures (departures.py) and 重點發現 (findings.py)."""
    import departures, findings
    J = lambda *p: json.load(open(os.path.join(repo, *p), encoding='utf-8'))
    base = J('job', 'baseline.json'); hist = J('data', 'trend_base.json')['values']; add = dict(old or {}); e = D(end)
    last = max(hist); miss = [k for k in ((e - dt.timedelta(i)).isoformat() for i in range(max(0, (e - D(last)).days))) if k not in add]
    import trend_detail
    SF = J('data', 'trend_ships.json'); WN = trend_detail.windows(end); need = [k for k in WN['quarter'] if k not in SF['days']]
    first = min([e - dt.timedelta(7 * NW)] + [D(k) for k in miss + need])
    B = fetch(base, (first - dt.timedelta(BACK)).isoformat(), (e + dt.timedelta(2)).isoformat())
    if len(B) < 200: raise ValueError(f'only {len(B)} ships have events')
    W = [week(B, (e - dt.timedelta(7 * i)).isoformat(), base) for i in range(NW - 1, -1, -1)]
    for i in range((e - D(last)).days):                      # days not in the history file yet
        k = (e - dt.timedelta(i)).isoformat()
        if k not in add or i < 14: add[k] = row(week(B, k, base))
    now = W[-1]['_ships']
    for w in W: w.pop('_ships')
    H = dict(hist, **add); v = trend.report(W, refs(H, end))
    try:                                                     # which ships account for the changes
        un = lambda d: {h: x[:4] + [SF['zones'][x[4]] if x[4] >= 0 else ''] for h, x in SF['days'][d].items()}
        ref = {k: [un(d) if d in SF['days'] else week(B, d, base)['_ships'] for d in L] for k, L in WN.items() if k == 'quarter' or all(d in SF['days'] for d in L)}
        idle = {h: (e - max(D(x[2][:10]) for x in L if x[0] == 'loiter')).days for h, L in B.items() if any(x[0] == 'loiter' for x in L)}
        v['detail'] = trend_detail.detail(v['compare'], now, ref, base['ships'], H, end, SF['seen'], idle)
    except Exception as x: print('trend detail skipped:', str(x)[:200])
    try: found = findings.build(B, end, J('data', 'findings_base.json'), base['ships'], v, found)
    except Exception as x: print('findings not updated, previous ones kept:', str(x)[:200])
    return v, add, departures.rows(B, end), found


if __name__ == '__main__':
    ev, a, b, out = sys.argv[1:5]; here = os.path.dirname(os.path.abspath(__file__)); base = json.load(open(os.path.join(here, 'baseline.json'), encoding='utf-8'))
    B = group(json.load(open(ev)).values()); V = {}; d = D(a); Z = []; P = {}; dump = lambda o, f: json.dump(o, open(f, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    while d <= D(b):
        k = d.isoformat(); w = week(B, k, base); V[k] = row(w); P[k] = {}
        for h, x in w['_ships'].items():
            if x[4] and x[4] not in Z: Z.append(x[4])
            P[k][h] = x[:4] + [Z.index(x[4]) if x[4] else -1]
        d += dt.timedelta(1)
    def months(s, e):
        y, m = int(s[:4]), int(s[5:7])
        while f'{y}-{m:02d}' <= e[:7]: yield f'{y}-{m:02d}'; y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    seen = {h: sorted({m for x in L for m in months(x[1], x[2])}) for h, L in B.items()}
    dump(dict(note='7-day values ending on each day (UTC)', keys=KEYS, values=V), out); dump(dict(note='per-ship 7-day values, see job/trend_detail.py', zones=Z, seen=seen, days=P), os.path.join(os.path.dirname(out), 'trend_ships.json')); print(len(V), 'days')
