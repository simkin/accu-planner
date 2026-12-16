"""Testharnas: laadt de ONGEWIJZIGDE productie-service.py met een nep-HA, nep-klok en tmp-paden. Schrijft niets in /root/accu-planner.
(Alleen het lezen van .token wordt onderschept; ha_api wordt vervangen vóór de import.)"""
import sys, os, io, json, types, builtins, importlib.util, tempfile, time as _time
sys.dont_write_bytecode = True
# r1b: standaard de service.py NAAST deze tests (repo-layout tests/../service.py), niet een vast productiepad
SERVICE = os.environ.get('ACCU_SERVICE', os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'service.py'))


class Clock:
    def __init__(self, t): self.t = float(t); self.sleeps = 0
    def time(self): return self.t
    def sleep(self, s): self.t += s; self.sleeps += 1


class FakeHA(types.ModuleType):
    """Vervangt ha_api. states: {entity: {'state':..., 'attributes':{...}}}. Telt alle aanroepen; schrijft POSTs terug in states."""
    def __init__(self, states, clock=None, stats=None, latency=0.0):
        super().__init__('ha_api'); self.states = states; self.calls = []; self.posts = []; self.ws_calls = []; self.clock = clock; self.stats = stats or {}
        self.latency = latency; outer = self
        class WS:
            def __init__(s): outer.ws_calls.append('connect'); s.s = types.SimpleNamespace(close=lambda: None)
            def call(s, typ, **kw):
                outer.ws_calls.append((typ, tuple(kw.get('statistic_ids', ())), kw.get('types')))
                return {'result': {sid: outer.stats.get(sid, []) for sid in kw.get('statistic_ids', ())}}
        self.WS = WS
        self.token = lambda: 'x'; self.login = lambda: 'x'

    def rest(self, path, method='GET', data=None, retry=True):
        self.calls.append((method, path))
        if self.latency: _time.sleep(self.latency)
        if path.startswith('/api/states/'):
            e = path[len('/api/states/'):]
            if method == 'POST':
                self.posts.append((e, data)); self.states[e] = {'state': data['state'], 'attributes': data.get('attributes', {})}; return 200, {}
            d = self.states.get(e)
            if d is None: return 404, {}
            d = dict(d); d.setdefault('last_updated', '2026-12-13T19:00:00+00:00'); d.setdefault('last_changed', '2026-12-13T19:00:00+00:00'); return 200, d
        if path == '/api/config': return 200, {'latitude': 52.0, 'longitude': 5.0}
        if path.startswith('/api/services/'): self.posts.append((path, data)); return 200, []
        return 404, {}


def load_service(fake, clock, tmp):
    """Importeer /root/accu-planner/service.py zonder .token en zonder echte HA."""
    sys.modules['ha_api'] = fake
    # r1b: planner_core uit DEZELFDE map als service.py laden, vóór service.py's sys.path.insert('/root/accu-planner')
    d = os.path.dirname(os.path.abspath(SERVICE)); pspec = importlib.util.spec_from_file_location('planner_core', os.path.join(d, 'planner_core.py'))
    pc = importlib.util.module_from_spec(pspec); pspec.loader.exec_module(pc); sys.modules['planner_core'] = pc
    real_open = builtins.open
    def patched_open(p, *a, **k):
        if str(p).endswith('/.token'): return io.StringIO('test-token')
        return real_open(p, *a, **k)
    builtins.open = patched_open
    try:
        spec = importlib.util.spec_from_file_location('service_under_test', SERVICE); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    finally: builtins.open = real_open
    if getattr(m, 'ha_api', None) is None: m.ha_api = fake          # na de r1b-refactor: ha_api pas via init_ha()
    m.time = clock; m.STATE_FILE = os.path.join(tmp, 'state.json'); m.TUNING_FILE = os.path.join(tmp, 'tuning.json'); m.LOGDIR = os.path.join(tmp, 'log')
    return m


def states_from_record(rec):
    """Bouw nep-HA-toestanden uit een volledig logrecord (dit is wat een 'inputs'-blok in het log overbodig zou maken)."""
    sn = rec['volledig']['snapshot']; dbg = sn['debug']
    prices = [{'start': __import__('datetime').datetime.fromtimestamp(h, __import__('datetime').timezone.utc).isoformat(), 'all_in': a, 'market': e}
              for h, a, e in zip(sn['uren'], sn['prijs'], sn['export'])]
    A = 'sensor.anker_solix_solarbank_max_ac_513_'
    return {
        'input_boolean.accu_sturing': {'state': 'on'}, 'input_select.accu_handmatig': {'state': 'auto'},
        'sensor.anker_solix_solarbank_max_ac_513_soc': {'state': str(dbg['soc'])},
        'sensor.anker_solix_solarbank_max_ac_513_battery_capacity': {'state': str(dbg['cap'])},
        'number.anker_solix_solarbank_max_ac_513_discharge_limit': {'state': str(dbg['lim'])},
        'number.anker_solix_solarbank_max_ac_513_charging_limit': {'state': '100'},
        'number.anker_solix_solarbank_max_ac_513_power_control': {'state': '0', 'attributes': {'max': 2329}},
        'input_number.accu_laadvermogen': {'state': '2398'}, 'input_number.accu_max_ontladen': {'state': str(sn['par']['dw'])},
        'input_number.accu_marge': {'state': str(sn['par']['marge'])}, 'input_number.accu_rendement': {'state': str(sn['par']['eta'])},
        'input_number.accu_aanschaf': {'state': str(sn['par']['aanschaf'])}, 'input_number.accu_cycli': {'state': str(sn['par']['cycli'])},
        'input_number.accu_terugleverkosten': {'state': '0'}, 'input_number.accu_eindwaarde': {'state': '0.5'},
        'sensor.frank_insights_electricity_price_now_all_in': {'state': str(sn['prijs'][0]), 'attributes': {'prices': prices}},
        'sensor.garage_solaredge_se5k_power': {'state': '0'}, 'sensor.huisverbruik_nu': {'state': '0.45'},
        'select.anker_solix_solarbank_max_ac_513_operating_mode_device_runs_by_command_in_third_party_controlled': {'state': 'self_consumption'},
        'sensor.anker_solix_solarbank_max_ac_513_battery_charging_power': {'state': '0'},
    }


def patch_models(m, rec):
    """pv_model/load_model/price_history zijn de bestaande naden (module-niveau functies): vervang door de gelogde reeksen."""
    sn = rec['volledig']['snapshot']; dbg = sn['debug']
    pv = dict(zip(sn['uren'], dbg['pv'])); ld = dict(zip(sn['uren'], dbg['verbruik']))
    def fpv(ts): return pv.get(int(ts // 3600 * 3600), 0.0)
    def flf(ts):
        h = int(ts // 3600 * 3600); return ld.get(h, ld[max(ld)] if h > max(ld) else ld[min(ld)])
    m.pv_model = lambda now_ts, s: (fpv, dbg['pv_bron'], dbg['pv_factor'], 0.4, 0.2)
    m.load_model = lambda: (flf, 7, dbg['voorspelfout'])
    q75 = (sn['lam'] / 0.5 + sn['par']['aanschaf'] / (sn['par']['cycli'] * sn['par']['cap_b'])) / (sn['par']['eta'] ** 0.5)
    m.price_history = lambda: [q75] * 168
    return m
