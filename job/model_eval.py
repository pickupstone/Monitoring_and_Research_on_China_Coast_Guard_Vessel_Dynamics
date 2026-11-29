"""Model status for the public site: how well the destination forecast does since it went live.

Usage: python3 job/model_eval.py <repo_dir>

Reads every committed version of live/latest.json (the 6-hourly comparison, from git history), follows each
voyage (ship + departure time) and, once the ship is back in port, compares the forecast made at departure
(the first snapshot of that voyage) with the zone where the ship actually loitered most. Also counts the daily
alerts in live/alerts.json. Writes live/model.json, merged with the offline backtest in job/model_card.json. job/db_to_live.py also
embeds the same document in live/latest.json (key "model"), so the 6-hourly publish carries it.
"""
import collections, datetime as dt, json, os, subprocess, sys


def snapshots(repo):
    out = subprocess.run(['git', '-C', repo, 'log', '--reverse', '--format=%H %cI', '--', 'live/latest.json'],
                         capture_output=True, text=True, check=True).stdout.split('\n')
    for ln in out:
        if not ln.strip(): continue
        h, t = ln.split(' ', 1)
        try:
            raw = subprocess.run(['git', '-C', repo, 'show', f'{h}:live/latest.json'], capture_output=True, text=True, check=True).stdout
            yield t, json.loads(raw)
        except (subprocess.CalledProcessError, ValueError):
            continue


def main_zone(act):
    act = [a for a in (act or []) if a and a[0]]
    return max(act, key=lambda a: a[1])[0] if act else None


def evaluate(repo):
    voy = {}                                   # (hull, dep) -> {first forecast, last act, done}
    for t, doc in snapshots(repo):
        pos = doc.get('positions') or {}
        for h, p in pos.items():
            pr = p.get('pred') or {}
            if p.get('state') == '出航' and p.get('dep'):
                k = (h, p['dep'])
                v = voy.setdefault(k, dict(h=h, dep=p['dep'], port=pr.get('port') or p.get('port'), season=pr.get('season'),
                                           top=[z for z, _ in (pr.get('top') or [])][:3], p1=(pr.get('top') or [[None, 0]])[0][1], act=None, done=False, seen=t))
                if pr.get('act'): v['act'] = pr['act']
            # back in port (or a new departure): every open voyage of this ship that started earlier is finished
            for k, v in voy.items():
                if k[0] == h and not v['done'] and (p.get('state') != '出航' or (p.get('dep') and p['dep'] != k[1])):
                    v['done'] = True; v['end'] = t
    done = [v for v in voy.values() if v['done'] and main_zone(v['act']) and v['top']]
    res = []
    for v in done:
        z = main_zone(v['act'])
        res.append(dict(h=v['h'], dep=v['dep'], port=v['port'], forecast=v['top'], actual=z, top1=z == v['top'][0], top3=z in v['top']))
    by = collections.defaultdict(lambda: [0, 0, 0])
    for r in res:
        b = by[r['actual']]; b[0] += 1; b[1] += r['top1']; b[2] += r['top3']
    n = len(res)
    live = dict(n=n, open=sum(1 for v in voy.values() if not v['done']),
                top1=round(sum(r['top1'] for r in res) / n, 3) if n else None, top3=round(sum(r['top3'] for r in res) / n, 3) if n else None,
                by_zone={z: dict(n=b[0], top1=round(b[1] / b[0], 2), top3=round(b[2] / b[0], 2)) for z, b in sorted(by.items(), key=lambda x: -x[1][0])},
                recent=sorted(res, key=lambda r: r['dep'], reverse=True)[:20])
    return live


def alerts_daily(repo):
    fn = os.path.join(repo, 'live', 'alerts.json')
    try: days = json.load(open(fn, encoding='utf-8'))
    except (OSError, ValueError): return []
    out = []
    for d in sorted(days, key=lambda d: d.get('date', '')):
        c = collections.Counter(int(a.get('level') or 0) for a in d.get('items') or [])
        out.append([d.get('date'), c[3], c[2], c[1]])
    return out


def main(argv):
    repo = argv[0] if argv else '.'
    card = json.load(open(os.path.join(repo, 'job', 'model_card.json'), encoding='utf-8'))
    live = evaluate(repo)
    bt = (card.get('backtest') or {}).get('test') or {}
    drift = dict(status='資料不足', note='上線後完成的航次少於 20 趟，還不足以判斷模型是否變鈍。')
    if live['n'] >= 20 and live['top3'] is not None and bt.get('top3'):
        gap = bt['top3'] - live['top3']
        drift = dict(status='需要重訓' if gap > 0.15 else '注意' if gap > 0.08 else '正常',
                     note=f"上線後前三名命中率 {live['top3']:.0%}，回測 {bt['top3']:.0%}（" + (f"低 {gap * 100:.0f} 個百分點" if gap > 0 else f"高 {-gap * 100:.0f} 個百分點") + "）。")
    doc = dict(updated=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M'), model=card, live=live, alerts_daily=alerts_daily(repo), drift=drift)
    os.makedirs(os.path.join(repo, 'live'), exist_ok=True)
    json.dump(doc, open(os.path.join(repo, 'live', 'model.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"model.json: {live['n']} finished voyages, top1 {live['top1']}, top3 {live['top3']}; drift {drift['status']}")
    return doc


if __name__ == '__main__':
    main(sys.argv[1:])
