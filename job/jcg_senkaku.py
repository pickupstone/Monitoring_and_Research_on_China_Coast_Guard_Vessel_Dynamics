"""Japan Coast Guard daily counts of China Coast Guard ships around the Senkaku Islands (釣魚台列嶼).

Usage: python3 job/jcg_senkaku.py <repo_dir> [first_year_month, default 2021-11]

Downloads the monthly PDFs of https://www.kaiho.mlit.go.jp/mission/senkaku/senkaku.html (data_R<era year>_<month>.pdf,
Reiwa era), reads the daily table (ships in the contiguous zone; of them, ships in the territorial sea) with
pdftotext -layout, and writes live/jcg_senkaku.json: {"source", "updated", "days": [[date, contiguous, territorial], ...]}.
Months already in the file are not downloaded again, except the latest two (still being updated)."""
import datetime as dt, json, os, re, subprocess, sys, tempfile, urllib.request

BASE = 'https://www.kaiho.mlit.go.jp/mission/senkaku/'


def reiwa(y): return y - 2018


def parse(text, y, m):
    """Daily rows of one month. The table has two blocks side by side (days 1-16 and 17-31)."""
    out = {}
    asof = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})\s*現在", text)          # the current month is filled in up to this day
    last = dt.date(y, int(asof.group(1)), int(asof.group(2))) if asof and int(asof.group(1)) == m else None
    for ln in text.splitlines():
        toks = [(mm.start(), int(mm.group())) for mm in re.finditer(r'(?<![\w.])\d{1,3}(?![\w.])', ln)]
        if not toks or re.search(r'[年月日隻現在のべ]', ln): continue
        if re.match(r'\s*R\d', ln): toks = [t for t in toks if t[0] > ln.index('R') + 6] if len(ln) > 8 else []
        half = 34
        for blk in ([t for t in toks if t[0] < half], [t for t in toks if t[0] >= half]):
            if not blk: continue
            d0x, day = blk[0]
            if not 1 <= day <= 31: continue
            rest = blk[1:]
            cz = next((v for x, v in rest if x - d0x < 14), 0)
            ts = next((v for x, v in rest if x - d0x >= 14), 0)
            try: d = dt.date(y, m, day)
            except ValueError: continue
            if last and d > last: continue
            out[d.isoformat()] = [cz, ts]
    return out


def fetch(y, m):
    url = f'{BASE}data_R{reiwa(y)}_{m}.pdf'
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (research data download)'})
    with urllib.request.urlopen(req, timeout=60) as r, tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as f:
        f.write(r.read()); fn = f.name
    try: return subprocess.run(['pdftotext', '-layout', fn, '-'], capture_output=True, text=True, check=True).stdout
    finally: os.remove(fn)


def main(argv):
    repo = argv[0]; first = argv[1] if len(argv) > 1 else '2021-11'
    fn = os.path.join(repo, 'live', 'jcg_senkaku.json')
    try: old = {d[0]: d[1:] for d in json.load(open(fn, encoding='utf-8'))['days']}
    except (OSError, ValueError, KeyError): old = {}
    today = dt.date.today(); y, m = map(int, first.split('-')); months = []
    while (y, m) <= (today.year, today.month):
        months.append((y, m)); m += 1
        if m > 12: y, m = y + 1, 1
    have = {d[:7] for d in old}
    for i, (y, m) in enumerate(months):
        ym = f'{y}-{m:02d}'
        if ym in have and i < len(months) - 2: continue
        try:
            got = parse(fetch(y, m), y, m)
        except Exception as e:
            print('skip', ym, e); continue
        for k in [k for k in old if k.startswith(ym)]: old.pop(k)
        old.update(got); print(ym, len(got), 'days')
    days = sorted([k] + v for k, v in old.items())
    os.makedirs(os.path.dirname(fn), exist_ok=True)
    json.dump(dict(source='海上保安庁「尖閣諸島周辺海域における中国海警局に所属する船舶等の動向」每月 PDF（日本時間，每日接続水域入域隻數；領海侵入為其內數）',
                   url=BASE + 'senkaku.html', updated=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M'), days=days),
              open(fn, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))
    print('jcg_senkaku.json', len(days), 'days')


if __name__ == '__main__':
    main(sys.argv[1:])
