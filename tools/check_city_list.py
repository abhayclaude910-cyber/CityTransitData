"""Checks every feed link in agencies.json and repairs the broken ones from the Mobility Database catalog.

Rules: a link is changed only when the current one does not give a zip file and the replacement does.
No city is ever added or removed. Problems that cannot be repaired are listed in city_list_report.md.
Usage: python tools/check_city_list.py [--dry-run] [--only id,id]
"""
import argparse, csv, datetime, io, json, sys, threading, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

CATALOG = 'https://files.mobilitydatabase.org/feeds_v2.csv'
MAX_CHANGES = 150  # more than this in one run means something is wrong: change nothing
UA = {'User-Agent': 'CityListCheck/1.0'}
_hosts, _lock = {}, threading.Lock()


def host_slot(url):
    host = urllib.parse.urlsplit(url).netloc
    with _lock:
        return _hosts.setdefault(host, threading.Semaphore(3))


def is_zip(url, tries=2):
    """True when the link really starts a zip file."""
    if not url.startswith('http'):
        return False
    for attempt in range(tries):
        try:
            with host_slot(url):
                with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=45) as r:
                    return r.read(4) == b'PK\x03\x04'
        except Exception:
            if attempt + 1 < tries:
                time.sleep(5)
    return False


def candidates(entry, catalog):
    """Replacement links for a broken entry, best first."""
    row = catalog.get(entry['id'])
    rows = [row] if row else []
    for target in (row or {}).get('redirect.id', '').split('|'):
        if target.strip() in catalog:
            rows.insert(0, catalog[target.strip()])
    urls = []
    for r in rows:
        if r.get('urls.authentication_type', '') in ('', '0'):
            urls.append(r.get('urls.direct_download', ''))
    urls += [r.get('urls.latest', '') for r in rows]  # the catalog's own copy, last resort
    return [u for i, u in enumerate(urls) if u and u != entry['static'] and u not in urls[:i]]


def check(entry, catalog):
    if is_zip(entry['static']):
        return entry['id'], True, None
    return entry['id'], False, next((u for u in candidates(entry, catalog) if is_zip(u)), None)


def public(url):
    return url.split('?')[0]  # keep query tokens out of the report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--only', default='')
    args = ap.parse_args()

    raw = open('agencies.json', encoding='utf-8', newline='').read()
    cities = json.loads(raw)
    with urllib.request.urlopen(urllib.request.Request(CATALOG, headers=UA), timeout=120) as r:
        catalog = {row['id']: row for row in csv.DictReader(io.StringIO(r.read().decode('utf-8')))}

    wanted = set(filter(None, args.only.split(',')))
    todo = [c for c in cities if not wanted or c['id'] in wanted]
    with ThreadPoolExecutor(24) as pool:
        results = list(pool.map(lambda c: check(c, catalog), todo))

    by_id = {c['id']: c for c in cities}
    repaired = [(i, by_id[i]['static'], new) for i, ok, new in results if not ok and new]
    broken = [i for i, ok, new in results if not ok and not new]
    working = sum(ok for _, ok, _ in results)
    too_many = len(repaired) > MAX_CHANGES or working < len(todo) / 2

    lines = ['# City list check', '', f'Run: {datetime.date.today()}', '',
             f'- Checked: {len(todo)}', f'- Working: {working}', f'- Repaired: {0 if too_many else len(repaired)}',
             f'- Broken, no replacement found: {len(broken)}', '']
    if too_many:
        lines += ['**Too many failures, so nothing was changed.** Look before trusting this run.', '']
    if repaired:
        lines += ['## Repaired links', ''] + [f'- {by_id[i]["name"]} (`{i}`): {public(old)} -> {public(new)}' for i, old, new in repaired] + ['']
    if broken:
        lines += ['## Still broken', ''] + [f'- {by_id[i]["name"]} (`{i}`): {public(by_id[i]["static"])}' for i in broken] + ['']
    report = '\n'.join(lines)
    print(report)

    if args.dry_run:
        return
    open('city_list_report.md', 'w', encoding='utf-8', newline='\n').write(report)
    if repaired and not too_many:
        for i, old, new in repaired:
            # Replace the text itself so the rest of the file stays exactly as it was.
            a, b = json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False)
            if a not in raw:
                a = a.replace('/', '\\/')
            assert a in raw, i
            raw = raw.replace(a, b)
        json.loads(raw)
        open('agencies.json', 'w', encoding='utf-8', newline='').write(raw)


if __name__ == '__main__':
    sys.exit(main())
