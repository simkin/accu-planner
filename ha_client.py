"""Minimale Home Assistant-client (REST + WebSocket), alleen standaardbibliotheek.

Configuratie (eerste die gezet is wint):
  HA-adres: omgevingsvariabele HA_URL, anders "ha_url" in config.json naast dit bestand, anders http://homeassistant.local:8123
  token:    omgevingsvariabele HA_TOKEN, anders het bestand .token naast dit bestand (langlevend toegangstoken)
Geen wachtwoorden, geen login-flow: een verlopen of ingetrokken token geeft een duidelijke fout."""
import json, os, socket, ssl, struct, base64, urllib.request, urllib.error, urllib.parse

HERE = os.environ.get('ACCU_HOME', os.path.dirname(os.path.abspath(__file__)))


def _cfg():
    try:
        with open(os.path.join(HERE, 'config.json')) as f: return json.load(f)
    except FileNotFoundError: return {}


BASE = (os.environ.get('HA_URL') or _cfg().get('ha_url') or 'http://homeassistant.local:8123').rstrip('/')
_U = urllib.parse.urlparse(BASE)
HOST, PORT, TLS = _U.hostname, _U.port or (443 if _U.scheme == 'https' else 80), _U.scheme == 'https'


def token():
    t = os.environ.get('HA_TOKEN')
    if t: return t.strip()
    with open(os.path.join(HERE, '.token')) as f: return f.read().strip()


def login():
    raise RuntimeError('HA-token ongeldig of verlopen: maak een nieuw langlevend token en zet het in .token')


def rest(path, method='GET', data=None):
    """-> (statuscode, json of tekst). 401 -> RuntimeError (token)."""
    h = {'Authorization': 'Bearer ' + token()}
    body = None
    if data is not None:
        body = json.dumps(data).encode(); h['Content-Type'] = 'application/json'
    r = urllib.request.Request(BASE + path, data=body, headers=h, method=method)
    try:
        x = urllib.request.urlopen(r, timeout=30); t = x.read().decode()
        return x.status, (json.loads(t) if t.strip().startswith(('{', '[')) else t)
    except urllib.error.HTTPError as e:
        if e.code == 401: login()
        return e.code, e.read().decode()[:500]


class WS:
    """Minimale WebSocket-client voor de HA-API (één verzoek tegelijk)."""

    def __init__(self):
        s = socket.create_connection((HOST, PORT), timeout=15)
        self.s = ssl.create_default_context().wrap_socket(s, server_hostname=HOST) if TLS else s
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f'GET {_U.path.rstrip("/")}/api/websocket HTTP/1.1\r\nHost: {HOST}\r\nUpgrade: websocket\r\n'
                        f'Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        h = b''
        while b'\r\n\r\n' not in h:
            c = self.s.recv(1)
            if not c: raise ConnectionError('WebSocket-handshake afgebroken')
            h += c
        self.i = 0
        self.recv()                                                     # auth_required
        self.send({'type': 'auth', 'access_token': token()})
        if self.recv().get('type') != 'auth_ok': login()

    def _read(self, n):
        d = b''
        while len(d) < n:
            c = self.s.recv(n - len(d))
            if not c: raise ConnectionError('WebSocket gesloten')
            d += c
        return d

    def send(self, o):
        p = json.dumps(o).encode(); fr = bytearray([0x81]); n = len(p)
        if n < 126: fr.append(0x80 | n)
        elif n < 65536: fr.append(0x80 | 126); fr += struct.pack('>H', n)
        else: fr.append(0x80 | 127); fr += struct.pack('>Q', n)
        mask = os.urandom(4)
        fr += mask + bytes(b ^ mask[i % 4] for i, b in enumerate(p))
        self.s.sendall(fr)

    def recv(self):
        while True:
            b0, b1 = self._read(2); ln = b1 & 0x7f
            if ln == 126: ln = struct.unpack('>H', self._read(2))[0]
            elif ln == 127: ln = struct.unpack('>Q', self._read(8))[0]
            d = self._read(ln); op = b0 & 0x0f
            if op == 0x8: raise ConnectionError('WebSocket gesloten door HA')
            if op in (0x1, 0x0): return json.loads(d.decode())
            # ping/pong en overige controleframes negeren

    def call(self, typ, **kw):
        self.i += 1
        self.send({'id': self.i, 'type': typ, **kw})
        while True:
            m = self.recv()
            if m.get('id') == self.i and m.get('type') == 'result': return m

    def close(self):
        try: self.s.close()
        except Exception: pass


if __name__ == '__main__':
    s, d = rest('/api/config')
    print(s, d.get('version') if isinstance(d, dict) else d)
