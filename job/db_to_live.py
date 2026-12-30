"""Publish the private site's database (saved with ArtifactData out_dir) into the public site's live/ files.

Usage: python3 job/db_to_live.py <repo_dir> <export_dir>

<export_dir> is the out_dir given to ArtifactData reads, so it holds
  live/latest.json        - the "live" collection, doc "latest"
  alerts/<YYYY-MM-DD>.json - the "alerts" collection
  news/<YYYY-MM-DD>.json   - the "news" collection
Writes <repo_dir>/live/latest.json, live/alerts.json (newest 30 days) and live/news.json (newest 60 days).
Only the fields the public page uses are copied; anything else in a document is dropped."""
import datetime as dt, json, os, sys, glob

ALERT_KEYS = ('date', 'updated', 'data_end', 'count', 'items')
ALERT_ITEM = ('hull', 'name', 'ju', 'level', 'kind', 'text', 'lat', 'lon', 't')
NEWS_KEYS = ('date', 'updated', 'summary', 'items')
NEWS_ITEM = ('date', 'source', 'title', 'url', 'summary', 'tags', 'hulls')

def pick(d, keys): return {k: d[k] for k in keys if k in d}

def merge(fn, docs, keep):
    old = json.load(open(fn)) if os.path.exists(fn) else []
    by = {d.get('date'): d for d in old}
    for d in docs: by[d['date']] = d
    return sorted(by.values(), key=lambda d: d.get('date', ''), reverse=True)[:keep]

def main(repo, ex):
    live = os.path.join(repo, 'live'); os.makedirs(live, exist_ok=True); done = []; old = {}
    lf = os.path.join(ex, 'live', 'latest.json')
    if os.path.exists(lf):
        L = json.load(open(lf))
        if L.get('positions'):
            try: o = json.load(open(os.path.join(live, 'latest.json'), encoding='utf-8')); old = {k: o[k] for k in ('trend', 'trend_log', 'departures', 'findings') if o.get(k)}
            except (OSError, ValueError): pass
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from live_update import keep_departure                # ships at sea for longer than the fetch window: keep their last known departure
            keep_departure(os.path.join(live, 'latest.json'), L)
            json.dump(pick(L, ('updated', 'data_end', 'source', 'positions', 'sar')), open(os.path.join(live, 'latest.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
            done.append(f"latest.json {len(L['positions'])} positions, data_end {L.get('data_end')}")
    A = []
    for f in glob.glob(os.path.join(ex, 'alerts', '*.json')):
        d = json.load(open(f))
        if d.get('date'):
            d = pick(d, ALERT_KEYS); d['items'] = [pick(i, ALERT_ITEM) for i in d.get('items') or []]; A.append(d)
    if A:
        days = merge(os.path.join(live, 'alerts.json'), A, 30)
        json.dump(days, open(os.path.join(live, 'alerts.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
        done.append(f"alerts.json {len(days)} days, newest {days[0]['date']} ({days[0].get('count')} alerts)")
    N = []
    for f in glob.glob(os.path.join(ex, 'news', '*.json')):
        d = json.load(open(f))
        if d.get('date'):
            d = pick(d, NEWS_KEYS); d['items'] = [pick(i, NEWS_ITEM) for i in d.get('items') or []]; N.append(d)
    if N:
        days = merge(os.path.join(live, 'news.json'), N, 60)
        json.dump(days, open(os.path.join(live, 'news.json'), 'w'), ensure_ascii=False, separators=(',', ':'))
        done.append(f"news.json {len(days)} days, newest {days[0]['date']}")
    fn = os.path.join(live, 'latest.json'); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    def put(f, X):                                            # whole file or nothing
        with open(f + '.tmp', 'w', encoding='utf-8') as h: json.dump(X, h, ensure_ascii=False, separators=(',', ':'))
        os.replace(f + '.tmp', f)

    def derive():
        """Everything computed from the published files: departure alerts, model status, current groups."""
        n = []
        # departure alerts only for confirmed departures (departures.py)
        try:
            import departures
            af = os.path.join(live, 'alerts.json'); days = json.load(open(af, encoding='utf-8')); X = json.load(open(fn, encoding='utf-8')); D = X.get('departures') or old.get('departures')
            if D: X['departures'] = D; put(fn, X)
            put(af, departures.fix(days, X, json.load(open(os.path.join(repo, 'job', 'baseline.json'), encoding='utf-8'))['ships']))
        except Exception as e: print('departure alerts not checked:', e)
        # model status (forecast hits since going live, daily alert counts): live/model.json
        try:
            import model_eval; M = model_eval.main([repo])
            if M and os.path.exists(fn):                      # the scheduled publish commits latest.json: carry the model status in it
                X = json.load(open(fn, encoding='utf-8')); X['model'] = dict(M, live=dict(M['live'], recent=M['live']['recent'][:12])); put(fn, X)
        except Exception as e: print('model_eval skipped:', e)
        # current formations, group departures and research-ship company: latest.json "together"
        try:
            import together
            T = together.update(repo); X = json.load(open(fn, encoding='utf-8')); X['together'] = T; put(fn, X); n.append('together ' + ' '.join(f'{k} {v}' for k, v in T['counts'].items()))
        except Exception as e: print('together skipped:', e)
        return n
    now = derive()
    # weekly trend from confirmed events (trend_events.py): latest.json "trend", with later 7-day values in "trend_log"
    try:
        X = json.load(open(fn, encoding='utf-8'))
        tr, tl, dp, fd = (X.get(k) or old.get(k) for k in ('trend', 'trend_log', 'departures', 'findings'))
        end = X.get('data_end') or ''
        if end and end[11:13] < '23': end = (dt.date.fromisoformat(end[:10]) - dt.timedelta(1)).isoformat()      # last complete day
        if fd: X['findings'] = fd
        if tr: X['trend'], X['trend_log'] = tr, tl
        if tr or fd: put(fn, X)                              # keep the previous trend first: the update below can fail or be stopped
        if X.get('positions') and end and not (tr and dp and fd and fd.get('end') == end[:10] and (tr.get('coastguard') or {}).get('end') == dp.get('end') == end[:10] and 'detail' in tr['coastguard']):
            try:
                import trend_events
                v, tl, dp, fd = trend_events.update(repo, end[:10], tl, fd)
                X['trend'], X['trend_log'], X['departures'] = dict(coastguard=v), tl, dp
                if fd: X['findings'] = fd
                put(fn, X); done.append('trend to ' + v['end']); now = derive()
            except Exception as e: print('trend not updated, previous one kept:', str(e)[:200])
    except (OSError, ValueError) as e: print('trend skipped:', e)
    done += now
    print('; '.join(done) or 'nothing to publish')

if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
