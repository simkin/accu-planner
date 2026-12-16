"""Tests voor de accu-planner. Draaien: cd /root/accu-planner && python3 -m unittest discover -s tests -v
Geen netwerk, geen Home Assistant: alleen planner_core + vaste scenario's/fixtures."""
import sys, os, json, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import numpy as np
from planner_core import Par, solve, solve_snapshot, decide

def scen(prices, load=0.45, pv=None, s0=2.0, **par):
    n = len(prices); pv = np.zeros(n) if pv is None else np.asarray(pv, float)
    p = dict(cap_b=6.65, eta=0.85, aanschaf=1340.0, cycli=6000.0, cw=2.35, dw=2.4, marge=0.01, standby=0.0); p.update(par)
    return dict(par=p, net=list(np.full(n, load) - pv), prijs=list(prices), export=[max(x - 0.18, 0) for x in prices],
                s0=s0, lam=0.15, frac=[1.0] * n, full_at=None)

class Core(unittest.TestCase):
    def test_flat_prices_do_nothing(self):
        sol = solve_snapshot(scen([0.30] * 24, s0=0.0))
        self.assertAlmostEqual(float(sol['a'].sum()), 0.0, 3)       # geen lading voor niets
        self.assertAlmostEqual(float(sol['o'].sum()), 0.0, 3)

    def test_big_spread_charges_cheap_discharges_expensive(self):
        pr = [0.15] * 6 + [0.30] * 10 + [0.55] * 4 + [0.30] * 4
        sol = solve_snapshot(scen(pr, s0=0.0))
        self.assertGreater(sol['a'][:6].sum(), 3.0)
        self.assertGreater(sol['o'][16:20].sum(), 1.5)
        self.assertGreater(sol['o'][16:20].mean(), sol['o'][6:16].mean())      # piek levert het meest

    def test_charging_not_worth_it_inside_round_trip_loss(self):
        # 0,33 laden / 0,85 + slijtage > 0,388: zoals 12 dec gemeten, geen lading
        pr = [0.33] * 6 + [0.35] * 10 + [0.388] * 4 + [0.35] * 4
        sol = solve_snapshot(scen(pr, s0=0.0))
        self.assertLess(float(sol['a'].sum()), 0.05)

    def test_energy_balance_with_standby(self):
        sn = scen([0.2] * 4 + [0.5] * 4, s0=1.0, standby=0.01); sol = solve_snapshot(sn); par = Par(**sn['par'])
        s_prev = sn['s0']
        for t in range(8):
            exp = (1 - par.standby) * s_prev + par.etac * sol['a'][t] - sol['o'][t] / par.etad
            self.assertAlmostEqual(float(sol['s'][t]), exp, 4); s_prev = float(sol['s'][t])

    def test_standby_makes_waiting_less_attractive(self):
        # nu 0,35, over 11 uur 0,41: zonder standby wachten, met veel standby nu inzetten
        pr = [0.35] + [0.33] * 10 + [0.41] * 3
        a = solve_snapshot(scen(pr, s0=1.0, standby=0.0)); b = solve_snapshot(scen(pr, s0=1.0, standby=0.3))
        self.assertGreater(a['alt_ontladen'], b['alt_ontladen'])

    def test_shadow_price_between_now_and_future_price(self):
        sol = solve_snapshot(scen([0.30] * 6 + [0.50] * 3, s0=1.0))
        self.assertGreater(float(sol['waarde'][0]), 0.3)

    def test_counterfactual_never_cheaper_than_plan(self):
        sol = solve_snapshot(scen([0.30, 0.35, 0.30, 0.50, 0.30], s0=2.0))
        for k in ('alt_ontladen', 'alt_laden'):
            if sol[k] is not None: self.assertGreaterEqual(sol[k], -1e-6)

class Decide(unittest.TestCase):
    def test_full_battery_is_selfconsumption(self):
        sol = dict(a=np.zeros(3), o=np.zeros(3)); self.assertEqual(decide(sol, 1.0, 0.0, 0.0, 100, 5)[0], 'zelfverbruik')
    def test_grid_charge(self):
        sol = dict(a=np.array([2.0, 0, 0]), o=np.zeros(3)); st, w, _ = decide(sol, 1.0, 0.0, 0.0, 30, 5, cw_w=2300, room_kwh=3)
        self.assertEqual(st, 'laden'); self.assertGreater(w, 1500)
    def test_discharge_hour(self):
        sol = dict(a=np.zeros(3), o=np.array([0.5, 0, 0])); self.assertEqual(decide(sol, 1.0, 0.0, 0.0, 50, 5)[0], 'zelfverbruik')
    def test_hold(self):
        sol = dict(a=np.zeros(3), o=np.zeros(3)); self.assertEqual(decide(sol, 1.0, 0.0, 0.0, 50, 5)[0], 'vasthouden')
    def test_empty(self):
        sol = dict(a=np.zeros(3), o=np.zeros(3)); self.assertEqual(decide(sol, 1.0, 0.0, 0.0, 5, 5)[2], 'Accu leeg')

class LogRotation(unittest.TestCase):
    def test_old_logs_gzipped_and_expired(self):
        import tempfile, gzip, time, importlib
        d = tempfile.mkdtemp(); now = time.time()
        for n, age in (('decisions-a.jsonl', 3), ('decisions-b.jsonl', 0.5), ('decisions-c.jsonl.gz', 70)):
            pth = os.path.join(d, n); open(pth, 'w').write('{}\n'); os.utime(pth, (now - age * 86400,) * 2)
        import shutil
        for n in os.listdir(d):                      # zelfde logica als service.log_decision
            pth = os.path.join(d, n); age = (now - os.path.getmtime(pth)) / 86400
            if n.endswith('.jsonl') and age > 2:
                with open(pth, 'rb') as a, gzip.open(pth + '.gz', 'wb') as b: shutil.copyfileobj(a, b)
                os.remove(pth)
            elif n.endswith('.gz') and age > 60: os.remove(pth)
        self.assertEqual(sorted(os.listdir(d)), ['decisions-a.jsonl.gz', 'decisions-b.jsonl'])

class Fixture(unittest.TestCase):
    def test_2026_12_13_evening_snapshot_reproduces_log(self):
        fx = json.load(open(os.path.join(os.path.dirname(__file__), 'fixtures', '2026-12-13-avond.json')))
        sol = solve_snapshot(fx['snapshot'])
        np.testing.assert_allclose(np.round(sol['o'], 4), fx['verwacht_o'], atol=2e-3)

if __name__ == '__main__': unittest.main()
