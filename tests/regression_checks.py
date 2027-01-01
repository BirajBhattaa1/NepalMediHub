#!/usr/bin/env python3
r"""Regression checks for Nepal MediHub. Python 3.8+, standard library only.

Everything goes through the web pages, like a browser would. The eSewa and Khalti SERVERS
are simulated: this script signs eSewa callbacks with the public sandbox test key and answers
the eSewa and Khalti requests itself. It is NOT evidence that a real sandbox payment works.

Use a separate test database, because the checks create users, products and orders.
Terminal 1 (PowerShell, in the project folder):
    $env:ConnectionStrings__DefaultConnection="Server=(localdb)\MSSQLLocalDB;Database=NepalMediHubTest;Trusted_Connection=True;MultipleActiveResultSets=true;TrustServerCertificate=True"
    $env:Esewa__StatusUrl="http://127.0.0.1:9099/status"
    $env:Khalti__BaseUrl="http://127.0.0.1:9099/khalti/"
    $env:Khalti__SecretKey="simulated-key"
    dotnet run --launch-profile https
Terminal 2 (in the project folder):
    python tests/regression_checks.py
The run takes about a minute and a half (one check waits 65 seconds). Close terminal 1 afterwards,
so that the settings above do not stay active. To repeat a run, restart the site first.
"""
import argparse, base64, hashlib, hmac, html, http.client, json, random, re, ssl, struct, threading, time, urllib.parse as U
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ap = argparse.ArgumentParser()
ap.add_argument('--base', default='https://localhost:7080')
ap.add_argument('--settings', default='appsettings.Development.json')
ap.add_argument('--status-port', type=int, default=9099)
ap.add_argument('--json')
a = ap.parse_args()
BASE = U.urlparse(a.base)
KEY = json.load(open(a.settings, encoding='utf-8-sig'))['Esewa']['SecretKey']
ADMIN = ('admin@nepalmedihub.local', 'Admin@123')
CUST = ('customer@nepalmedihub.local', 'Customer@123')
RUN = random.randrange(10**8, 10**9)
results = []

# ---- simulated eSewa status endpoint --------------------------------------
GATE = {'mode': 'down'}            # 'down' => 503, otherwise the status text returned
class Status(BaseHTTPRequestHandler):
    def do_GET(self):
        if GATE['mode'] == 'down':
            self.send_response(503); self.end_headers(); return
        body = json.dumps({'status': GATE['mode']}).encode()
        self.send_response(200); self.send_header('Content-Type', 'application/json'); self.end_headers(); self.wfile.write(body)
    def do_POST(self):             # simulated Khalti: initiate and lookup
        d = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}') if self.headers.get('Content-Length') else json.loads(self.chunked())
        code, out = khalti(self.path, self.headers.get('Authorization'), d); body = json.dumps(out).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json'); self.end_headers(); self.wfile.write(body)
    def chunked(self):
        out = b''
        while n := int(self.rfile.readline().strip() or b'0', 16): out += self.rfile.read(n); self.rfile.readline()
        self.rfile.readline(); return out
    def log_message(self, *x): pass
K = {'mode': 'up', 'pay': {}, 'sent': []}      # mode 'down' => 503, 'badkey' => 401
def khalti(path, auth, d):
    if K['mode'] == 'down': return 503, {}
    if K['mode'] == 'badkey' or auth != 'Key simulated-key': return 401, {'detail': 'Invalid token.', 'status_code': 401}
    if path.endswith('/epayment/initiate/'):
        K['sent'].append(d)
        if type(d.get('amount')) is not int or d['amount'] < 1000 or not all(d.get(k) for k in ('return_url', 'website_url', 'purchase_order_id', 'purchase_order_name')): return 400, {'error_key': 'validation_error'}
        p = 'P' + str(random.random())[2:]; K['pay'][p] = {'pidx': p, 'total_amount': d['amount'], 'status': 'Initiated', 'transaction_id': None, 'fee': 0, 'refunded': False}
        return 200, {'pidx': p, 'payment_url': f'https://test-pay.khalti.com/?pidx={p}', 'expires_at': '2030-01-01T00:00:00+05:45', 'expires_in': 1800}
    p = K['pay'].get(d.get('pidx'))
    if not p: return 404, {'detail': 'Not found.', 'error_key': 'validation_error'}
    return (400 if p['status'] in ('Expired', 'User canceled') else 200), p
srv = ThreadingHTTPServer(('127.0.0.1', a.status_port), Status); srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()

# ---- tiny browser -----------------------------------------------------------
CTX = ssl._create_unverified_context()   # local development certificate
_ip = [random.randrange(2, 200)]
class R:
    def __init__(s, code, headers, body): s.code, s.h, s.body = code, headers, body; s.text = body.decode('utf-8', 'replace'); s.loc = headers.get('Location') or ''
class Browser:
    """Each browser uses its own loopback address so rate limits are counted separately."""
    def __init__(s, fixed=False): s.fixed = fixed; s.move(); s.jar = {}
    def move(s): _ip[0] += 1; s.ip = f'127.0.{random.randrange(1,250)}.{_ip[0]%250+1}'
    def req(s, method, path, body=None, headers=None, scheme=None, port=None):
        h = dict(headers or {})
        if not s.fixed: s.move()
        if s.jar: h['Cookie'] = '; '.join(f'{k}={v}' for k, v in s.jar.items())
        cls = http.client.HTTPSConnection if (scheme or BASE.scheme) == 'https' else http.client.HTTPConnection
        kw = {'context': CTX} if cls is http.client.HTTPSConnection else {}
        c = cls('127.0.0.1', port or BASE.port, timeout=40, source_address=(s.ip, 0), **kw)
        h.setdefault('Host', BASE.netloc if not port else f'localhost:{port}')
        c.request(method, path, body, h); r = c.getresponse(); data = r.read()
        for k, v in r.getheaders():
            if k.lower() == 'set-cookie':
                n, val = v.split(';')[0].split('=', 1)
                if 'expires=thu, 01 jan 1970' in v.lower(): s.jar.pop(n, None)
                else: s.jar[n] = val
        out = R(r.status, r.headers, data); c.close(); return out
    def get(s, path): return s.req('GET', path)
    def token(s, page):
        m = re.search(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"', s.get(page).text); return m.group(1) if m else ''
    def post(s, path, form, page=None, token=True, headers=None):
        f = dict(form)
        if token: f['__RequestVerificationToken'] = s.token(page or path)
        return s.req('POST', path, U.urlencode(f), {'Content-Type': 'application/x-www-form-urlencoded', **(headers or {})})
    def upload(s, path, form, fname, blob):
        f = dict(form); f['__RequestVerificationToken'] = s.token(path); b = 'X' + str(random.random())[2:]
        body = b''.join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in f.items())
        body += f'--{b}\r\nContent-Disposition: form-data; name="ImageFile"; filename="{fname}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode() + blob + f'\r\n--{b}--\r\n'.encode()
        return s.req('POST', path, body, {'Content-Type': f'multipart/form-data; boundary={b}'})
    def login(s, who): return s.post('/Account/Login', {'Email': who[0], 'Password': who[1], 'RememberMe': 'false'})

def check(cid, title, fn):
    try: r = fn(); ok, note = r if isinstance(r, tuple) else (r, '')
    except Exception as e: ok, note = False, f'{type(e).__name__}: {e}'
    results.append({'id': cid, 'title': title, 'pass': bool(ok), 'note': str(note)[:200]})
    print(('PASS ' if ok else 'FAIL ') + f'{cid:6} {title}' + (f'  [{str(note)[:170]}]' if note else ''), flush=True)

# ---- helpers ----------------------------------------------------------------
admin, cust = Browser(), Browser()
plain = lambda t: html.unescape(re.sub(r'<[^>]+>', ' ', t))
ADDR = dict(FullName='Demo Customer', Phone='9812345678', Email='customer@nepalmedihub.local', AddressLine='Tole 1, House 2',
            Province='Bagmati', District='Kathmandu', Municipality='Kathmandu', Ward='', PostalCode='')
def pid(slug):
    t = cust.get('/products/details/' + slug).text; return re.search(r'name="productId" value="(\d+)"', t).group(1)
def stock(p):
    t = admin.get(f'/Admin/Products/Edit/{p}').text
    m = re.search(r'<input[^>]*name="StockQuantity"[^>]*>', t).group(0); return int(re.search(r'value="(-?\d+)"', m).group(1))
def setstock(p, n): return admin.post('/Admin/Products/UpdateStock', {'id': p, 'stockQuantity': n}, page=f'/Admin/Products/Edit/{p}')
def clear(b): return b.post('/Cart/Clear', {}, page='/Account/Profile') if b.token('/Account/Profile') else None
def add(b, p, q): return b.post('/Cart/Add', {'productId': p, 'quantity': q}, page='/Account/Profile')
def checkout(b, method='cod', **over): return b.post('/Checkout', {**ADDR, 'PaymentMethod': method, **over})
def oid(r): return int(re.search(r'(\d+)$', r.loc).group(1))
def order(b, p, q=1, method='cod'): clear(b); add(b, p, q); return oid(checkout(b, method))
def state(b, o):
    t = b.get(f'/Orders/Details/{o}').text
    s = re.search(r'fs-6">(\w+)</span>\s*<span class="badge [^"]*fs-6">Payment: (\w+)', t); return s.groups()
def setstatus(o, s): return admin.post('/Admin/Orders/UpdateStatus', {'id': o, 'status': s}, page=f'/Admin/Orders/Details/{o}')
def cancel(b, o): return b.post(f'/Orders/Cancel/{o}', {}, page='/Account/Profile')
def payform(b, o):
    t = b.get(f'/Payment/Pay?orderId={o}'); f = t.text[t.text.find('id="esewaForm"'):]; f = f[:f.find('</form>')]
    return t, dict((html.unescape(k), html.unescape(v)) for k, v in re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', f))
sign = lambda msg, key=None: base64.b64encode(hmac.new((KEY if key is None else key).encode(), msg.encode(), hashlib.sha256).digest()).decode()
def callback(f, status='COMPLETE', amount=None, code='000TEST', product='EPAYTEST', key=None):
    d = {'transaction_code': code, 'status': status, 'total_amount': amount or f['total_amount'], 'transaction_uuid': f['transaction_uuid'],
         'product_code': product, 'signed_field_names': 'transaction_code,status,total_amount,transaction_uuid,product_code,signed_field_names'}
    d['signature'] = sign(','.join(f'{k}={d[k]}' for k in d['signed_field_names'].split(',')), key); return blob(d)
blob = lambda d: '/Payment/Success?data=' + U.quote(base64.b64encode(json.dumps(d).encode()).decode(), safe='')
def new_user():
    b = Browser(); n = random.randrange(10**9, 10**10); e = f'u{n}@example.test'
    r = b.post('/Account/Register', dict(FullName='Test User', NID=str(n) + '123', Email=e, Phone='9812345678', Password='Test@123', ConfirmPassword='Test@123'))
    return b, e, str(n) + '123', r

admin.login(ADMIN); r_login = cust.login(CUST)
P = pid('folding-walking-stick')           # Rs. 1,250
setstock(P, 100)

# ---------------- registration, login, profile ----------------
def reg(**o):
    b = Browser(); n = random.randrange(10**9, 10**10)
    f = dict(FullName='Test User', NID=str(n) + '12', Email=f'r{n}@example.test', Phone='9812345678', Password='Test@123', ConfirmPassword='Test@123'); f.update(o)
    r = b.post('/Account/Register', f); return b, r, plain(r.text)
check('T-01', 'Register with valid details signs the customer in', lambda: ((x := new_user())[3].code == 302 and 'Customer' in x[0].get('/Account/Profile').text, ''))
check('T-02', 'NID of 5 digits is rejected', lambda: 'NID must be 10 to 16 digits' in reg(NID='12345')[2])
check('T-03', 'NID already in use is rejected', lambda: 'already registered' in reg(NID='2000000002')[2])
check('T-04', 'Mobile number starting 91 is rejected', lambda: 'starting with 97 or 98' in reg(Phone='9123456789')[2])
check('T-05', 'Weak password abcdef is rejected', lambda: ("digit" in (t := reg(Password='abcdef', ConfirmPassword='abcdef')[2]) and 'uppercase' in t))
check('T-06', 'Mismatched confirmation is rejected', lambda: 'do not match' in reg(ConfirmPassword='Other@123')[2])
check('T-07', 'Demonstration customer can log in', lambda: r_login.code == 302 and cust.get('/Account/Profile').code == 200)
check('T-08', 'Wrong password gives a general message', lambda: 'Invalid login attempt' in Browser().login((CUST[0], 'Nope@123')).text and True)
def lock():
    b, e, _, _ = new_user(); c = Browser()
    for _ in range(5): r = c.login((e, 'Wrong@123'))
    r2 = c.login((e, 'Test@123')); return 'temporarily locked' in r2.text
check('T-09', 'Account locks after five wrong passwords', lock)
def prof():
    b, e, nid, _ = new_user(); r = b.post('/Account/EditProfile', dict(FullName='Changed Name', Email=e, Phone='9800000001')); t = b.get('/Account/Profile').text
    return r.code == 302 and 'Changed Name' in t and '9800000001' in t
check('T-10', 'Profile name and phone can be changed', prof)
check('T-11', 'Profile while signed out redirects to login', lambda: 'ReturnUrl' in Browser().get('/Account/Profile').loc)
# ---------------- catalogue ----------------
cards = lambda t: list(dict.fromkeys(re.findall(r'/products/details/([a-z0-9-]+)', t, re.I)))
anon = Browser()
check('T-12', 'Pain Relief lists its four products', lambda: (len(c := cards(anon.get('/products/category/pain-relief').text)) == 4, c))
check('T-13', 'Search matches, and an unknown term finds nothing', lambda: 'paracetamol-500mg-tablets' in cards(anon.get('/products?q=paracetamol').text) and not cards(anon.get('/products?q=zzzqqq').text))
def srt():
    t = anon.get('/products?sort=price_asc').text; pr = [float(x.replace(',', '')) for x in re.findall(r'(?:Rs\.|NPR)\s*([\d,]+\.\d\d)', t)]; return pr == sorted(pr) and len(pr) >= 12, pr
check('T-14', 'Price sort is ascending', srt)
check('T-15', 'Paging: 12 medicines on page 1, 1 on page 2', lambda: ((x := (len(cards(anon.get('/products/medicine').text)), len(cards(anon.get('/products/medicine?page=2').text)))) == (12, 1), x))
check('T-16', 'Product page shows price, stock and prescription notice', lambda: all(s in (t := anon.get('/products/details/amoxicillin-500mg-capsules').text) for s in ('Rs. 150.00', 'In stock', 'normally requires a valid prescription')))
rel = lambda s: cards(anon.get('/products/details/' + s).text.split('You may also like')[1])
check('T-17', 'Recommendations: four from the same category', lambda: (len(x := rel('digital-thermometer')) == 4 and 'digital-thermometer' not in x and all(i in cards(anon.get('/products/category/diagnostic-devices').text) for i in x), x))
check('T-18', 'Recommendations: sparse category filled by type', lambda: (len(x := rel('paracetamol-500mg-tablets')) == 4 and len(set(x) & set(cards(anon.get('/products/category/pain-relief').text))) == 3, x))
def deact():
    p = pid('zinc-50mg-tablets'); tog = lambda: admin.post('/Admin/Products/ToggleActive', {'id': p}, page=f'/Admin/Products/Edit/{p}')
    tog(); a1 = anon.get('/products/details/zinc-50mg-tablets').code; l = 'zinc-50mg-tablets' in cards(anon.get('/products/category/vitamins-supplements').text); tog(); return a1 == 404 and not l and anon.get('/products/details/zinc-50mg-tablets').code == 200
check('T-19', 'Deactivated product disappears', deact)
def childless():
    nm = f'Solo {RUN}'; admin.post('/Admin/Categories/Create', dict(Name=nm, Description='x', ParentCategoryId='', IsActive='true')); return nm in anon.get('/products/categories').text
check('T-20', 'Childless top-level category is shown', childless)
check('N-01', 'Top-level category page lists products of its sub-categories', lambda: (len(c := cards(anon.get('/products/category/medicines').text)) == 12, len(c)))
# ---------------- cart ----------------
badge = lambda b: b.get('/Cart').text
lines = lambda b: [int(x) for x in re.findall(r'name="quantity" value="(-?\d+)"', badge(b).split('Recommended for you')[0])]
Q = pid('hand-sanitizer-500ml')
def c21(): clear(cust); add(cust, P, 1); return lines(cust) == [1]
check('T-21', 'Add one item', c21)
def c22(): clear(cust); add(cust, P, 1); add(cust, P, 2); return lines(cust) == [3], lines(cust)
check('T-22', 'Same product twice makes one line of 3', c22)
def c23(): setstock(P, 10); clear(cust); add(cust, P, 25); r = lines(cust); setstock(P, 100); return r == [10], r
check('T-23', 'Quantity is capped at stock', c23)
def c24(): setstock(Q, 0); clear(cust); add(cust, Q, 1); t = cust.get('/Cart').text; setstock(Q, 400); return 'Your cart is empty' in t
check('T-24', 'Out-of-stock product is not added', c24)
def c25(): clear(cust); add(cust, P, 2); cust.post('/Cart/Update', dict(productId=P, quantity=5), page='/Account/Profile'); return '6,250.00' in badge(cust)
check('T-25', 'Changing 2 to 5 recalculates the total', c25)
def c26(): add(cust, Q, 1); cust.post('/Cart/Remove', dict(productId=P), page='/Account/Profile'); return lines(cust) == [1] and '250.00' in badge(cust)
check('T-26', 'Removing one line keeps the other', c26)
check('T-27', 'Clearing empties the cart', lambda: (clear(cust), 'Your cart is empty' in badge(cust))[1])
def c28(): add(cust, P, 2); cust.post('/Account/Logout', {}, page='/Account/Profile'); out = cust.get('/Cart').code; cust.login(CUST); return out == 302 and lines(cust) == [2]
check('T-28', 'Cart survives logout', c28)
check('T-29', 'Cart while signed out redirects to login', lambda: '/Account/Login' in Browser().get('/Cart').loc)
def ovf(): clear(cust); add(cust, P, 1); add(cust, P, 2147483647); r = lines(cust); clear(cust); return all(x > 0 for x in r) and r, r
check('N-02', 'Huge quantity cannot make a cart line negative', ovf)
# ---------------- checkout, orders ----------------
check('T-30', 'Checkout with an empty cart returns to the cart', lambda: (clear(cust), cust.get('/Checkout').loc.lower().startswith('/cart'))[1])
check('T-31', 'Seven Bagmati districts are offered', lambda: len(json.loads(re.search(r'const geoData = (\{.*?\});', (add(cust, P, 1), cust.get('/Checkout').text)[1]).group(1))['Bagmati']) == 7)
def c33(): clear(cust); add(cust, P, 1); r = checkout(cust, PostalCode='12A'); return r.code == 200 and 'Postal code must be 5 digits' in r.text
check('T-33', 'Postal code 12A is rejected', c33)
def cgeo(): r = checkout(cust, District='Atlantis'); return r.code == 200, r.loc
check('N-03', 'District outside the chosen province is rejected', cgeo)
def cpm(): clear(cust); add(cust, P, 1); r = checkout(cust, 'bitcoin'); return r.code == 200, r.loc
check('N-04', 'Unknown payment method is rejected', cpm)
def c34():
    s0 = stock(P); o = order(cust, P, 2); s = state(cust, o); return s == ('Confirmed', 'Pending') and stock(P) == s0 - 2 and 'Your cart is empty' in badge(cust) and '2,600.00' in cust.get(f'/Orders/Details/{o}').text, (s, s0, stock(P))
check('T-34', 'Cash on delivery: Confirmed, payment Pending, stock -2, cart empty, ward/postal blank (T-32, T-36)', c34)
check('T-35', 'Rs. 1,250 item gives a total of Rs. 1,350', lambda: '1,350.00' in cust.get(f'/Orders/Details/{order(cust, P)}').text)
def c37():
    o = order(cust, P); t = admin.get(f'/Admin/Products/Edit/{P}').text
    F = {n: html.unescape(v) for n, v in ((re.search(r'name="([^"]+)"', i).group(1), (re.search(r'value="([^"]*)"', i) or [0, ''])[1]) for i in re.findall(r'<input[^>]*name="[^"]+"[^>]*>', t)) if n in ('ProductId', 'Name', 'SKU', 'Manufacturer', 'ExpiryDate', 'StockQuantity', 'ImageUrl')}
    F.update(Description='Adjustable aluminium folding cane with ergonomic handle.', CategoryId=re.search(r'<option selected="selected" value="(\d+)"', t).group(1), ProductType='MedicalEquipment', IsActive='true', PrescriptionRequired='false')
    e = lambda pr: admin.post(f'/Admin/Products/Edit/{P}', {**F, 'Price': pr})
    r = e('1500'); new = anon.get('/products/details/folding-walking-stick').text; old = cust.get(f'/Orders/Details/{o}').text; e('1250')
    return 'Rs. 1,500.00' in new and 'NPR 1,250.00' in old and 'Rs. 1,250.00' in anon.get('/products/details/folding-walking-stick').text
check('T-37', 'Old order keeps its price after a price change', c37)
def inv():
    o = order(cust, P, 2); t = re.sub(r'\s+', ' ', plain(cust.get(f'/Orders/Invoice/{o}').text)); g = lambda l: float(re.search(l + r'[^N]*NPR ([\d,\.]+)', t).group(1).replace(',', ''))
    return 'VAT (13%)' not in t and (g('Subtotal:'), g('Delivery Charge:'), g('Grand Total:')) == (2500, 100, 2600), t[t.find('Subtotal:'):][:150]
check('T-42', 'Invoice: subtotal + delivery = total, no VAT', inv)
def rx(): o = order(cust, pid('amoxicillin-500mg-capsules')); t = cust.get(f'/Orders/Invoice/{o}').text; return '>Rx<' in t and 'pharmacist supervision' not in t
check('N-05', 'Invoice shows the Rx badge and no pharmacist claim', rx)
check('T-40', 'Order list is newest first', lambda: (ids := [int(x) for x in re.findall(r'fw-semibold">#(\d+)', cust.get('/Orders').text)]) == sorted(ids, reverse=True) and len(ids) > 3)
def canc(first, act):
    def f():
        s0 = stock(P); o = order(cust, P, 3, first); mid = stock(P); act(o); s = state(cust, o); return s[0] == 'Cancelled' and mid == s0 - 3 and stock(P) == s0, (s, s0, mid, stock(P))
    return f
check('T-41', 'Customer cancels a Pending order: stock restored', canc('esewa', lambda o: cancel(cust, o)))
check('N-06', 'Customer cancels a new cash-on-delivery order: stock restored', canc('cod', lambda o: cancel(cust, o)))
check('N-07', 'Administrator cancels an order: stock restored', canc('cod', lambda o: setstatus(o, 'Cancelled')))
def twice(): s0 = stock(P); o = order(cust, P, 3); [setstatus(o, 'Cancelled') for _ in (1, 2)]; cancel(cust, o); return stock(P) == s0, (s0, stock(P))
check('N-08', 'Cancelling twice restores stock once', twice)
def revive(): o = order(cust, P, 1); setstatus(o, 'Cancelled'); setstatus(o, 'Processing'); return state(cust, o)[0] == 'Cancelled', state(cust, o)
check('N-09', 'A cancelled order cannot be reopened without stock', revive)
def badst(): o = order(cust, P, 1); setstatus(o, 'Shipped'); setstatus(o, '99'); return state(cust, o)[0] == 'Shipped', state(cust, o)
check('N-10', 'Invalid status value does not change the order', badst)
check('T-50', 'Status change is visible to the customer', lambda: (o := order(cust, P), setstatus(o, 'Shipped'), state(cust, o)[0] == 'Shipped')[2])
def shipped(): o = order(cust, P); setstatus(o, 'Shipped'); cancel(cust, o); return state(cust, o)[0] == 'Shipped'
check('N-11', 'A shipped order cannot be cancelled by the customer', shipped)
def race():
    p = pid('lumbar-support-belt'); setstock(p, 1); us = [new_user()[0] for _ in range(8)]
    for b in us: add(b, p, 1)
    tk = [b.token('/Checkout') for b in us]; out = [None] * 8; bar = threading.Barrier(8)
    def go(i):
        bar.wait(); out[i] = us[i].req('POST', '/Checkout', U.urlencode({**ADDR, 'PaymentMethod': 'cod', '__RequestVerificationToken': tk[i]}), {'Content-Type': 'application/x-www-form-urlencoded'}).code
    th = [threading.Thread(target=go, args=(i,)) for i in range(8)]; [t.start() for t in th]; [t.join() for t in th]
    left = stock(p); setstock(p, 75); return out.count(302) == 1 and left == 0 and 500 not in out, (out, 'stock left', left)
check('N-12', 'Eight customers race for the last unit: one order only', race)
def dbl():
    s0 = stock(P); b = new_user()[0]; add(b, P, 1); tk = b.token('/Checkout'); out = [None] * 4; bar = threading.Barrier(4)
    def go(i): bar.wait(); out[i] = b.req('POST', '/Checkout', U.urlencode({**ADDR, 'PaymentMethod': 'cod', '__RequestVerificationToken': tk}), {'Content-Type': 'application/x-www-form-urlencoded'}).code
    th = [threading.Thread(target=go, args=(i,)) for i in range(4)]; [t.start() for t in th]; [t.join() for t in th]
    k = len(re.findall(r'fw-semibold">#(\d+)', b.get('/Orders').text)); return k == 1 and stock(P) == s0 - 1 and 500 not in out, (out, 'orders', k, s0, stock(P))
check('N-13', 'Submitting the same checkout four times makes one order', dbl)
# ---------------- payment (simulated gateway) ----------------
def pay(mode, status='COMPLETE', **kw):
    GATE['mode'] = mode; o = order(cust, P, 2, 'esewa'); _, f = payform(cust, o); r = cust.get(callback(f, status, **kw)); return o, f, r
def tokfree(): o = order(cust, P, 1, 'esewa'); r, f = payform(cust, o); ok = f['signature'] == sign(','.join(f'{k}={f[k]}' for k in f['signed_field_names'].split(','))); return ok and '__RequestVerificationToken' not in f and f['total_amount'] == '1350', list(f)
check('N-14', 'eSewa form is signed and carries no anti-forgery token', tokfree)
def good(): o, f, r = pay('COMPLETE'); return state(cust, o) == ('Confirmed', 'Successful') and '000TEST' in cust.get(f'/Orders/Details/{o}').text
check('T-38s', 'Simulated: signed COMPLETE callback marks the order paid', good)
check('T-39s', 'Failure page leaves the order unchanged', lambda: (o := order(cust, P, 1, 'esewa'), cust.get('/Payment/Failure').code == 200 and state(cust, o) == ('Pending', 'Pending'))[1])
def forged(): GATE['mode'] = 'COMPLETE'; o = order(cust, P, 1, 'esewa'); _, f = payform(cust, o); cust.get(callback(f, key='wrong-key')); return state(cust, o) == ('Pending', 'Pending')
check('S-10', 'Callback with a wrong signature is rejected', forged)
def reuse():
    GATE['mode'] = 'down'; o = order(cust, P, 1, 'esewa'); _, f = payform(cust, o)
    cust.get(blob({'transaction_code': 'FAKE', 'status': 'COMPLETE', **{k: f[k] for k in ('total_amount', 'transaction_uuid', 'product_code', 'signed_field_names', 'signature')}})); return state(cust, o) == ('Pending', 'Pending'), state(cust, o)
check('N-15', 'Reusing our own request signature with an unsigned COMPLETE is rejected', reuse)
def amt(): o, f, r = pay('COMPLETE', amount='1.0'); return state(cust, o)[1] != 'Successful', state(cust, o)
check('N-16', 'Signed callback with a different amount is rejected', amt)
def prod(): o, f, r = pay('COMPLETE', product='OTHERSHOP'); return state(cust, o)[1] != 'Successful', state(cust, o)
check('N-17', 'Signed callback for another product code is rejected', prod)
def comma(): o, f, r = pay('COMPLETE', amount='2,600.0'); return state(cust, o)[1] == 'Successful', state(cust, o)
check('N-18', 'Amount written as 2,600.0 is accepted', comma)
def replay():
    o, f, r = pay('COMPLETE'); GATE['mode'] = 'PENDING'; cust.get(callback(f)); a1 = state(cust, o); GATE['mode'] = 'COMPLETE'; cust.get(callback(f, code='SECOND')); t = cust.get(f'/Orders/Details/{o}').text; return a1 == ('Confirmed', 'Successful') and '000TEST' in t and 'SECOND' not in t, a1
check('S-11', 'Repeated callback has no second effect', replay)
def pend(): o, f, r = pay('PENDING', 'PENDING'); return state(cust, o) == ('Pending', 'Pending'), state(cust, o)
check('N-19', 'PENDING status leaves the order payable', pend)
def fail(): s0 = stock(P); o, f, r = pay('CANCELED', 'CANCELED'); return state(cust, o) == ('Cancelled', 'Failed') and stock(P) == s0, (state(cust, o), s0, stock(P))
check('N-20', 'Verified failed payment cancels the order and restores stock', fail)
def paycanc(): o = order(cust, P, 1, 'esewa'); cancel(cust, o); r, f = payform(cust, o); return r.code == 302 and 'Complete payment' not in cust.get(f'/Orders/Details/{o}').text, r.code
check('N-21', 'A cancelled order cannot be sent to eSewa', paycanc)
def late(): GATE['mode'] = 'COMPLETE'; s0 = stock(P); o = order(cust, P, 1, 'esewa'); _, f = payform(cust, o); cancel(cust, o); cust.get(callback(f)); return state(cust, o) == ('Cancelled', 'Successful') and stock(P) == s0, state(cust, o)
check('N-22', 'Payment arriving after cancellation is recorded, order stays Cancelled', late)
def paidc(): o, f, r = pay('COMPLETE'); setstatus(o, 'Processing'); cancel(cust, o); return state(cust, o) == ('Processing', 'Successful'), state(cust, o)
check('N-23', 'Customer cannot self-cancel a paid order (no refund process)', paidc)
def par(fs):
    out = [None] * len(fs); bar = threading.Barrier(len(fs))
    def go(i): bar.wait(); out[i] = fs[i]().code
    th = [threading.Thread(target=go, args=(i,)) for i in range(len(fs))]; [t.start() for t in th]; [t.join() for t in th]; return out
def pcall():
    GATE['mode'] = 'COMPLETE'; o = order(cust, P, 1, 'esewa'); _, f = payform(cust, o); s0 = stock(P); u = [callback(f, code=f'PAR{i}') for i in range(6)]
    r = par([lambda x=x: Browser().get(x) for x in u]); return state(cust, o) == ('Confirmed', 'Successful') and stock(P) == s0 and 500 not in r, r
check('N-30', 'Six identical callbacks at once mark the order paid once', pcall)
def pcan():
    s0 = stock(P); o = order(cust, P, 3); tk = cust.token('/Account/Profile'); q = U.urlencode({'__RequestVerificationToken': tk}); r = par([lambda: cust.req('POST', f'/Orders/Cancel/{o}', q, {'Content-Type': 'application/x-www-form-urlencoded'})] * 6)
    return state(cust, o)[0] == 'Cancelled' and stock(P) == s0 and 500 not in r, (r, s0, stock(P))
check('N-31', 'Six cancellations at once restore stock once', pcan)
def pmix():
    bad = []
    for _ in range(5):
        GATE['mode'] = 'COMPLETE'; s0 = stock(P); o = order(cust, P, 2, 'esewa'); _, f = payform(cust, o); q = U.urlencode({'__RequestVerificationToken': cust.token('/Account/Profile')}); u = callback(f)
        r = par([lambda: Browser().get(u), lambda: cust.req('POST', f'/Orders/Cancel/{o}', q, {'Content-Type': 'application/x-www-form-urlencoded'})]); s = state(cust, o); left = s0 - stock(P)
        if 500 in r or (s, left) not in [(('Confirmed', 'Successful'), 2), (('Cancelled', 'Successful'), 0)]: bad.append((r, s, left))
    return not bad, bad
check('N-32', 'Payment and cancellation at the same moment stay consistent (5 rounds)', pmix)
GATE['mode'] = 'COMPLETE'
def again():
    GATE['mode'] = 'PENDING'; o = order(cust, P, 1, 'esewa'); f1 = payform(cust, o)[1]; f2 = payform(cust, o)[1]; GATE['mode'] = 'COMPLETE'; cust.get(callback(f1))
    return f1['transaction_uuid'] != f2['transaction_uuid'] and state(cust, o) == ('Confirmed', 'Successful'), (f1['transaction_uuid'], f2['transaction_uuid'])
check('N-33', 'eSewa: every attempt has a new transaction id and still finds its order', again)
def noreturn():
    o = order(cust, P, 1, 'esewa'); payform(cust, o); GATE['mode'] = 'COMPLETE'; r, f = payform(cust, o); return r.code == 302 and not f and state(cust, o) == ('Confirmed', 'Successful'), (r.code, state(cust, o))
check('N-34', 'eSewa: paid without coming back, Complete payment finds it and does not charge again', noreturn)
check('N-35', 'Failure page offers Try again for the order', lambda: '/Payment/Pay?orderId=7"' in cust.get('/Payment/Failure/7').text)
# ---------------- Khalti (simulated server) ----------------
kpay = lambda b, o: b.get(f'/Payment/Pay?orderId={o}')
kid = lambda r: re.search(r'^https://test-pay\.khalti\.com/\?pidx=(\w+)$', r.loc).group(1)
def korder(q=1): o = order(cust, P, q, 'khalti'); return o, kid(kpay(cust, o))
def kset(p, status, **kw): K['pay'][p].update(status=status, transaction_id='TXN' + p if status == 'Completed' else None, **kw)
kback = lambda p, b=None: (b or cust).get(f'/Payment/KhaltiReturn?pidx={p}&status=Completed&purchase_order_id=x')
def k1():
    clear(cust); add(cust, P, 1); r = checkout(cust, 'khalti'); r2 = cust.get(r.loc); s = K['sent'][-1]
    return '/Payment/Pay' in r.loc and kid(r2) and s['amount'] == 135000 and s['return_url'].endswith('/Payment/KhaltiReturn'), s
check('K-01', 'Khalti: checkout opens the Khalti page with Rs. 1,350 sent as 135000 paisa', k1)
def k2(): o, p = korder(); kset(p, 'Completed'); r = kback(p); return state(cust, o) == ('Confirmed', 'Successful') and 'TXN' + p in cust.get(f'/Orders/Details/{o}').text and 'Confirmation' in r.loc, state(cust, o)
check('K-02', 'Khalti: completed payment marks the order paid', k2)
def k3(): o, p = korder(); kback(p); return state(cust, o) == ('Pending', 'Pending'), state(cust, o)
check('K-03', 'Khalti: status=Completed typed in the address is not trusted', k3)
def k4():
    o, p = korder(); kset(p, 'User canceled'); r = kback(p); a1 = state(cust, o); p2 = kid(kpay(cust, o)); kset(p2, 'Completed'); kback(p2)
    return 'Failure' in r.loc and a1 == ('Pending', 'Pending') and p2 != p and state(cust, o)[1] == 'Successful', (r.loc, a1)
check('K-04', 'Khalti: cancelled payment leaves the order payable, second try works', k4)
def k5(): o, p = korder(); return kid(kpay(cust, o)) == p
check('K-05', 'Khalti: opening an unpaid order again uses the same payment link', k5)
def k6(): o, p = korder(); kset(p, 'Completed', total_amount=1000); kback(p); return state(cust, o) == ('Pending', 'Pending'), state(cust, o)
check('K-06', 'Khalti: a different amount is rejected', k6)
def k7(): o, p = korder(); kset(p, 'Completed'); r = kback('unknown'); return state(cust, o) == ('Pending', 'Pending') and r.code == 302
check('K-07', 'Khalti: an unknown payment id changes nothing', k7)
def k8(): o, p = korder(); kset(p, 'Completed'); n = len(K['sent']); r = kpay(cust, o); return state(cust, o) == ('Confirmed', 'Successful') and len(K['sent']) == n, r.loc
check('K-08', 'Khalti: paid without coming back, Complete payment finds it and does not charge again', k8)
def k9():
    o, p = korder(); kset(p, 'Completed'); K['mode'] = 'down'; r = kback(p); r2 = kpay(cust, o); a1 = state(cust, o); K['mode'] = 'up'; kpay(cust, o)
    return a1 == ('Pending', 'Pending') and (r.code, r2.code) == (302, 302) and state(cust, o)[1] == 'Successful', a1
check('K-09', 'Khalti: no answer from the server leaves the order unpaid until it can be checked', k9)
def k10():
    bad = []
    for s in ('Pending', 'Refunded', 'Partially Refunded', 'Expired'):
        o, p = korder(); kset(p, s); kback(p)
        if state(cust, o) != ('Pending', 'Pending'): bad.append((s, state(cust, o)))
    return not bad, bad
check('K-10', 'Khalti: Pending, Refunded and Expired are not treated as paid', k10)
def k11(): s0 = stock(P); o, p = korder(); cancel(cust, o); kset(p, 'Completed'); kback(p); return state(cust, o) == ('Cancelled', 'Successful') and stock(P) == s0, state(cust, o)
check('K-11', 'Khalti: payment after cancellation is recorded, order stays Cancelled', k11)
def k12():
    o = order(cust, P, 1, 'khalti'); K['mode'] = 'badkey'; r = kpay(cust, o); t = cust.get(f'/Orders/Details/{o}').text; K['mode'] = 'up'
    return r.code == 302 and 'did not accept' in html.unescape(t) and bool(kid(kpay(cust, o))), r.loc
check('K-12', 'Khalti: wrong key shows a clear message and the order can be paid later', k12)
def k13(): o, p = korder(); kset(p, 'Completed'); s0 = stock(P); r = par([lambda: kback(p, Browser())] * 6); return state(cust, o) == ('Confirmed', 'Successful') and stock(P) == s0 and 500 not in r, r
check('K-13', 'Khalti: six returns at once mark the order paid once', k13)
def k14():
    o = order(cust, P, 1, 'khalti'); L = []
    def go(): r = kpay(cust, o); r = r if 'khalti.com' in r.loc else cust.get(r.loc); L.append(r.loc); return r
    c = par([go] * 4); p = kid(kpay(cust, o)); return c == [302] * 4 and set(L) == {f'https://test-pay.khalti.com/?pidx={p}'}, L
check('K-14', 'Khalti: four clicks at once all lead to one payment link', k14)
def k15(): o, _ = korder(); b = new_user()[0]; return kpay(b, o).code == 404
check('K-15', 'Khalti: another customer cannot open the payment', k15)
# ---------------- administration ----------------
check('T-44', 'Dashboard opens for the administrator', lambda: admin.get('/Admin').code == 200)
PNG = b'\x89PNG\r\n\x1a\n' + b'\0' * 400_000
cat = lambda: re.search(r'<option value="(\d+)">Pain Relief', admin.get('/Admin/Products/Create').text).group(1)
def np(**o): f = dict(Name=f'Item {RUN} {random.random()}', SKU=f'S{random.random()}', Price='10', StockQuantity='5', ProductType='Medicine', CategoryId=cat(), IsActive='true', PrescriptionRequired='false'); f.update(o); return f
def up(): f = np(); r = admin.upload('/Admin/Products/Create', f, 'my photo.png', PNG); t = admin.get('/Admin/Products?q=' + U.quote(f['Name'])).text; return r.code == 302 and f['Name'] in t and 'my photo' not in t
check('T-45', 'Create a product with a 400 KB PNG', up)
check('T-46', 'File with .exe extension is rejected', lambda: 'images are allowed' in admin.upload('/Admin/Products/Create', np(), 'a.exe', b'MZ').text)
check('T-47', '4 MB image is rejected', lambda: '2 MB or smaller' in admin.upload('/Admin/Products/Create', np(), 'a.jpg', b'\xff\xd8\xff' + b'\0' * 4_000_000).text)
def back():
    r = admin.post('/Admin/Products/UpdateStock', {'id': P, 'stockQuantity': 100}, page=f'/Admin/Products/Edit/{P}')
    bad = [u for u in ('/Admin', '/Admin/Products', '/Admin/Products/Create', f'/Admin/Products/Edit/{P}') if re.search(r'(href|action)="/products"', admin.get(u).text)]
    return r.loc.lower() == '/admin/products' and not bad, (r.loc, bad)
check('N-36', 'Administrator stays in the admin area after saving a product', back)
check('T-48', 'Stock can be set to 25', lambda: (setstock(P, 25), stock(P) == 25, setstock(P, 100))[1])
def dup():
    nm = f'Dup {RUN}'; f = dict(Name=nm, Description='x', ParentCategoryId='', IsActive='true'); [admin.post('/Admin/Categories/Create', f) for _ in (1, 2)]
    t = anon.get('/sitemap.xml').text; s = f'dup-{RUN}'; return anon.get(f'/products/category/{s}').code == 200 and anon.get(f'/products/category/{s}-2').code == 200
check('T-49', 'Duplicate category name is saved with a numbered slug', dup)
check('N-24', 'Product with a category that does not exist is rejected', lambda: ((r := admin.post('/Admin/Products/Create', np(CategoryId='999999'))).code == 200, r.code))
check('N-25', 'Category with a parent that does not exist is rejected', lambda: ((r := admin.post('/Admin/Categories/Create', dict(Name=f'Bad {RUN}', ParentCategoryId='999999', IsActive='true'))).code == 200, r.code))
def locku():
    b, e, _, _ = new_user(); t = admin.get('/Admin/Users').text; i = t.find(e); row = t[t.rfind('<tr', 0, i):t.find('</tr>', i)]; uid = re.search(r'name="id" value="([^"]+)"|ToggleLock/([\w-]+)', row); uid = uid.group(1) or uid.group(2)
    tg = lambda: admin.post('/Admin/Users/ToggleLock', {'id': uid}, page='/Admin/Users'); tg(); r1 = Browser().login((e, 'Test@123')).code; time.sleep(LOCKWAIT); live = b.get('/Account/Profile').code; tg(); r2 = Browser().login((e, 'Test@123')).code
    return r1 == 200 and r2 == 302 and live == 302, f'open session after 65 s: {live}'
LOCKWAIT = 65
check('T-51', 'Locked customer cannot log in and loses the open session; unlocking restores access', locku)
# ---------------- security ----------------
check('S-01', 'SQL text in search is treated as text', lambda: all(anon.get('/products?q=' + U.quote(q)).code == 200 for q in ("' OR 1=1 --", "'; DROP TABLE Products; --")) and not cards(anon.get('/products?q=' + U.quote("' OR 1=1 --")).text) and len(cards(anon.get('/products').text)) >= 12)
check('S-02', 'Script in a full name is shown as text', lambda: '&lt;script&gt;alert(1)&lt;/script&gt;' in (t := reg(FullName='<script>alert(1)</script>')[0].get('/Account/Profile').text) and '<script>alert(1)' not in t)
check('S-03', 'POST without a token returns 400', lambda: (c := cust.post('/Cart/Add', dict(productId=P, quantity=1), token=False).code) == 400)
def idor():
    o = order(cust, P, 1, 'esewa'); b = new_user()[0]; s = [b.get(u).code for u in (f'/Orders/Details/{o}', f'/Orders/Invoice/{o}', f'/Orders/Confirmation/{o}', f'/Payment/Pay?orderId={o}')]; b.post(f'/Orders/Cancel/{o}', {}, page='/Account/Profile'); return s == [404] * 4 and state(cust, o)[0] == 'Pending', s
check('S-04', "Another customer's order: details, invoice, confirmation, pay and cancel all refused", idor)
def hist(): b, e, nid, _ = new_user(); j = json.loads(b.get('/api/user/me/medical-history?userId=1').text); return j['nid'] == nid and j['totalOrders'] == 0 and b.get('/api/user/1/medical-history').code == 404 and json.loads(cust.get('/api/user/me/medical-history').text)['totalOrders'] > 0
check('S-05', 'History returns only the caller (also T-43)', hist)
AG = ['/Admin', '/Admin/Products', '/Admin/Products/Create', f'/Admin/Products/Edit/{P}', '/Admin/Categories', '/Admin/Categories/Create', '/Admin/Categories/Edit/1', '/Admin/Orders', '/Admin/Orders/Details/1', '/Admin/Users']
AP = ['Products/Create', f'Products/Edit/{P}', 'Products/ToggleActive', 'Products/UpdateStock', 'Categories/Create', 'Categories/Edit/1', 'Categories/ToggleActive', 'Orders/UpdateStatus', 'Users/ToggleLock']
check('S-06', 'All 10 admin pages and 9 admin actions refuse a customer', lambda: all('/Account/AccessDenied' in cust.get(u).loc for u in AG) and all('/Account/AccessDenied' in cust.post('/Admin/' + u, {'id': P}, page='/Account/Profile').loc for u in AP))
check('S-07', 'Admin pages redirect a visitor to login', lambda: all('/Account/Login' in anon.get(u).loc for u in AG))
def tamper(): clear(cust); add(cust, P, 1); o = oid(checkout(cust, 'cod', Total='1', DeliveryCharge='0', TotalAmount='1', **{'Cart.Lines[0].UnitPrice': '1'})); return '1,350.00' in cust.get(f'/Orders/Details/{o}').text
check('S-08', 'Posted price and total are ignored', tamper)
def s09(): clear(cust); add(cust, P, 5); setstock(P, 2); r = checkout(cust); setstock(P, 100); return r.code == 200 and 'Not enough stock' in r.text
check('S-09', 'Checkout rechecks stock', s09)
def lim(): b = Browser(True); c = [b.login(('nobody@example.test', 'x')).code for _ in range(12)]; return c[:10] == [200] * 10 and c[10:] == [429] * 2, c
check('S-13', 'Login limit: requests 11 and 12 get 429', lim)
def glob(): b = Browser(True); c = [b.get('/Home/About').code for _ in range(305)]; return c.count(200) == 300 and c[300:] == [429] * 5, (c.count(200), c.count(429))
check('S-14', 'Global limit: request 301 gets 429', glob)
def hd(): h = anon.get('/').h; return h['X-Content-Type-Options'] == 'nosniff' and h['X-Frame-Options'] == 'DENY' and h['Referrer-Policy'] == 'no-referrer' and h['X-Permitted-Cross-Domain-Policies'] == 'none' and "frame-ancestors 'none'" in h['Content-Security-Policy']
check('S-15', 'Security headers are present', hd)
check('S-16', 'HTTP redirects to HTTPS', lambda: ((r := anon.req('GET', '/', scheme='http', port=BASE.port - 2000)).code in (307, 308) and r.loc.startswith('https://'), (r.code, r.loc)))
def ck(): b = Browser(); g = b.req; r = b.post('/Account/Login', {'Email': CUST[0], 'Password': CUST[1], 'RememberMe': 'false'}); c = [v for k, v in r.h.items() if k.lower() == 'set-cookie' and 'Identity.Application' in v][0].lower(); return 'httponly' in c and 'secure' in c and 'samesite=lax' in c
check('N-26', 'Login cookie is Secure, HttpOnly and SameSite=Lax', ck)
# ---------------- SEO ----------------
def sm(): r = anon.get('/sitemap.xml'); return r.code == 200 and r.text.count('<url>') >= 56 and '/products/details/paracetamol-500mg-tablets' in r.text.lower(), (r.code, r.text.count('<url>'))
check('N-27', 'sitemap.xml works and lists products', sm)
def rb(): r = anon.get('/robots.txt').text; return all(f'Disallow: {x}' in r for x in ('/Admin', '/Orders', '/Payment', '/api')) and re.search(r'Sitemap: https?://\S+/sitemap.xml', r) is not None
check('N-28', 'robots.txt blocks private areas and gives a full sitemap address', rb)
def seo(): t = anon.get('/products/details/digital-thermometer').text; return all(s in t for s in ('<title>Digital Thermometer', 'name="description"', 'rel="canonical"', 'property="og:title"')) and 'googletagmanager.com/gtag' not in t
check('N-29', 'Product page has title, description, canonical and Open Graph tags; no analytics tag', seo)
n = sum(r['pass'] for r in results); print(f'\n{n} of {len(results)} checks passed')
if a.json: json.dump(results, open(a.json, 'w'), indent=1)
