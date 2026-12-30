"""現在的編隊、群體出港、科研船同行（公開資料），寫進 live/latest.json 的 "together"。

來源只有公開的停靠與滯留事件（約延遲 3 天），「現在」＝資料截止前 48 小時內：
  formation  海警船在 30 公里內同時滯留（時間相隔 3 小時內），相連的算同一組
  departure  同一母港 3 小時內 3 艘以上出港，近 72 小時內且已確認離港（取自 departures.py 核對過的當天告警）
  research   海警船與科研船在 30 公里內同時滯留（時間相隔 3 小時內；取自當天告警）
過去的紀錄在 data/companions.json（每艘船）與 data/companions_events.json（逐筆），以舷號或 MMSI 對照。"""
import datetime as dt, json, math, os, re, sys, types

try: import requests                                    # daily.py 匯入時需要；這裡只用它的海域界定，不連網
except ImportError: sys.modules['requests'] = types.ModuleType('requests')
import daily

NOW_H, DEP_H, KM, GAP_S = 48, 72, 30, 3 * 3600
TYPES = dict(formation='編隊', departure='群體出港', research='科研船同行')
RULES = dict(now='資料截止前 48 小時內；公開 AIS 本身約延遲 3 天，不是即時。群體出港為 72 小時內', formation='海警船在 30 公里內同時滯留（時間相隔 3 小時內），相連的算同一組',
             departure='同一母港 3 小時內 3 艘以上出港；前後相連的合併，整組可能略超過 3 小時。離港後有後續活動紀錄才算出港', research='海警船與科研船在 30 公里內同時滯留（時間相隔 3 小時內）',
             level='編隊：釣魚台為 low；台灣周邊或 3 艘以上為 medium，其他 low；群體出港、科研船同行為 medium')

def sec(s): return dt.datetime.fromisoformat(s[:16] + '+00:00').timestamp()
def iso(t): return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
def km(a, b, c, d):
    r = math.radians; x = math.sin(r(c - a) / 2) ** 2 + math.cos(r(a)) * math.cos(r(c)) * math.sin(r(d - b) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1, x)))

def clusters(pairs):
    """相連的船 → 一組一組"""
    adj = {}
    for a, b in pairs: adj.setdefault(a, set()).add(b); adj.setdefault(b, set()).add(a)
    left = set(adj); out = []
    while left:
        st = [min(left)]; m = set()
        while st:
            x = st.pop()
            if x not in m: m.add(x); st += adj[x] - m
        left -= m; out.append(sorted(m))
    return out

def together(latest, alerts, ships):
    """latest：live/latest.json 的內容；alerts：當天告警；ships：data/companions.json 的 ships（取艦名、MMSI）"""
    end = sec(latest['data_end']); P = latest.get('positions') or {}; since = end - NOW_H * 3600; groups = []
    rv = {v['name']: v for v in ships.values() if v['group'] == 'research'}
    def member(h, lat=None, lon=None, t=None, dep=None):
        s = ships.get(h) or {}
        return dict(hull=h, mmsi=s.get('mmsi'), name=s.get('name'), group='coastguard', lat=lat, lon=lon, position_time=t, departed_at=dep)
    def add(t, level, place, ms, near=None, start=None, last=None):
        groups.append(dict(group_id=t + ':' + ','.join(m['hull'] or m['mmsi'] or m['name'] for m in ms), type=t, type_text=TYPES[t], level=level, ships=len(ms), place=place, start=start, end=last, nearest_km=near, members=ms))
    def dep(h):
        r = [x[1] for x in (latest.get('departures') or {}).get('rows') or [] if x[0] == h]
        try: return iso(sec(r[-1] if r else P[h]['dep']))
        except (KeyError, TypeError, ValueError): return None
    def left(h, t0):                                                   # 這一組的出港時間，不用之後的航次
        r = [x[1] for x in (latest.get('departures') or {}).get('rows') or [] if x[0] == h and x[1] >= t0]
        return iso(sec(r[0])) if r else dep(h)
    # 編隊
    ev = []
    for h, p in sorted(P.items()):
        if p.get('state') != '出航': continue
        for x in p.get('trk') or []:
            try: t, la, lo, hr = x; t0 = sec(t); t1 = t0 + hr * 3600; la + lo
            except (TypeError, ValueError): continue                  # 格式不完整的一筆略過
            if t1 >= since: ev.append((h, t0, t1, la, lo))
    pr = {}
    for i, a in enumerate(ev):
        for b in ev[i + 1:]:
            if a[0] == b[0] or a[1] > b[2] + GAP_S or b[1] > a[2] + GAP_S: continue
            d = km(a[3], a[4], b[3], b[4])
            if d > KM: continue
            s = max(a[1], b[1]); e = max(s, min(a[2], b[2]))          # 兩船都在場的時段；沒有重疊時＝後到的船抵達的時間
            if e >= since: pr.setdefault(tuple(sorted((a[0], b[0]))), []).append((e, s, d, a, b))
    for m in clusters(pr):
        q = [v for k, l in pr.items() if k[0] in m for v in l]; ms = []; z = []; tw = False; dl = []
        for h in m:                                                   # 位置與海域用「一起」那一次的，不用之後的船位
            t, _, _, a, b = max((v for v in q if h in (v[3][0], v[4][0])), key=lambda v: v[:3]); x = a if a[0] == h else b
            ms.append(member(h, x[3], x[4], iso(t), dep(h))); ar = daily.areas(x[3], x[4]); zn = daily.zone(x[3], x[4])
            z.append(zn if zn != '其他' or not ar else ar[0]); tw = tw or zn.startswith('台灣') or bool(set(ar) & (daily.TAIWAN_AREAS | {'釣魚台'})); dl.append(daily.in_diaoyu(x[3], x[4]))
        add('formation', 'low' if all(dl) else 'medium' if tw or len(m) >= 3 else 'low', max(sorted(set(z)), key=lambda k: (k != '其他', z.count(k))), ms, round(min(v[2] for v in q), 1), iso(min(v[1] for v in q)), iso(max(v[0] for v in q)))
    # 群體出港：同一港口有共同船艦的合併成一組
    ok = str((alerts or {}).get('data_end') or '')[:16] == latest['data_end'][:16] and isinstance(alerts.get('items'), list); items = (alerts.get('items') or []) if ok else []      # 告警與船位不是同一批：無法判斷，不寫 0
    G = []
    for x in items:
        if x.get('kind') != '群體出港': continue
        r = re.match(r'(\S+) UTC 起 3 小時內，(.+?) 有 \d+ 艘同時出港：(.+)$', x.get('text') or '')
        if not r or sec(r[1]) < end - DEP_H * 3600: continue
        hs = set(r[3].split('、')); t0 = r[1]; hit = [g for g in G if g[0] == r[2] and g[1] & hs and abs(sec(g[2]) - sec(t0)) <= 6 * 3600]      # not a later sailing of the same ships
        for g in hit: hs |= g[1]; t0 = min(t0, g[2]); G.remove(g)
        G.append([r[2], hs, t0])
    for port, hs, t0 in sorted(G, key=lambda g: (-len(g[1]), g[0], g[2])):
        ms = sorted((member(h, dep=left(h, t0)) for h in hs), key=lambda m: (m['departed_at'] or '', m['hull'])); ds = [m['departed_at'] for m in ms if m['departed_at']]
        add('departure', 'medium', port, ms, None, min(ds, default=None), max(ds, default=None))
    # 科研船同行
    R = {}
    for x in items:
        if x.get('kind') != '科研船同行': continue
        r = re.match(r'(\S+) 與科研／調查船 (.+?) 在 30 公里內同時滯留（(.+)）$', x.get('text') or '')
        if r and sec(r[1]) >= since: R.setdefault(r[2], {})[x['hull']] = (x, r[3])
    for n, H in sorted(R.items()):
        s = rv.get(n) or rv.get(n.replace(' ', '')) or {}; ts = sorted(x['t'] for x, _ in H.values())
        ms = [member(h, x.get('lat'), x.get('lon'), iso(sec(x['t'])), dep(h)) for h, (x, _) in sorted(H.items())] + [dict(hull=None, mmsi=s.get('mmsi'), name=n, group='research', lat=None, lon=None, position_time=None, departed_at=None)]
        add('research', 'medium', next(iter(H.values()))[1], ms, None, iso(sec(ts[0])), iso(sec(ts[-1])))
    return dict(data_end=iso(end), rules=RULES, counts={t: sum(g['type'] == t for g in groups) if ok or t == 'formation' else None for t in TYPES}, groups=groups,
                at_sea=[h for h, p in sorted(P.items()) if p.get('state') == '出航'], history='data/companions.json')

def update(repo):
    """讀 repo 的 live/ 檔案，回傳 together（告警與船位的資料截止時間不同時，群體出港、科研船同行為 null）"""
    J = lambda *p: json.load(open(os.path.join(repo, *p), encoding='utf-8'))
    L = J('live', 'latest.json'); A = J('live', 'alerts.json'); a = max(A, key=lambda d: d.get('updated') or '') if A else {}
    return together(L, a, J('data', 'companions.json')['ships'])
