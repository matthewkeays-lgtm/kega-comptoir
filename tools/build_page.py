#!/usr/bin/env python3
"""Daily rebuild of the locked service counter page (index.html).

Usage (password only through the environment, never on the command line):
  PAGE_PASSWORD=... python3 -I tools/build_page.py --orders ORDERS --lots LOTS --date YYYY-MM-DD [--page index.html] [--check-only]

ORDERS: the "Commandes en suspens" report (fixed-width UTF-16 .txt as emailed by Ogasys, or .xlsx).
LOTS:   the "Analyse des numeros de lots / series" report (.xlsx as emailed, or fixed-width .txt).

What it does:
 1. Unlocks the current page with PAGE_PASSWORD (AES-GCM, PBKDF2-SHA256 600000 iterations,
    same as the page's own unlock code) and keeps its layout and supplier list.
 2. Lists every special-order lot with stock on hand (Qte En Main > 0), in report order,
    joined to its customer order by lot number (ProdNoSerie).
 3. Runs sanity checks and stops with "ERROR: ..." (exit 1) before writing anything if a
    report looks wrong, so a bad report never replaces a good page.
 4. Locks the new page with a fresh salt and IV, writes index.html, unlocks it again to prove
    the password opens it, and checks no customer name or phone number is readable in it.
Prints one summary line with counts only (no customer data).
"""
import argparse, base64, datetime as dt, json, os, re, sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITER = 600000
CALLED = 'Client appelé-Produit reçu'
NO_DESC = 'Article sans description'
ORDER_COLS = ['Client', 'B/A Client', 'Commande', 'Produit', 'Suivit Desc.', 'Livr_Tel', 'CommisComplet', 'ProdNoSerie']
LOT_COLS = ['Produit', 'No lot / série', 'Desc Lot / Ser', 'Qté En Main', 'B/A', 'No Fourn', 'Date Réception']


class Stop(Exception):
    pass


# ---------- password and lock ----------
def password():
    pw = os.environ.get('PAGE_PASSWORD', '')
    if not pw:
        raise Stop('PAGE_PASSWORD is not set.')
    return re.sub(r'[\s-]', '', pw.lower())  # same normalisation as the page's unlock form


def key(pw, salt):
    return PBKDF2HMAC(hashes.SHA256(), 32, salt, ITER).derive(pw.encode())


SIC = re.compile(r'const S="([^"]+)",I="([^"]+)",C="([^"]+)"')


def unlock(shell, pw):
    m = SIC.search(shell)
    if not m or f'N={ITER}' not in shell:
        raise Stop('index.html is not the locked page (lock code not found).')
    s, i, c = (base64.b64decode(x) for x in m.groups())
    try:
        return AESGCM(key(pw, s)).decrypt(i, c, None).decode('utf-8')
    except Exception:
        raise Stop('The password does not open the current page.')


def lock(shell, plain, pw):
    s, i = os.urandom(16), os.urandom(12)
    c = AESGCM(key(pw, s)).encrypt(i, plain.encode('utf-8'), None)
    b = lambda x: base64.b64encode(x).decode()
    out, n = SIC.subn(lambda m: f'const S="{b(s)}",I="{b(i)}",C="{b(c)}"', shell, count=1)
    if n != 1:
        raise Stop('Could not place the locked data in the page.')
    return out


# ---------- report readers ----------
def read_fixed_width(path):
    raw = open(path, 'rb').read()
    for enc in ('utf-16', 'utf-8-sig', 'cp1252'):
        try:
            text = raw.decode(enc)
            if 'Ent.' in text[:200]:
                break
        except UnicodeDecodeError:
            continue
    else:
        raise Stop(f'Cannot read {os.path.basename(path)} (unknown text encoding).')
    lines = text.splitlines()
    if '\t' in lines[0]:
        head = [h.strip() for h in lines[0].split('\t')]
        return [dict(zip(head, (v.strip() for v in l.split('\t')))) for l in lines[1:] if l.strip()]
    cols = list(re.finditer(r'\S+(?: \S+)*', lines[0]))
    starts = [m.start() for m in cols] + [None]
    head = [m.group() for m in cols]
    return [{head[k]: l[starts[k]:starts[k + 1]].strip() for k in range(len(head))}
            for l in lines[1:] if l.strip()]


def read_xlsx(path):
    import openpyxl, warnings
    warnings.filterwarnings('ignore')
    ws = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
    it = ws.iter_rows(values_only=True)
    head = [str(h).strip() if h is not None else '' for h in next(it)]
    return [dict(zip(head, r)) for r in it if any(v not in (None, '') for v in r)]


def read_report(path, need, name):
    if not os.path.isfile(path):
        raise Stop(f'{name} file not found.')
    with open(path, 'rb') as f:
        zip_file = f.read(2) == b'PK'
    rows = read_xlsx(path) if zip_file else read_fixed_width(path)
    missing = [c for c in need if not rows or c not in rows[0]]
    if missing:
        raise Stop(f'{name} report format changed: missing column(s) {", ".join(missing)}.')
    return rows


# ---------- value helpers ----------
def s(v):
    return '' if v is None else str(v).strip()


def iso(v):
    if isinstance(v, (dt.date, dt.datetime)):
        return v.strftime('%Y-%m-%d')
    v = s(v)
    m = re.match(r'(\d{4})[-/](\d\d)[-/](\d\d)', v)
    if m:
        return '-'.join(m.groups())
    m = re.match(r'(\d\d)[-/](\d\d)[-/](\d{4})', v)
    return f'{m[3]}-{m[2]}-{m[1]}' if m else ''


def last_date(v):
    """Lot reports list every reception ("2026/10/28, 2026/11/03"): keep the latest."""
    if isinstance(v, (dt.date, dt.datetime)):
        return iso(v)
    return max([iso(p) for p in s(v).split(',')] + [''])


def num(v):
    if isinstance(v, (int, float)):
        f = float(v)
    else:
        t = s(v).replace('\xa0', '').replace(' ', '').replace(',', '.')
        try:
            f = float(t)
        except ValueError:
            return 0
    return int(f) if f == int(f) else f


def tel(v):
    d = re.sub(r'\D', '', s(v))
    if len(d) == 11 and d[0] == '1':
        d = d[1:]
    return f'{d[:3]} {d[3:6]}-{d[6:]}' if len(d) == 10 else s(v)


def title_if_caps(v):
    v = s(v)
    return v.title() if v and v == v.upper() and re.search('[A-Z]', v) else v


def customer(v):
    return title_if_caps(re.sub(r'^\d+\s+', '', s(v)))


def clerk(v):
    m = re.match(r'(\d+)\s+(.*)', s(v))
    return f'{title_if_caps(m[2])} ({m[1]})' if m else title_if_caps(v)


# ---------- build ----------
def build_rows(orders, lots, sup):
    by_lot = {}
    for o in orders:
        k = s(o.get('ProdNoSerie'))
        if k:
            by_lot.setdefault(k, []).append(o)
    rows = []
    for x in lots:
        if num(x.get('Qté En Main')) <= 0:
            continue
        lot = s(x['No lot / série'])
        if not lot:
            continue
        desc = s(x['Desc Lot / Ser'])
        if not desc or desc == 'COMMANDE SPECIALE':
            desc = NO_DESC
        fourn = s(x['No Fourn']).lstrip('0')
        r = {'cust': '', 'tel': '', 'ord': '', 'ref': '', 'clk': '', 'lot': lot, 'desc': desc,
             'qty': num(x['Qté En Main']), 'res': 0, 'date': last_date(x['Date Réception']),
             'po': re.sub(r'\s*\(.*\)$', '', s(x['B/A'])),
             'sup': sup.get(fourn, f'Fournisseur {fourn}' if fourn else '')}
        if lot in by_lot:
            o = by_lot[lot][0]
            if r['desc'] == NO_DESC:
                d = re.sub(r'^\S+\s+', '', s(o['Produit']))
                if d and d != 'COMMANDE SPECIALE':
                    r['desc'] = d
            r.update(cust=customer(o['Client']), tel=tel(o['Livr_Tel']), ord=s(o['Commande']),
                     ref=s(o['B/A Client']), clk=clerk(o['CommisComplet']),
                     res=1 if s(o['Suivit Desc.']) == CALLED else 2)
        rows.append(r)
    return rows


def sanity(orders, lots, rows, prev_rows):
    spe = [x for x in lots if s(x.get('Produit')) == 'SPE']
    if len(lots) < 500 or len(spe) < 100:
        raise Stop(f'Lot report looks incomplete ({len(lots)} lines, {len(spe)} special orders).')
    if len(orders) < 20:
        raise Stop(f'Order report looks incomplete ({len(orders)} lines).')
    nums = [s(o['Commande']) for o in orders if s(o['Commande'])]
    if sum(bool(re.fullmatch(r'\d+(-\d+)?', n)) for n in nums) < 0.95 * max(len(nums), 1):
        raise Stop('Order report columns are not lining up (order numbers unreadable).')
    lots_ok = [s(o['ProdNoSerie']) for o in orders if s(o['ProdNoSerie'])]
    if any(not re.fullmatch(r'[A-Za-z0-9-]+', v) for v in lots_ok):
        raise Stop('Order report columns are not lining up (lot numbers unreadable).')
    if not rows:
        raise Stop('No special order with stock on hand: the lot report looks wrong.')
    undated = [r for r in rows if not r['date']]
    if len(undated) > max(5, 0.2 * len(rows)):
        raise Stop(f'{len(undated)} of {len(rows)} items have no readable reception date.')
    if prev_rows:
        # lots stay listed in the lot report even after they leave the store (stock 0),
        # so a lot from yesterday's page that is missing from the report means a cut report
        in_report = {s(x.get('No lot / série')) for x in lots}
        lost = [r['lot'] for r in prev_rows if r['lot'] not in in_report]
        if len(lost) > 2:
            raise Stop(f'{len(lost)} lots from yesterday\'s page are missing from the lot report. '
                       'Page left unchanged; the report looks cut off.')
        kept = len({r['lot'] for r in rows} & {r['lot'] for r in prev_rows})
        if len(prev_rows) >= 20 and kept < 0.6 * len(prev_rows):
            raise Stop(f'Only {kept} of yesterday\'s {len(prev_rows)} items are still listed. '
                       'Page left unchanged; check the lot report.')
        prev_m = sum(1 for r in prev_rows if r['ord'])
        new_m = sum(1 for r in rows if r['ord'])
        if prev_m >= 10 and new_m < 0.5 * prev_m:
            raise Stop(f'Only {new_m} items matched a customer order (yesterday {prev_m}). '
                       'Page left unchanged; check the order report.')


DATA = re.compile(r'(<script[^>]*id="data"[^>]*>)(.*?)(</script>)', re.S)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--orders', required=True)
    ap.add_argument('--lots', required=True)
    ap.add_argument('--date', required=True, help='today in Toronto, YYYY-MM-DD')
    ap.add_argument('--page', default='index.html')
    ap.add_argument('--check-only', action='store_true', help='build and check, do not write')
    a = ap.parse_args()
    if not re.fullmatch(r'\d{4}-\d\d-\d\d', a.date):
        raise Stop('--date must be YYYY-MM-DD.')
    pw = password()
    shell = open(a.page, encoding='utf-8').read()
    plain = unlock(shell, pw)
    m = DATA.search(plain)
    if not m:
        raise Stop('Data block not found in the current page.')
    prev = json.loads(m.group(2))
    if a.date < prev.get('asof', ''):
        raise Stop(f'Page is already dated {prev["asof"]}, later than {a.date}.')
    orders = read_report(a.orders, ORDER_COLS, 'Order')
    lots = read_report(a.lots, LOT_COLS, 'Lot')
    rows = build_rows(orders, lots, prev['sup'])
    sanity(orders, lots, rows, prev['rows'])
    data = {'asof': a.date, 'sup': prev['sup'], 'rows': rows}
    js = json.dumps(data, ensure_ascii=False).replace('</', '<\\/')
    new_plain = plain[:m.start(2)] + js + plain[m.end(2):]
    out = lock(shell, new_plain, pw)
    # proof: the password opens the new page and gives back exactly what we built
    if unlock(out, pw) != new_plain:
        raise Stop('Lock check failed.')
    if SIC.sub('', out) != SIC.sub('', shell):
        raise Stop('Page wrapper changed unexpectedly.')
    for r in rows:
        for v in (r['cust'], r['tel']):
            if len(v) >= 6 and v in out:
                raise Stop('Customer data visible in the locked page.')
    if not a.check_only:
        tmp = a.page + '.tmp'
        open(tmp, 'w', encoding='utf-8').write(out)
        os.replace(tmp, a.page)
    removed = len({r['lot'] for r in prev['rows']} - {r['lot'] for r in rows})
    added = len({r['lot'] for r in rows} - {r['lot'] for r in prev['rows']})
    calls = sum(r['res'] == 2 for r in rows)
    print(f'OK {a.date}: {len(rows)} items ({added} new, {removed} gone), {calls} customers to call'
          + (' [check only, not written]' if a.check_only else ''))


if __name__ == '__main__':
    try:
        main()
    except Stop as e:
        print('ERROR: ' + str(e))
        sys.exit(1)
