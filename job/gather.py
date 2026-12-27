"""不尋常集結研判（海事公務船），純函式、只用 Python 標準函式庫，不讀寫任何檔案。

定義
  集結    同一時刻停靠位置互相 60 公里內的船，兩艘以上。
  少見程度 每艘船＝ -log2((過去 180 天、不含最近 7 天，停在此處 60 公里內的天數 + 1) / (有停靠的天數 + 2))；
          每天以正午（UTC）停靠的位置代表。有停靠的天數不足 30 天＝歷史資料不足：照列，但不計入少見程度。
  分數    少見程度總和 ×（近 4 天內才抵達的船數／總船數）。

門檻（2025-01 至 2026-12-22 的停靠事件回測）
  每天正午評分：兩次實際行動前為 16.2（2026-06-06）與 14.4（2026-12-21），其他時候最高 9.5（2026-11-26）、8.2（2026-06-12，第一次行動剛結束），
  再來是 4.7；兩次行動前一天為 10.5 與 8.0。
  高度可疑 ≥ 12  ：取 9.5 與 14.4 的中間。
  留意     ≥ 6.5 ：取平常最高 4.7 與行動前一天 8.0 的中間。代價是 2026-11-26、2026-06-12 也會列為留意。
  改成每小時回測會多出短暫的巧遇：2025-09-23 兩艘同泊 7.5 小時達 12.8、2026-06-10 前後三艘同泊 1.4 小時達 11.3、
  2026-07-03 達 7.9。因此「高度可疑」另外要求：只算已停滿 10 小時的船，分數仍達 12；未達時先列「留意」。這不影響上面兩次行動當天正午的等級。
  只有兩次行動可以對照，門檻是推測，不能換算成機率。

同一次集結（episodes）
  分數達「留意」就開始；只要原成員（達標期間在場的船）還有兩艘以上停在原地，就以到達過的最高等級持續顯示，最長 14 天，之後改列歷史。
  全部由停靠紀錄重推，不另存狀態，所以每次執行的結果一致。

輸入 ships：{鍵: dict(name=船名, unit=所屬（可空）, open=最後一次停靠是否仍在進行, stops=[[開始, 結束, 緯度, 經度, 港名], …])}
  時間為 UTC 'YYYY-MM-DDTHH:MM'，停靠依開始時間排序。
"""
import datetime as dt, math, re

AREA_KM = 60.0
HIST_DAYS, SKIP_DAYS, MIN_DAYS = 180, 7, 30
NEW_DAYS = 4
HIGH, WATCH = 12.0, 6.5
SETTLE_H = 10.0                 # 高度可疑：只算已停滿這個時間的船（排除短暫巧遇）
LEFT_H = 3.0                    # 幾小時內先後離開算一起出港
WATCH_H = LEFT_H + 2.0          # 有船離開後，名單與畫面保留的觀察時間（3 小時，加上要離開 10 公里才認得出已出港的延遲）
KEEP_H = 72.0                   # 一起出港後保留顯示的時間
REBERTH_H = 12.0                # 離開後這段時間內又停回 60 公里內＝換泊位，不算出港
SILENT_H = 72.0                 # 停靠中沒有新船位時，最多視為仍停在原地的時間
STAY_DAYS = 14                  # 同一次集結最長顯示天數，之後改列歷史
REPLAY_DAYS, RECENT_DAYS = 45, 30     # 目前狀態由最近 45 天的停靠重推一次；只採用最近 30 天內開始的集結（前 15 天是暖機）
LEVEL_TEXT = {'high': '高度可疑', 'medium': '留意'}
NOTE = '依過去停靠習慣推測，不代表確定有任務'


def km(a, b, c, d):
    p = math.pi / 180
    x = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742.0 * math.asin(min(1.0, math.sqrt(x)))


def T(s): return s if isinstance(s, dt.datetime) else dt.datetime.strptime(str(s)[:16], '%Y-%m-%dT%H:%M')
def iso(t): return t.strftime('%Y-%m-%dT%H:%M')
def level_of(score, settled): return 'high' if min(score, settled) >= HIGH else 'medium' if score >= WATCH else None


def port_label(name, la, lo, pz=None):
    """港名（有中文就用中文）；沒有正式港名時寫位置。"""
    n = (pz(name) if pz and name else name) or ''
    if not n or re.fullmatch(r'[A-Z]{3}[- ]?\d+', str(n)): return f'未命名停靠處（{la:.2f}N {lo:.2f}E）'
    return str(n)


class Gather:
    def __init__(self, ships, pz=None):
        self.pz = pz; self.S = {}; self.day = {}; self._rare = {}
        for k, x in ships.items():
            st = []
            for s in x.get('stops') or []:
                try: st.append((T(s[0]), T(s[1]), float(s[2]), float(s[3]), s[4] if len(s) > 4 else ''))
                except (TypeError, ValueError, IndexError): continue
            st.sort(key=lambda s: (s[0], s[1])); D = {}
            for a, b, la, lo, nm in st:
                o = a.toordinal() + (0 if a.hour < 12 or (a.hour == 12 and a.minute == 0) else 1)
                while dt.datetime.fromordinal(o) + dt.timedelta(hours=12) <= b: D[o] = (la, lo, nm); o += 1
            self.S[k] = dict(name=x.get('name') or str(k), unit=x.get('unit') or '', stops=st, open=bool(x.get('open'))); self.day[k] = D

    # ---------------------------------------------------------- 單一時刻
    def berthed(self, t):
        """t 時刻停靠中的船：{鍵: 停靠編號}。最後一次停靠仍在進行時，容許 SILENT_H 小時沒有新船位。"""
        out = {}
        for k, x in self.S.items():
            for i in range(len(x['stops']) - 1, -1, -1):
                a, b = x['stops'][i][:2]
                if a <= t:
                    if t <= b or (x['open'] and i == len(x['stops']) - 1 and (t - b).total_seconds() <= SILENT_H * 3600): out[k] = i
                    break
        return out

    def rare(self, k, t, la, lo):
        """(少見程度或 None, 停在這一帶的天數, 有停靠的天數, 平常停靠處)。"""
        key = (k, t.toordinal(), round(la, 3), round(lo, 3))
        if key in self._rare: return self._rare[key]
        d0 = t.toordinal(); D = self.day[k]; n = near = 0; away = {}
        for d in range(d0 - SKIP_DAYS - HIST_DAYS, d0 - SKIP_DAYS):
            p = D.get(d)
            if p is None: continue
            n += 1
            if km(la, lo, p[0], p[1]) <= AREA_KM: near += 1
            else:
                c = away.setdefault(p[2] or '', [0, p[0], p[1]]); c[0] += 1
        u = max(away.items(), key=lambda z: z[1][0], default=None)
        usual = port_label(u[0], u[1][1], u[1][2], self.pz) if u else ''
        r = (None if n < MIN_DAYS else -math.log2((near + 1) / (n + 2)), near, n, usual)
        if len(self._rare) > 200000: self._rare.clear()
        self._rare[key] = r
        return r

    def _member(self, k, i, t):
        a, b, la, lo, nm = self.S[k]['stops'][i]; r, near, n, usual = self.rare(k, t, la, lo)
        return dict(key=k, stop=i, name=self.S[k]['name'], unit=self.S[k]['unit'], lat=round(la, 4), lon=round(lo, 4), port=port_label(nm, la, lo, self.pz), arrived=iso(a),
                    new=(t - a).total_seconds() <= NEW_DAYS * 86400, days_near=near, days_total=n, usual=usual, rarity=None if r is None else round(r, 2), insufficient=r is None, _r=r)

    def _cliques(self, at):
        """互相 60 公里內的最大組合（兩艘以上）。"""
        P = {k: self.S[k]['stops'][i] for k, i in at.items()}
        adj = {a: {b for b in P if b != a and km(P[a][2], P[a][3], P[b][2], P[b][3]) <= AREA_KM} for a in P}
        out = []; st = [(frozenset(), frozenset(P), frozenset())]
        while st and len(out) < 500:
            R, Q, X = st.pop()
            if not Q and not X:
                if len(R) > 1: out.append(sorted(R))
                continue
            pv = max(Q | X, key=lambda v: len(adj[v] & Q))
            for v in sorted(Q - adj[pv]):
                st.append((R | {v}, Q & adj[v], X & adj[v])); Q = Q - {v}; X = X | {v}
        return out

    def groups(self, t, floor=0.0):
        """t 時刻的集結（互不重複的船，分數高的優先）；floor：只回傳分數達此值者。"""
        t = T(t); at = self.berthed(t); C = []
        if len(at) < 2: return []
        for ks in self._cliques(at):
            tot = 0.0; new = 0; M = []; old = [0.0, 0, 0]                  # old：只算停滿 SETTLE_H 的船（少見程度、近 4 天抵達數、船數）
            for k in ks:
                m = self._member(k, at[k], t); a = self.S[k]['stops'][at[k]][0]; r = m['_r']; fresh = m['new']
                tot += r or 0.0; new += fresh
                if (t - a).total_seconds() >= SETTLE_H * 3600: old[0] += r or 0.0; old[1] += fresh; old[2] += 1
                M.append(m)
            C.append((tot * new / len(ks), new, M, old[0] * old[1] / old[2] if old[2] > 1 else 0.0))
        C.sort(key=lambda c: (-c[0], -len(c[2]), c[2][0]['key'])); used = set(); out = []
        for sc, new, M, so in C:
            if sc < floor or any(m['key'] in used for m in M): continue
            used |= {m['key'] for m in M}; out.append(self._pack(t, sc, new, M, so))
        return out

    def _pack(self, t, sc, new, M, so):
        M = sorted(M, key=lambda m: (m['insufficient'], -(m['rarity'] or 0), m['key']))
        ports = {}
        for m in M: ports[m['port']] = ports.get(m['port'], 0) + (0.5 if m['port'].startswith(('未命名', '近岸錨地')) else 1)
        lv = level_of(sc, so); why = reasons(M); M = [{k: v for k, v in m.items() if k != '_r'} for m in M]
        if sc >= HIGH and lv != 'high': why.append(f'分數已達高度可疑，但同時停靠未滿 {SETTLE_H:.0f} 小時，先列留意')
        return dict(time=iso(t), score=round(sc, 1), level=lv, level_text=LEVEL_TEXT.get(lv), n=len(M), n_new=new, place=max(ports, key=lambda p: ports[p]),
                    lat=round(sum(m['lat'] for m in M) / len(M), 3), lon=round(sum(m['lon'] for m in M) / len(M), 3), ships=M, reasons=why)

    # ---------------------------------------------------------- 一起出港
    def left(self, g, until=None):
        """集結 g 的船有兩艘以上在 LEFT_H 小時內離開 → dict(at=最早離開時間, keys, times)；沒有回傳 None。until：只用這個時間以前的資料。"""
        E = []
        for m in g['ships']:
            x = self.S[m['key']]; i = m['stop']; st = x['stops'][i]; last = i == len(x['stops']) - 1
            if last and x['open']: continue
            if until is not None and st[1] > until: continue
            if not last:
                q = x['stops'][i + 1]
                if (q[0] - st[1]).total_seconds() <= REBERTH_H * 3600 and km(st[2], st[3], q[2], q[3]) <= AREA_KM: continue
            E.append((st[1], m['key']))
        E.sort()
        for a, _ in E:
            w = [(t, k) for t, k in E if 0 <= (t - a).total_seconds() <= LEFT_H * 3600]
            if len(w) >= 2: return dict(at=iso(a), keys=[k for _, k in w], times={k: iso(t) for t, k in w})
        return None

    # ---------------------------------------------------------- 同一次集結（由停靠紀錄重推）
    def _times(self, t0, t1):
        """評分時刻：每 6 小時一次，加上每次抵達、停滿 SETTLE_H 小時、離開的時刻（分數與名單只會在這些時候變動）。"""
        o = t0.replace(hour=0, minute=0, second=0, microsecond=0); X = {t1}
        while o <= t1: X.add(o); o += dt.timedelta(hours=6)
        for x in self.S.values():
            for i, (a, b, *_) in enumerate(x['stops']):
                if b < t0: continue
                X |= {a, a + dt.timedelta(hours=SETTLE_H)}
                if not (x['open'] and i == len(x['stops']) - 1): X.add(b + dt.timedelta(minutes=1))
        return sorted(t for t in X if t0 <= t <= t1)

    def _stay(self, k, t, la, lo, at):
        """k 在 t 時刻是否還在 (la, lo) 一帶：停靠中，或正在換泊位（12 小時內又停回來）。回傳停靠編號或 None。"""
        L = self.S[k]['stops']; near = lambda s: km(la, lo, s[2], s[3]) <= AREA_KM
        if k in at: return at[k] if near(L[at[k]]) else None
        for i in range(len(L) - 1, 0, -1):
            if L[i - 1][0] <= t:
                return i - 1 if L[i - 1][1] < t < L[i][0] and (L[i][0] - L[i - 1][1]).total_seconds() <= REBERTH_H * 3600 and near(L[i - 1]) and near(L[i]) else None
        return None

    def _follow(self, m, t, at):
        """更新成員 m 到 t 時刻：還在原地就更新停靠編號；已離開就標 gone，停靠編號留在離開前的最後一個泊位。"""
        L = self.S[m['key']]['stops']; i = self._stay(m['key'], t, m['lat'], m['lon'], at)
        if i is not None: m['stop'] = i; return
        i = m['stop']
        while i + 1 < len(L) and L[i + 1][0] <= t and (L[i + 1][0] - L[i][1]).total_seconds() <= REBERTH_H * 3600 and km(m['lat'], m['lon'], L[i + 1][2], L[i + 1][3]) <= AREA_KM: i += 1
        m['stop'] = i; m['gone'] = True

    def episodes(self, t0, t1):
        """t0 至 t1 的每一次集結。每筆：start 開始、end 結束（進行中為 t1）、over（None 進行中／left 原成員離開／expired 滿 14 天）、g 最高分時的集結、
        M 原成員 {鍵: 紀錄}（stop 隨換泊位更新）、level 到達過的最高等級。"""
        A = []; R = []
        for t in self._times(T(t0), T(t1)):
            at = self.berthed(t)
            for e in list(A):
                here = 0
                for k, m in e['M'].items():
                    i = self._stay(k, t, m['lat'], m['lon'], at) if not m.get('gone') else None
                    if i is None: m['gone'] = True                          # 離開後再回來算新的抵達，不接續
                    else: m['stop'] = i; here += 1
                over = 'left' if here < 2 else 'expired' if (t - e['start']).total_seconds() > STAY_DAYS * 86400 else None
                if over: e['over'] = over; e['end'] = min(t, e['start'] + dt.timedelta(days=STAY_DAYS)); A.remove(e)
                else: e['end'] = t
            for g in self.groups(t, WATCH):
                ks = {m['key']: m['stop'] for m in g['ships']}
                E = [e for e in A if any(k in ks and not m.get('gone') for k, m in e['M'].items())]
                if not E:
                    if any(e['over'] == 'expired' and all(k in at and self.S[k]['stops'][at[k]][0] <= e['end'] for k in ks) and any(k in e['M'] and not e['M'][k].get('gone') and e['M'][k]['stop'] == i for k, i in ks.items()) for e in R): continue   # 已滿 14 天、之後沒有新船抵達：不重新起算
                    e = dict(start=t, end=t, over=None, g=g, M={}, level=g['level']); A.append(e); R.append(e)
                else:
                    e = E[0]
                    for q in E[1:]:                                       # 兩組併成一組：併入較早開始的
                        for k, m in q['M'].items(): e['M'].setdefault(k, m)
                        A.remove(q); R.remove(q)
                        if (q['level'] == 'high', q['g']['score']) > (e['level'] == 'high', e['g']['score']): e['g'] = q['g']; e['level'] = q['level']
                for m in g['ships']:
                    if m['key'] not in e['M'] or e['M'][m['key']].get('gone'): e['M'][m['key']] = dict(m)
                if (g['level'] == 'high', g['score']) > (e['level'] == 'high', e['g']['score']): e['g'] = g; e['level'] = g['level']
        return R

    def _card(self, e, M, **kw):
        """把名單 M 整理成輸出；等級與分數用這一次到達過的最高值。"""
        g = self._pack(T(e['g']['time']), e['g']['score'], sum(m['new'] for m in M), [dict(m, _r=m['rarity']) for m in M], HIGH if e['level'] == 'high' else 0.0)
        for m in g['ships']: m.pop('gone', None)
        return dict(g, level=e['level'], level_text=LEVEL_TEXT[e['level']], since=iso(e['start']), **kw)

    def _left(self, e, until):
        return self.left(dict(ships=list(e['M'].values())), until)

    def history(self, t0=None, t1=None, E=None):
        """歷年的集結（含進行中的），名單為最高分當時的船。"""
        if E is None:
            A = [s[0] for x in self.S.values() for s in x['stops'][:1]]; B = [max(s[1] for s in x['stops']) for x in self.S.values() if x['stops']]
            if not A: return []
            t0 = T(t0) if t0 else min(A); t1 = T(t1) if t1 else max(B); E = self.episodes(t0, t1)
        out = []
        for e in E:
            L = self._left(e, T(t1)); o = 'departed' if L else e['over'] or 'ongoing'
            out.append(dict(e['g'], level=e['level'], level_text=LEVEL_TEXT[e['level']], since=iso(e['start']), start=iso(e['start'])[:10], end=iso(e['end'])[:10], end_at=iso(e['end']), days=(e['end'].date() - e['start'].date()).days + 1,
                            peak=e['g']['time'][:10], left=L, outcome=o, outcome_text={'departed': '一起出港', 'left': '陸續離開', 'expired': f'滿 {STAY_DAYS} 天仍在原地，改列歷史', 'ongoing': '集結中'}[o]))
        return out

    # ---------------------------------------------------------- 目前
    def evaluate(self, now, history=None):
        """(目前顯示的集結, 更新後的歷史)。history：先前算好的歷年紀錄；最近 30 天內開始的以這次重推的為準。"""
        now = T(now); cut = now - dt.timedelta(days=RECENT_DAYS)
        E = [e for e in self.episodes(now - dt.timedelta(days=REPLAY_DAYS), now) if e['start'] >= cut]
        H = [h for h in history or [] if h['since'] < iso(cut)] + self.history(t1=now, E=E); out = []; at = self.berthed(now)
        for e in E:
            L = self._left(e, now); sim = lambda lv: last_similar(H, e['start'], lv)
            if L and (now - T(L['at'])).total_seconds() <= KEEP_H * 3600:
                M = [m for m in e['M'].values() if m['key'] in L['keys'] or self.S[m['key']]['stops'][m['stop']][1] >= T(L['at']) or (m['key'] in at and not m.get('gone'))]
                out.append(self._card(e, M, state='departed', state_text='已一起出港', left=L, days_gathered=None, gone=[], score_now=None, last_similar=sim(e['level'])))
            if e['over'] == 'left':                                      # 這一次已結束：剩下的船用現在的停靠狀態重判，不能停在結束當時
                for m in e['M'].values():
                    if not m.get('gone'): self._follow(m, now, at)
            end = lambda m: self.S[m['key']]['stops'][m['stop']][1]
            W = [m for m in e['M'].values() if m.get('gone') and (now - end(m)).total_seconds() <= WATCH_H * 3600 and end(m) <= now]        # 剛離開：先留在名單上觀察有沒有第二艘
            if e['over'] == 'left' and W: W = [m for m in e['M'].values() if m.get('gone')]              # 結束後列出全部離開的船與時間
            if e['over'] == 'left' and W:                                 # 已經下架過（中間超過觀察期沒有船離開）就不再出現
                X = sorted(x for x in map(end, W) if x >= e['end'] - dt.timedelta(minutes=2))
                if any((b - a).total_seconds() > WATCH_H * 3600 for a, b in zip(X, X[1:])): W = []
            if e['over'] == 'expired' or L or (e['over'] and not W): W = []
            if (e['over'] or sum(not m.get('gone') for m in e['M'].values()) < 2) and not W: continue
            M = [m for m in e['M'].values() if not m.get('gone')]; names = {m['key'] for m in M}
            for k, i in sorted(at.items()):                              # 之後才來、還沒讓分數達標的船也列入名單
                s = self.S[k]['stops'][i]
                if k not in names and all(km(s[2], s[3], m['lat'], m['lon']) <= AREA_KM for m in M): M.append(self._member(k, i, max(s[0], e['start']) if s[0] <= now else now))
            for m in W: m['departed'] = iso(end(m)); M.append(m)
            for m in M:                                                  # 換過泊位：位置用現在的，抵達時間用原來的
                s = self.S[m['key']]['stops'][m['stop']]; m.update(lat=round(s[2], 4), lon=round(s[3], 4), port=port_label(s[4], s[2], s[3], self.pz))
            gone = [dict(name=m['name'], key=m['key'], departed=iso(self.S[m['key']]['stops'][m['stop']][1])) for m in e['M'].values() if m.get('gone') and not any(m is w for w in W)]
            R = [(self.rare(m['key'], now, m['lat'], m['lon'])[0] or 0.0, (now - T(m['arrived'])).total_seconds() <= NEW_DAYS * 86400) for m in M]
            d = int((now - e['start']).total_seconds() // 86400)
            tx = f'已集結 {d} 天' if d else '已集結未滿 1 天'
            out_all = bool(W) and len(W) == len(e['M'])
            if out_all: tx = f'原集結的 {len(W)} 艘都已離開（不是一起出港）'
            elif W: tx += f"・{'一' if len(W) == 1 else len(W)}艘已離開，觀察中"
            out.append(self._card(e, M, state='left' if out_all else 'watching' if W else 'gathered', state_text=tx, left=None, days_gathered=d, gone=gone,
                                  score_now=round(sum(r for r, _ in R) * sum(f for _, f in R) / len(R), 1), last_similar=sim(e['level'])))
        return sorted(out, key=lambda g: (g['level'] != 'high', -g['score'])), H


def reasons(M):
    n = len(M); out = []
    for m in M:
        if m['insufficient']: out.append(f"{m['name']}：歷史資料不足（過去半年只有 {m['days_total']} 天停靠紀錄），不列入評分"); continue
        half = m['days_near'] * 2 >= m['days_total']
        out.append(f"{m['name']}：過去半年 {m['days_near']} 天停在這一帶" + ('，平常就常在這裡' if half else f"，平常多在{m['usual']}" if m['usual'] else ''))
    A = [T(m['arrived']) for m in M]; new = sum((max(A) - a).total_seconds() <= NEW_DAYS * 86400 for a in A)
    if new == n: out.append(f'{n} 艘都在 {NEW_DAYS} 天內陸續抵達')
    elif new > 1: out.append(f'{n} 艘中有 {new} 艘在 {NEW_DAYS} 天內陸續抵達')
    u = list(dict.fromkeys(m['unit'] for m in M if m['unit']))
    if len(u) > 1: out.append('分屬不同單位（' + '、'.join(u) + '）')
    return out


def last_similar(history, ref, level):
    """ref 之前最近一次集結（先找同等級以上，沒有再找留意）；目前這一次（結束在 2 天內）不算。"""
    H = [h for h in history or [] if (T(str(ref)[:10] + 'T00:00' if not isinstance(ref, dt.datetime) else ref).date() - dt.date.fromisoformat(h['end'])).days > 2]
    if not H: return None
    S = [h for h in H if level != 'high' or h['level'] == 'high'] or H
    h = max(S, key=lambda h: h['end'])
    return dict(date=h['peak'], score=h['score'], level=h['level'], level_text=h['level_text'], place=h['place'], n=h['n'], time=h.get('time'))


def approach(dist_dep, dist_now, dist_prev=None, min_km=10.0):
    """出港後是否朝台灣方向接近（公里）：比出港處近 min_km 以上，且沒有正在遠離。"""
    if dist_dep is None or dist_now is None: return False
    return dist_now <= dist_dep - min_km and (dist_prev is None or dist_now <= dist_prev + 2.0)
