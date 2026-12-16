"""LOW-fixes na ronde 3 (2026-12-16): elk met een test die op de vorige versie faalt."""
import sys, os, json, glob, shutil, tempfile, unittest, datetime as dt
sys.path.insert(0, os.path.dirname(__file__)); sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import numpy as np
from planner_core import solve_snapshot, decide, REDEN_RESTJE
from svc_harness import Clock, FakeHA, load_service, states_from_record, patch_models
from test_nachtbuffer import sc, ServiceCyclus, lokaal, ts, AMS


class Kern(unittest.TestCase):
    def test_probe_status_onoplosbaar_onder_nachtbuffer(self):          # r3-LP-7
        sol = solve_snapshot(sc([0.30, 0.30, 0.40], k=1, kwh=6.5, s0=4.5))
        self.assertEqual(sol['probe_status'], 'onoplosbaar'); self.assertIsNone(sol['alt_ontladen_kwh'])
    def test_probe_status_ok_en_geen_lading(self):
        self.assertEqual(solve_snapshot(sc([0.30] * 3 + [0.45] * 3, s0=2.0))['probe_status'], 'ok')
        self.assertEqual(solve_snapshot(sc([0.30] * 6, s0=0.0))['probe_status'], 'geen_lading')
    def test_alt_laden_ook_bij_hoge_lading(self):                       # r3-LP-5: was None boven ~68% (a0_min > vrije ruimte)
        sol = solve_snapshot(sc([0.20] + [0.45] * 5, s0=6.0))
        self.assertIsNotNone(sol['alt_laden'])
    def test_doorladen_op_de_uurgrens(self):                             # r3-LP-6
        sol = dict(a=np.array([0.003, 2.0, 2.0]), o=np.zeros(3))
        st, w, r = decide(sol, 0.1, 0.0, 0.0, 40.0, 5.0, cw_w=2300, room_kwh=3.0, in_laden=True)    # 0,1 = wat de service echt doorgeeft (klem)
        self.assertEqual((st, w), ('laden', 2000))
        st, w, r = decide(sol, 0.05, 0.0, 0.0, 40.0, 5.0, cw_w=2300, room_kwh=3.0, in_laden=False)
        self.assertNotEqual(st, 'laden')                                 # niet opnieuw beginnen als hij niet al laadt
    def test_zonhysterese(self):                                         # r3-qa L3
        sol = dict(a=np.zeros(3), o=np.zeros(3))
        self.assertEqual(decide(sol, 1.0, 0.0, 200.0, 50, 5)[2], 'Lading bewaren voor een beter uur')
        self.assertTrue(decide(sol, 1.0, 0.0, 200.0, 50, 5, in_zon=True)[2].startswith('Onverwacht zonoverschot'))


class Service(ServiceCyclus):
    def test_laad_factor_verlaagt_cw_in_het_model(self):                 # r3-LP-2
        self.m.cycle(); cw1 = self.m.LAST['snap']['par']['cw']
        with open(self.m.TUNING_FILE, 'w') as f: json.dump({'laad_factor': 0.9}, f)
        self.clock.t += 60; self.m.cycle(); cw2 = self.m.LAST['snap']['par']['cw']
        self.assertAlmostEqual(cw2 / cw1, 0.9, 3)                       # default 1,0: het apparaat volgt het commando (gemini)
    def test_sturing_helper_onbekend_bij_ha_start(self):                 # r3-ops L1
        self.m.cycle()
        self.ha.states['input_boolean.accu_sturing'] = {'state': 'unavailable', 'attributes': {}}
        self.clock.t += 60; b = self.m.cycle()
        self.assertNotEqual(b['reden'], 'Sturing staat uit')
        self.ha.states['input_boolean.accu_sturing'] = {'state': 'off', 'attributes': {}}
        self.clock.t += 60; self.assertEqual(self.m.cycle()['reden'], 'Sturing staat uit')
    def test_probe_status_in_volledig_record(self):                     # r3-LP-7 / r3-qa L7 (N08)
        self.m.cycle()
        recs = []
        for p in sorted(glob.glob(self.m.LOGDIR + '/decisions-*.jsonl')):
            with open(p) as f: recs += [json.loads(l) for l in f]
        v = [r['volledig'] for r in recs if r.get('volledig')][-1]
        self.assertIn('probe_status', v['uit']); self.assertIn('nachtbuffer', v['attrs']); self.assertIsNotNone(v['snapshot']['min_at'])
    def test_melding_prijzen_morgen_ontbreken_na_18u(self):              # r3-ops L3
        notes = lambda: [d for p, d in self.ha.posts if isinstance(d, dict) and d.get('notification_id') == 'accu_prijzen']
        guard = self.m.apply_guards
        def g(base, attrs, s):
            attrs['horizon_uren'] = 5; return guard(base, attrs, s)
        self.m.apply_guards = g
        d = dt.datetime.fromtimestamp(self.clock.t, AMS)
        self.clock.t = ts(d.year, d.month, d.day, 18, 30) if d.hour < 18 else self.clock.t
        self.m.cycle(); self.assertEqual(len(notes()), 1)
        self.clock.t += 60; self.m.cycle(); self.assertEqual(len(notes()), 1)      # niet elke minuut


if __name__ == '__main__': unittest.main()


class UurgrensEchteSnapshot(unittest.TestCase):
    """gemini MEDIUM: op de echte 02:57-snapshot van 16-12 moest hij doorladen naar uur 03."""
    def test_0257(self):
        import json as _j
        r = _j.load(open(os.path.join(os.path.dirname(__file__), 'fixtures', '2026-12-16-0257-uurgrens.json')))   # vaste fixture: log roteert weg
        sn = r['snapshot']; di = r['decide_in']
        sol = solve_snapshot(sn)
        s1 = di.get('surplus1_fc_kwh', 0.0)
        st, w, _ = decide(sol, di['frac0'], di['surplus_fc_kwh'], di['surplus_meas_w'], di['soc'], di['lim'], cw_w=di['cw_w'], room_kwh=di['room_kwh'], in_laden=True, surplus1_fc_kwh=s1)
        self.assertEqual(st, 'laden', (r['t'], di['frac0'], sol['a'][:2]))


class UurgrensZonInUur1(unittest.TestCase):
    """gemini-2 MEDIUM: volgend uur laadt uit ZON -> op de uurgrens niet van het net gaan laden."""
    def test_zon_in_uur1_geen_netladen(self):
        sol = dict(a=np.array([0.0, 2.0, 0.0, 0.0]), o=np.array([0.05, 0.0, 0.0, 0.0]))
        st, w, r = decide(sol, 0.1, 0.0, 0.0, 40.0, 5.0, cw_w=2300, room_kwh=3.0, in_laden=True, surplus1_fc_kwh=2.0)
        self.assertNotEqual(st, 'laden', (st, w, r))
    def test_netdeel_uur1_wel_doorladen(self):
        sol = dict(a=np.array([0.0, 2.0, 0.0, 0.0]), o=np.zeros(4))
        st, w, r = decide(sol, 0.1, 0.0, 0.0, 40.0, 5.0, cw_w=2300, room_kwh=3.0, in_laden=True, surplus1_fc_kwh=0.5)
        self.assertEqual((st, w), ('laden', 1500))
    def test_lp_reproductie_gemini(self):
        """net=[0.5,-2,0.5,0.5], pa=[.32,.35,.35,.35], pe=.10, s0=2.0, frac0=0.1: echte LP."""
        from planner_core import Par, solve
        net = np.array([0.5, -2.0, 0.5, 0.5]); par = Par(eta=0.80, cycli=10000.0, cw=2.3, dw=2.3, standby=0.005)
        sol = solve(net, [0.32, 0.35, 0.35, 0.35], [0.10] * 4, 2.0, par, 0.0, frac=np.array([0.1, 1, 1, 1]))
        self.assertIsNotNone(sol)
        sur1 = max(-net[1], 0.0)
        st, w, r = decide(sol, 0.1, 0.0, 0.0, 40.0, 5.0, cw_w=2300, room_kwh=3.0, in_laden=True, surplus1_fc_kwh=sur1)
        self.assertNotEqual(st, 'laden', (st, w, r, sol['a'][:2]))
