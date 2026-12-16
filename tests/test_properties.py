"""VOORSTEL: eigenschaps-tests (property-based, zonder hypothesis: seeded random). Elke eigenschap geldt voor ALLE geldige scenario's."""
import sys, os, json, random, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import numpy as np
from planner_core import Par, solve_snapshot

N = int(os.environ.get('PROP_N', '40')); TOL = 1e-6


def rand_scen(rng):
    n = rng.randint(3, 30)
    pa = [max(0.05, rng.gauss(0.30, 0.10)) for _ in range(n)]
    pe = [max(0.0, p - rng.uniform(0.08, 0.25)) for p in pa]                       # export <= import (zoals service.py garandeert)
    net = [rng.uniform(-1.5, 0.3) if rng.random() < 0.25 else rng.uniform(0.2, 1.2) for _ in range(n)]
    frac = [1.0] * n; frac[0] = rng.choice([1.0, rng.uniform(0.1, 1.0)])
    par = dict(cap_b=rng.uniform(2, 10), eta=rng.uniform(0.7, 0.95), aanschaf=rng.choice([0.0, 1340.0]), cycli=6000.0,
               cw=rng.uniform(0.5, 3.0), dw=rng.uniform(0.5, 3.5), marge=rng.choice([0.0, 0.01]), standby=rng.choice([0.0, 0.005, 0.02]))
    return dict(par=par, net=net, prijs=pa, export=pe, s0=rng.uniform(-0.5, par['cap_b'] + 0.5), lam=rng.uniform(0, 0.4), frac=frac, full_at=None)


def cases(seed):
    rng = random.Random(seed)
    for i in range(N): yield i, rand_scen(rng)


class Eigenschappen(unittest.TestCase):
    def test_fysica_en_grenzen(self):
        for i, sn in cases(1):
            sol = solve_snapshot(sn); self.assertIsNotNone(sol, (i, sn['s0']))
            par = Par(**sn['par']); net = np.array(sn['net']); fr = np.array(sn['frac']); netf = net * fr
            a, o, s, g = sol['a'], sol['o'], sol['s'], sol['g']
            sp_ = np.concatenate([[min(max(sn['s0'], 0), par.cap_b)], s[:-1]])
            with self.subTest(i):
                np.testing.assert_allclose(s, (1 - par.standby * fr) * sp_ + par.etac * a - o / par.etad, atol=TOL)     # energiebehoud
                self.assertTrue((s >= -TOL).all() and (s <= par.cap_b + TOL).all(), 's buiten [0,cap]')
                self.assertTrue((a >= -TOL).all() and (a <= par.cw * fr + TOL).all(), 'a buiten [0, cw*frac]')
                self.assertTrue((o >= -TOL).all() and (o <= par.dw * fr + TOL).all(), 'o buiten [0, dw*frac]')
                self.assertTrue((o <= np.maximum(netf, 0) + TOL).all(), 'accu levert meer dan het verbruik (export via accu)')
                np.testing.assert_allclose(g, netf + a - o, atol=TOL)                                              # netuitwisseling = last + laden - ontladen

    def test_tegenfeiten_nooit_negatief_en_nul_als_plan_het_al_doet(self):
        for i, sn in cases(2):
            sol = solve_snapshot(sn)
            with self.subTest(i):
                for k in ('alt_ontladen', 'alt_laden'):
                    if sol[k] is not None: self.assertGreaterEqual(sol[k], -TOL)
                if sol['alt_ontladen'] is not None and abs(sol['o'][0] - sol['o0_max']) < 1e-7: self.assertLess(abs(sol['alt_ontladen']), 1e-5)
                if sol['alt_laden'] is not None and abs(sol['a'][0] - sol['a0_max']) < 1e-7: self.assertLess(abs(sol['alt_laden']), 1e-5)

    def test_kosten_monotoon(self):
        """obj stijgt met importprijs/standby, daalt met exportprijs, eta, s0, lam, cap, vermogens."""
        rng = random.Random(3)
        for i, sn in cases(3):
            base = solve_snapshot(sn)['obj']; k = rng.randrange(len(sn['net']))
            def obj(**ch):
                s2 = json.loads(json.dumps(sn))
                for key, f in ch.items():
                    if key in s2['par']: s2['par'][key] = f(s2['par'][key])
                    elif key in ('prijs', 'export'): s2[key][k] = f(s2[key][k])
                    else: s2[key] = f(s2[key])
                return solve_snapshot(s2)['obj']
            with self.subTest(i):
                self.assertGreaterEqual(obj(prijs=lambda x: x + 0.05), base - TOL, 'importprijs omhoog moet duurder zijn')
                self.assertGreaterEqual(obj(export=lambda x: x - 0.05), base - TOL, 'exportprijs omlaag moet duurder zijn')
                self.assertGreaterEqual(obj(standby=lambda x: x + 0.01), base - TOL, 'meer standby-verlies moet duurder zijn')
                self.assertLessEqual(obj(eta=lambda x: min(x + 0.03, 0.99)), base + TOL, 'beter rendement moet goedkoper zijn')
                self.assertLessEqual(obj(lam=lambda x: x + 0.05), base + TOL, 'hogere eindwaarde moet goedkoper zijn')
                self.assertLessEqual(obj(s0=lambda x: min(x + 0.5, sn['par']['cap_b'])), base + TOL, 'meer startlading moet goedkoper zijn')
                self.assertLessEqual(obj(cw=lambda x: x + 0.5), base + TOL); self.assertLessEqual(obj(dw=lambda x: x + 0.5), base + TOL)
                self.assertLessEqual(obj(cap_b=lambda x: x + 1.0), base + TOL, 'grotere accu moet goedkoper zijn')

    def test_prijsschaal_invariantie(self):
        """Alle euro-grootheden x k  =>  plan gelijk, kosten x k."""
        for i, sn in cases(4):
            k = 3.7; s2 = json.loads(json.dumps(sn))
            s2['prijs'] = [x * k for x in sn['prijs']]; s2['export'] = [x * k for x in sn['export']]; s2['lam'] *= k
            s2['par']['aanschaf'] *= k; s2['par']['marge'] *= k
            a, b = solve_snapshot(sn), solve_snapshot(s2)
            with self.subTest(i):
                self.assertAlmostEqual(b['obj'], k * a['obj'], places=5)
                self.assertAlmostEqual(float(b['o'].sum()), float(a['o'].sum()), places=4)
                np.testing.assert_allclose(b['waarde'], k * a['waarde'], atol=1e-5)

    def test_deterministisch_en_json_trouw(self):
        for i, sn in cases(5):
            a = solve_snapshot(sn); b = solve_snapshot(json.loads(json.dumps(sn)))
            with self.subTest(i): self.assertEqual(float(a['obj']), float(b['obj'])); np.testing.assert_array_equal(a['o'], b['o'])


if __name__ == '__main__': unittest.main()
