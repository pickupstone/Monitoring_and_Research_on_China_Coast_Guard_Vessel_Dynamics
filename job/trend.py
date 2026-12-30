"""近期海域態勢變化：每天累積「出港、在海上、進入海域、異常」紀錄，換算成每週數字與重點文字。

紀錄（log）一類船一份，日期都是資料的 UTC 日期：
  days  日期 → [出航艘數, 已連續出海 7 天以上艘數]    dep  日期 → 出港的船    ar  日期 → 海域 → 船
  n24   日期 → 進入台灣本島 24 浬內的船              an   日期 → 異常種類 → 船
  s_dep／s_ar：該項從哪一天開始有紀錄；d_an：哪幾天有取得告警。沒有紀錄的日子不當成 0。
公開網站（job/）與離線版（core/）使用同一份程式。只用標準函式庫。"""
import datetime as dt, json, os, time
import seazone

KEEP, NW = 75, 7
NEAR, Z24, SK = '本島近岸', '台灣本島周邊(24浬內)', '釣魚台'
CONCERN = ('北部偵巡區', '東北偵巡區', '東南偵巡區', '西南偵巡區', '峽南偵巡區', '峽北偵巡區', NEAR, '金門', '馬祖', '東沙')
SKIP = ('進入重點海域',)                                    # 已由海域表呈現，不重複列為異常
SHIP = {'coastguard': '海警船', 'research': '科研船', 'militia': '民兵船'}
E0 = dt.datetime(2021, 11, 8)
D = dt.date.fromisoformat
UP, DOWN, SAME = '增加', '減少', '變化不大'


def region(la, lo, zone=None):
    """這個位置在哪個關切海域或釣魚台；都不是時回傳 None。zone：預測海域名稱，或回傳名稱的函式。"""
    for n, poly in seazone.PATROL:
        if seazone.pip(lo, la, poly): return n
    k = seazone.key_area(la, lo)
    if k: return k if k in CONCERN or k == SK else None
    if zone is None and not (20.5 <= la <= 26.5 and 118.5 <= lo <= 123.5): return None
    return NEAR if (zone() if callable(zone) else zone) == Z24 else None


def blank(): return dict(days={}, dep={}, ar={}, n24={}, an={}, d_an=[], s_dep=None, s_ar=None)


def clean(lg):
    """讀回的紀錄；格式不對時回傳 None（由呼叫端重新開始）。"""
    if not isinstance(lg, dict): return None
    for k, v in blank().items():
        x = lg.get(k)
        if k not in lg or (v is None and not (x is None or isinstance(x, str))) or (v is not None and not isinstance(x, type(v))): return None
    ok = (all(isinstance(v, list) and len(v) == 2 for v in lg['days'].values()) and all(isinstance(v, list) for k in ('dep', 'n24') for v in lg[k].values())
          and all(isinstance(v, dict) and all(isinstance(L, list) for L in v.values()) for k in ('ar', 'an') for v in lg[k].values()))
    return lg if ok else None


def drop(lg, gone):
    """移除不再屬於這一類的船（清冊改分類）。"""
    for k in ('dep', 'n24'):
        for d, L in lg[k].items(): lg[k][d] = [h for h in L if h not in gone]
    for k in ('ar', 'an'):
        for v in lg[k].values():
            for r, L in v.items(): v[r] = [h for h in L if h not in gone]


def members(lg):
    return {h for k in ('dep', 'n24') for L in lg[k].values() for h in L} | {h for k in ('ar', 'an') for v in lg[k].values() for L in v.values() for h in L}


def _put(d, k, h):
    L = d.setdefault(k, [])
    if h not in L: L.append(h)


def _first(lg, k, day):
    if not lg.get(k) or day < lg[k]: lg[k] = day


def add_point(lg, h, t, la, lo, zone=None, near=None):
    r = region(la, lo, zone); day = t[:10]
    if r: _put(lg['ar'].setdefault(day, {}), r, h)
    if near is not None and near(la, lo) or r == NEAR or (not callable(zone) and zone == Z24): _put(lg['n24'], day, h)


def add(lg, pos, items, data_end, near=None):
    """把目前狀態記進紀錄。pos：船 → 紀錄；items：這類船的告警，None＝這次沒有取得。同一天重複呼叫時以最後一次為準（艘數）或合併（名單）。"""
    if not data_end: return lg
    day = data_end[:10]; e = D(day); cut = (e - dt.timedelta(KEEP)).isoformat()
    out = [p for p in pos.values() if p.get('state') == '出航']
    old = lambda p: not p.get('dep') or (e - D(p['dep'][:10])).days >= 7
    lg['days'][day] = [len(out), sum(1 for p in out if old(p))]
    for h, p in pos.items():
        if p.get('dep') and cut <= p['dep'][:10] <= day: _put(lg['dep'], p['dep'][:10], h)
        if p.get('t') and p.get('lat') is not None and p.get('state') == '出航' and p.get('kind') != '港口停靠' and cut <= p['t'][:10] <= day:
            add_point(lg, h, p['t'], p['lat'], p['lon'], p.get('zone'), near)
    if items is not None and day not in lg['d_an']: lg['d_an'].append(day)
    for x in items or []:
        k = x.get('kind') or ''; t = (x.get('t') or day)[:10]
        if k in SKIP or not k or not (cut <= t <= day): continue
        h = str(x.get('hull'))
        if k.startswith('進入台灣'): _put(lg['n24'], t, h); continue
        _put(lg['an'].setdefault(t, {}), k, h)
    for k in ('s_dep', 's_ar'): _first(lg, k, day)
    for k in ('days', 'dep', 'ar', 'n24', 'an'):
        for x in [x for x in lg[k] if x < cut]: del lg[k][x]
    lg['d_an'] = [x for x in lg['d_an'] if x >= cut]
    return lg


def _n(x): x = round(x + 1e-9, 1); return int(x) if x == int(x) else x


def way(now, avg):
    """平均 5 以上看比例（25%），不到 5 看差距（2）。"""
    if avg is None: return None
    d = now - avg
    if avg >= 5: return UP if d / avg >= .25 else DOWN if d / avg <= -.25 else SAME
    return UP if d >= 2 else DOWN if d <= -2 else SAME


def view(lg, data_end, group='coastguard', lag=0, refs=None):
    """每週數字與重點文字。lag：最後幾天的出港紀錄尚未到齊（公開資料）。資料截止那天未滿時，以前一天為最後一天。"""
    if not data_end or not lg.get('days'): return None
    end = D(data_end[:10])
    if data_end[11:13] and data_end[11:13] < '23': end -= dt.timedelta(1)
    W = []; full = {}                                        # 週 → 海域、異常紀錄是否滿 7 天
    for i in range(NW - 1, -1, -1):
        b = end - dt.timedelta(7 * i); a = b - dt.timedelta(6); K = [(a + dt.timedelta(j)).isoformat() for j in range(7)]
        cov = [k for k in K if k in lg['days']]
        if not cov: continue
        hist = lambda s: [k for k in cov if lg.get(s) and k >= lg[s]]
        dk, ak, nk = hist('s_dep'), hist('s_ar'), [k for k in cov if k in lg['d_an']]      # 只算有紀錄的日子
        dd = max(1, len(dk) - (lag if i == 0 else 0))
        ndep = sum(len(lg['dep'].get(k, [])) for k in dk)
        ar = {r: sorted({h for k in ak for h in lg['ar'].get(k, {}).get(r, [])}) for r in CONCERN + (SK,)}
        kinds = {}
        for k in nk:
            for n, L in lg['an'].get(k, {}).items(): kinds.setdefault(n, set()).update(L)
        w = dict(start=K[0], end=K[-1], days=len(cov), departures=ndep if dk else None, departures_per_day=_n(ndep / dd) if dk else None,
                 at_sea=_n(sum(lg['days'][k][0] for k in cov) / len(cov)), long_at_sea=_n(sum(lg['days'][k][1] for k in cov) / len(cov)),
                 anomaly_ships=len(set().union(*kinds.values())) if kinds else 0 if nk else None, anomalies={k: sorted(v) for k, v in sorted(kinds.items())} if nk else None,
                 areas={r: v for r, v in ar.items() if v} if ak else None, concern=sorted({h for r in CONCERN for h in ar[r]}) if ak else None,
                 near24=sorted({h for k in ak for h in lg['n24'].get(k, [])}) if ak else None)
        note = []
        if len(cov) < 7: note.append(f'本週只有 {len(cov)} 天有紀錄')
        if i == 0 and lag: note.append('最後 1 至 2 天資料未到齊，數字可能偏低')
        full[K[0]] = {'concern': len(ak) == 7, 'anomaly_ships': len(nk) == 7, 'departures_per_day': len(dk) == 7}
        # partial：整週資料不完整；partial_items：只有這幾項的紀錄不滿 7 天
        part = [k for k, L in (('concern', ak), ('anomaly_ships', nk), ('departures_per_day', dk)) if 0 < len(L) < 7]
        if part and len(cov) == 7: note.append('、'.join({'concern': '海域', 'anomaly_ships': '異常', 'departures_per_day': '出港'}[k] for k in part) + '紀錄不滿 7 天')
        w.update(partial=len(cov) < 7 or bool(i == 0 and lag), partial_items=part, note='；'.join(note)); W.append(w)
    if not W or W[-1]['end'] != end.isoformat(): return None
    return report(W, refs, group, lag, full)


def report(W, refs=None, group='coastguard', lag=0, full=None):
    """每週數字 → 比較、結論與重點文字。refs：上一季、去年同期 {鍵: {label, short, values: {項目: 數字}}}；full：各週哪些項目紀錄滿 7 天。"""
    full = full or {w['start']: {} for w in W}; refs = refs or {}
    N = W[-1]; P = [w for w in W[-5:-1]]
    def avg(f, j=None):                                     # 只拿紀錄滿 7 天的週來平均
        L = [f(w) for w in P if full[w['start']].get(j, w['days'] == 7)]; L = [x for x in L if x is not None]
        return _n(sum(L) / len(L)) if L else None
    ln = lambda k: (lambda w: None if w[k] is None else len(w[k]))
    M = [('departures_per_day', '出航數量', '每日平均出港艘次', '艘次', lambda w: w['departures_per_day']), ('at_sea', '出海規模', '每日平均在海上的艘數', '艘', lambda w: w['at_sea']),
         ('long_at_sea', '出航天數', '每日平均已連續出海 7 天以上的艘數', '艘', lambda w: w['long_at_sea']), ('anomaly_ships', '異常活動', '每週出現異常的艘數', '艘', lambda w: w['anomaly_ships']),
         ('concern', '進入關切海域', '每週進入關切海域的艘數', '艘', ln('concern'))]
    cmp_ = {}
    for k, t, sub, u, f in M:
        a = avg(f, k); v = f(N); L = [dict(key='weeks4', label='前 4 週平均', short='前 4 週', value=a)] + [dict(key=q, label=x['label'], short=x['short'], value=x['values'].get(k)) for q, x in refs.items()]
        for x in L: x['change'] = way(v, x['value']) if v is not None and x['value'] is not None else None
        cmp_[k] = dict(title=t, note=sub, unit=u, now=v, average=a, change=L[0]['change'], refs=[x for x in L if x['value'] is not None])
    nm = SHIP.get(group, '船艦'); md = lambda s: s[5:].replace('-', '/'); T = []
    if N['concern'] is not None:
        c = cmp_['concern']; few = len(N['concern']) <= 6         # 船多時只寫艘數，舷號看表格
        L = [f"{'本島近岸（24 浬內）' if r == NEAR else r} {'、'.join(v) if few else f'{len(v)} 艘'}" for r, v in N['areas'].items() if r != SK]
        T.append(f"進入關切海域的{nm} {len(N['concern'])} 艘" + (f"：{'；'.join(L)}" if L else '') + (f"；前 4 週平均每週 {c['average']} 艘，{c['change']}" if c['average'] is not None else '') + '。')
        T.append(f"進入台灣 24 浬內 {len(N['near24'])} 艘" + (f"：{'、'.join(N['near24'][:10])}" if N['near24'] else '') + '。')
    S_ = [f"{lab}{'、'.join(x)}" for lab, x in ((lab, [cmp_[k]['title'] for k, *_ in M[:4] if cmp_[k]['change'] == ch]) for lab, ch in (('比前 4 週增加：', UP), ('比前 4 週減少：', DOWN), ('變化不大：', SAME))) if x]
    if S_: T.append('；'.join(S_) + '。')
    con = conclude(cmp_, N, nm) if any(c['refs'] for c in cmp_.values()) else None
    kinds = {}
    for w in P + [N]:
        for k in w['anomalies'] or {}: kinds.setdefault(k, 0)
    AK = []
    for k in kinds:
        f = lambda w: None if w['anomalies'] is None else len(w['anomalies'].get(k, [])); a = avg(f, 'anomaly_ships')
        if f(N) is not None: AK.append(dict(kind=k, now=f(N), average=a, change=way(f(N), a), ships=N['anomalies'].get(k, [])))
    AK.sort(key=lambda x: (-x['now'], -(x['average'] or 0), x['kind']))
    return dict(group=group, start=N['start'], end=N['end'], title=f"近 7 天重點（{md(N['start'])} 至 {md(N['end'])}）", conclusion=con, lines=T, compare=cmp_, anomaly_kinds=AK, weeks=W,
                rule='比較對象的數字在 5 以上時，相差 25% 以上才算增加或減少；不到 5 時，相差 2 以上才算。同一艘船同一區、同一種異常，一週只算一次。日期以 UTC 計。' +
                     ('最後 1 至 2 天的出港紀錄通常較晚到齊，近 7 天的減少需保留判斷。' if lag else ''))



def against(c):
    """一個項目和各比較對象的關係，例：與前 4 週、去年同期相近，比上一季減少（47 → 30 艘）。"""
    G = lambda ch: [x for x in c['refs'] if x['change'] == ch]; out = []
    for ch in (UP, DOWN):
        L = G(ch)
        if L: out.append('比' + '、'.join(f"{x['short']}{ch}（{x['value']} → {c['now']}）" for x in L))
    if G(SAME): out.append('與' + '、'.join(x['short'] for x in G(SAME)) + '相近')
    return '，'.join(out)


def conclude(cmp_, N, nm):
    """結論：先看進入關切海域，再看出海活動。多數比較對象（至少 2 個；不足 2 個時為全部）方向相同才下結論。"""
    def most(k, ch):
        L = [x['change'] for x in cmp_[k]['refs'] if x['change']]
        return bool(L) and sum(x == ch for x in L) >= min(2, len(L))
    con, sea, dep = cmp_['concern'], cmp_['at_sea'], cmp_['departures_per_day']
    if con['now'] is not None and most('concern', UP): lv, t = 'up', '進入關切海域增加，需要注意'
    elif most('at_sea', UP) or (most('departures_per_day', UP) and not most('at_sea', DOWN)): lv, t = 'sea_up', '出海活動增加' + ('，進入關切海域未增加' if con['now'] is not None and not any(x['change'] == UP for x in con['refs']) else '')
    elif con['now'] is not None and most('concern', DOWN): lv, t = 'down', '進入關切海域減少'
    elif most('at_sea', DOWN) or most('departures_per_day', DOWN): lv, t = 'down', '出海活動減少' + ('，進入關切海域未增加' if con['now'] is not None and not any(x['change'] == UP for x in con['refs']) else '')
    else: lv, t = 'same', '與近期相近' if all(x['change'] in (SAME, None) for k in ('concern', 'at_sea', 'departures_per_day') for x in cmp_[k]['refs'] if x['key'] == 'weeks4') else '與各比較對象的差異不一'
    one = lambda k, ch: [x['short'] for x in cmp_[k]['refs'] if x['change'] == ch]          # 只有一個比較對象不同時也要寫出來
    if lv in ('same', 'down'):
        U = [(x, [n for k, n in (('at_sea', '出海規模'), ('departures_per_day', '出航數量')) if x in one(k, UP)]) for x in ('前 4 週', '上一季', '去年同期')]
        u = [f"{'、'.join(n)}高於{x}" for x, n in U if n]
        if u: t += '，但' + '，'.join(u)
    if con['now'] is not None and lv != 'up' and one('concern', UP): t += f"，進入關切海域高於{'、'.join(one('concern', UP))}"
    few = len(N['concern'] or []) <= 6; where = [f"{r} {'、'.join(v) if few else f'{len(v)} 艘'}" for r, v in (N['areas'] or {}).items() if r != SK]
    L = []
    if con['now'] is not None: L.append(f"進入關切海域：{con['now']} 艘" + (f"（{'；'.join(where)}）" if where else '') + f"，{against(con)}。" + (f"其中 {len(N['near24'])} 艘進入台灣 24 浬內。" if N['near24'] else '沒有船進入台灣 24 浬內。'))
    for c, u in ((sea, '每日平均 {} 艘'), (dep, '每日平均 {} 艘次'), (cmp_['long_at_sea'], '每日平均 {} 艘已連續出海 7 天以上')):
        if c['now'] is not None and c['refs']: L.append(f"{c['title']}：{u.format(c['now'])}，{against(c)}。")
    a = cmp_['anomaly_ships']
    if a['now'] is not None and a['refs']: L.append(f"{a['title']}：{a['now']} 艘，{against(a)}。")
    return dict(level=lv, title=t, lines=L)


# ---------------------------------------------------------------- 離線版：回補過去的紀錄
def backfill_ports(lg, tracks, end):
    """完整分析的歷史（船 → 事件）→ 出港日期與每天在海上的艘數。end：歷史資料最後一天。"""
    e = D(end[:10]); first = e - dt.timedelta(KEEP); n = {}; ln = {}
    H = [T[0][0] for T in tracks.values() if T]
    if not H: return
    first = max(first, (E0 + dt.timedelta(hours=min(H))).date() + dt.timedelta(1))      # 歷史不到 75 天時，只從有資料那天算起
    for h, T in tracks.items():
        L = [x for x in T if x[3] == 0]
        for i, x in enumerate(L):
            t0 = E0 + dt.timedelta(hours=x[0] + (x[4] if len(x) > 4 and x[4] else 0))
            t1 = E0 + dt.timedelta(hours=L[i + 1][0]) if i + 1 < len(L) else None
            if t1 is None:                                   # 最後一次離港後沒有返港紀錄：有海上事件才算在海上
                sea = [y for y in T if y[3] == 1 and y[0] >= x[0]]
                if not sea: continue
                t1 = E0 + dt.timedelta(hours=sea[-1][0] + 24)
            if t1.date() < first or (t1 - t0).total_seconds() < 6 * 3600: continue
            if first <= t0.date() <= e: _put(lg['dep'], t0.date().isoformat(), h)
            d = max(t0.date(), first)
            while d <= e and dt.datetime(d.year, d.month, d.day, 23, 59) < t1:
                k = d.isoformat(); n[k] = n.get(k, 0) + 1
                if (d - t0.date()).days >= 7: ln[k] = ln.get(k, 0) + 1
                d += dt.timedelta(1)
    d = first
    while d <= e:
        k = d.isoformat(); lg['days'].setdefault(k, [n.get(k, 0), ln.get(k, 0)]); d += dt.timedelta(1)
    _first(lg, 's_dep', first.isoformat())


class Log:
    """離線版的累積紀錄檔（output/_trend/log.json）。"""
    def __init__(self, out, log=print):
        self.fn = os.path.join(out, '_trend', 'log.json'); self.out = out; self.log = log; self.saved = 0; self.todo = None
        try: self.G = json.load(open(self.fn, encoding='utf-8'))
        except (OSError, ValueError): self.G = {}
        G = self.G if isinstance(self.G, dict) else {}; g = G.get('g'); done = G.get('done')
        L = {k: clean(v) for k, v in g.items()} if isinstance(g, dict) else {}
        if not isinstance(done, dict) or any(v is None for v in L.values()) or (done and 'coastguard' not in L): L, done = {}, {}; self._bad()
        self.G = dict(g=L, done=done)

    def _bad(self):
        if not os.path.exists(self.fn): return
        try: os.replace(self.fn, self.fn + '.bad'); self.log('  ⚠ 海域態勢變化的紀錄檔損壞，已改名保留並重新開始累積')
        except OSError: pass

    def lg(self, g): return self.G['g'].setdefault(g, blank())

    def _tracks(self):
        s = open(os.path.join(self.out, 'index.html'), encoding='utf-8').read(); j = s.index('=', s.index('const DATA')) + 1
        while s[j] in ' \n\r\t': j += 1
        d = json.JSONDecoder().raw_decode(s, j)[0]
        return (d.get('tracks') or {}).get('ccg') or {}, max([p[4] for p in d.get('points') or []] + [(d.get('local_live') or {}).get('data_end') or ''])

    def backfill(self, recent, owner, zone, near, end, days=30, budget=4.0):
        """第一次啟動：用既有的歷史與近期船位回補。近期船位檔可能很大，每次只做 budget 秒，分多輪完成。"""
        if not self.G['done'].get('ports'):
            T, end = self._tracks()
            if T and end: backfill_ports(self.lg('coastguard'), T, end)
            self.G['done']['ports'] = True; self.save()
        if self.G['done'].get('recent'): return
        if self.todo is None:
            seen = set(self.G['done'].get('files') or [])
            self.todo = sorted(f for f in (os.listdir(recent) if os.path.isdir(recent) else []) if f.endswith('.csv') and f not in seen)
        t0 = time.time(); since = (D(end[:10]) - dt.timedelta(min(days, KEEP) - 1)).isoformat()
        while self.todo and time.time() - t0 < budget:
            f = self.todo.pop(); o = owner(f[:-4]); self.G['done'].setdefault('files', []).append(f)
            if not o: continue
            g, h = o; seen_h = set(); lg = self.lg(g); lo_day = None
            with open(os.path.join(recent, f), encoding='utf-8', errors='replace') as fh:
                for s in fh:
                    if s[:13] in seen_h or s[:10] < since: continue            # 每小時取一點（檔案可能由多個來源交錯寫入）
                    seen_h.add(s[:13]); p = s.split(',')
                    try: la, lo = float(p[1]), float(p[2])
                    except (ValueError, IndexError): continue
                    lo_day = min(lo_day or p[0][:10], p[0][:10])
                    if 20 <= la <= 27.5 and 116 <= lo <= 125: add_point(lg, h, p[0], la, lo, lambda: zone(la, lo), near)
            if lo_day: self.G['done']['ar0'] = min(self.G['done'].get('ar0') or lo_day, lo_day)
        if not self.todo:
            self.G['done']['recent'] = True; self.G['done'].pop('files', None); a0 = self.G['done'].get('ar0')
            if a0:
                for lg in self.G['g'].values(): _first(lg, 's_ar', a0)
            self.save(); self.log('  近期海域態勢變化：已用既有資料回補')

    def save(self):
        os.makedirs(os.path.dirname(self.fn), exist_ok=True)
        with open(self.fn + '.tmp', 'w', encoding='utf-8') as f: json.dump(self.G, f, ensure_ascii=False, separators=(',', ':'))
        os.replace(self.fn + '.tmp', self.fn); self.saved = time.time()

    def update(self, pos, oth, items, data_end, near=None, reg=None):
        """記錄這一輪並回傳各類船的每週數字。reg：科研船／民兵船清冊（MMSI → 含 group），改分類或移出清冊的船會從原來那一類的紀錄移除。"""
        R = {}; now = {str(m): x.get('group') for m, x in (reg if reg is not None else oth).items()}
        for g in ('research', 'militia'):
            if g in self.G['g']:
                gone = {h for h in members(self.lg(g)) if now.get(str(h)) != g}
                if gone: drop(self.lg(g), gone); self.saved = 0
        for g in SHIP:
            P = pos if g == 'coastguard' else {m: r for m, r in oth.items() if r.get('group') == g}
            if not P and g not in self.G['g']: continue
            add(self.lg(g), P, [x for x in items if (x.get('group') or 'coastguard') == g], data_end, near)
            v = view(self.lg(g), data_end, g)
            if v: R[g] = v
        if time.time() - self.saved > 600: self.save()
        return R
