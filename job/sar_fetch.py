"""Write live/sar.json now (the 6-hourly job/daily.py run also puts the same summary in live/latest.json, key "sar").
Usage: python3 job/sar_fetch.py <repo_dir>   (needs the Global Fishing Watch token, injected by the network proxy)"""
import datetime as dt, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import daily

if __name__ == '__main__':
    repo = sys.argv[1] if len(sys.argv) > 1 else '.'
    S = daily.sar_summary(dt.datetime.now(dt.timezone.utc))
    json.dump(S, open(os.path.join(repo, 'live', 'sar.json'), 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print('sar.json', len(S['cells']), 'cells', S['months'], len(S['areas']), 'area-months')
