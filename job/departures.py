"""Departure alerts (群體出港, 出港時段異常) from confirmed departures only.

The daily alert program takes the end of the last port visit as the departure, but for a ship still in port that
end is provisional. Here a departure counts once a later event of the same ship confirms it. Rows are kept in
latest.json "departures" and every published alert day is rebuilt from them, as known at that day's data_end.
Row: [hull, departure, confirmed at, next port visit or null] (UTC)."""
import collections, datetime as dt, re

KINDS = ('群體出港', '出港時段異常')
HOURS, KEEP = 72, 45                    # about 90% of departures are confirmed within 72 h; days of rows kept (30 alert days are published)
F = lambda s: dt.datetime.strptime(s[:16].replace(' ', 'T'), '%Y-%m-%dT%H:%M')


def rows(B, end):
    import trend_events
    a = (dt.date.fromisoformat(end) - dt.timedelta(KEEP)).isoformat(); R = []
    for h, L in B.items():
        for e, nx, V in trend_events.voyages(L, None):
            c = min([v[1] for v in V] + ([nx] if nx else []))
            if a <= e[:10] <= end and c[:10] <= end: R.append([h, e, c, nx if nx and nx[:10] <= end else None])
    return dict(end=end, start=a, rows=sorted(R, key=lambda r: (r[1], r[0])))


def covers(D, cut): return bool(D) and D['end'] >= cut[:10] and (F(cut) - dt.timedelta(hours=HOURS)).date().isoformat() >= D['start']


def known(D, cut): return [r for r in D['rows'] if r[1] <= cut and r[2] <= cut and (F(cut) - F(r[1])).total_seconds() <= HOURS * 3600]


def from_rows(D, cut, ships):
    out = []; H = collections.defaultdict(list)
    def add(h, level, kind, text, t):
        s = ships.get(h) or {}
        out.append(dict(hull=h, name=s.get('name') or '', ju=s.get('ju') or '', level=level, kind=kind, text=text, lat=None, lon=None, t=t))
    for h, e, c, back in known(D, cut):
        s = ships.get(h) or {}; hh = (F(e) + dt.timedelta(hours=8)).hour; U = s.get('dep_hours')
        if s.get('home'): H[s['home']].append((e, h))
        if (s.get('nvoy') or 0) >= 20 and U and not ({hh, (hh + 1) % 24, (hh - 1) % 24} & set(U)):
            add(h, 1, '出港時段異常', f'{e} UTC 出港（台北 {hh} 時），過去很少在這個時段前後出港', e)
    for home, L in H.items():
        L.sort(); done = []
        for t0, _ in L:
            g = {h: t for t, h in reversed(L) if 0 <= (F(t) - F(t0)).total_seconds() <= 3 * 3600}
            if len(g) < 3 or any(set(g) <= x for x in done): continue
            done.append(set(g)); n = sorted(g, key=lambda h: (g[h], h))
            for h in n: add(h, 2, '群體出港', f"{t0} UTC 起 3 小時內，{home} 有 {len(n)} 艘同時出港：{'、'.join(n)}", t0)
    return out


def from_positions(items, P, cut):
    """No confirmed rows for this day yet: keep only ships that have a sea position after leaving port."""
    ok = lambda h: (P.get(h) or {}).get('state') == '出航' and bool((P.get(h) or {}).get('trk'))
    out = []
    for x in items:
        if x['kind'] not in KINDS or not ok(x['hull']) or not x.get('t') or (F(cut) - F(x['t'])).total_seconds() > HOURS * 3600: continue
        if x['kind'] == '群體出港':
            m = re.match(r'(.+ 有 )\d+( 艘同時出港：)(.+)$', x.get('text') or ''); g = [h for h in m[3].split('、') if ok(h)] if m else []
            if len(g) < 3: continue
            x = dict(x, text=f"{m[1]}{len(g)}{m[2]}{'、'.join(g)}")
        out.append(x)
    return out


def fix(days, latest, ships):
    """Rebuild the departure alerts of every published day; other alerts stay as they are."""
    D = latest.get('departures')
    for d in days:
        cut = str(d.get('data_end') or '')[:16].replace(' ', 'T'); I = d.get('items') or []; rest = [x for x in I if x.get('kind') not in KINDS]
        if len(cut) < 16: new = []
        elif covers(D, cut): new = from_rows(D, cut, ships)
        elif cut == str(latest.get('data_end') or '')[:16].replace(' ', 'T'): new = from_positions(I, latest.get('positions') or {}, cut)
        else: new = []                                       # cannot be confirmed any more
        d['items'] = sorted(rest + new, key=lambda x: (-(x.get('level') or 0), x.get('hull') or '')); d['count'] = len(d['items'])
    return days
