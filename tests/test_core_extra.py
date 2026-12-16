"""r1b: aanvullende kern-tests met onafhankelijke (handrekenbare) orakels. Doodt N02, N03, N05; pint bug r1b-F3 (tegenfeit)."""
import sys, os, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import numpy as np
from planner_core import solve_snapshot, decide


def sn(prices, net, s0, par=None, **kw):
    p = dict(cap_b=6.65, eta=0.85, aanschaf=1340.0, cycli=6000.0, cw=2.35, dw=2.4, marge=0.01, standby=0.0); p.update(par or {})
    d = dict(par=p, net=list(net), prijs=list(prices), export=[max(x - 0.18, 0) for x in prices], s0=s0, lam=0.0,
             frac=[1.0] * len(prices), full_at=None)
    d.update(kw); return d


class Tegenfeit(unittest.TestCase):
    def test_nu_ontladen_dat_kalibratie_onhaalbaar_maakt_heeft_geen_tegenfeit(self):
        # vol (>= 99,5%) op uur 2 lukt alleen met 3 uur volle laadstroom (0,2 + 3 x 2,35 x 0,922 = 6,70 >= 6,62);
        # nu ook 0,45 kWh ontladen (-0,49 opgeslagen) maakt dat onhaalbaar -> geen tegenfeit (None), niet 0,0 en niet 'zonder eis'
        sol = solve_snapshot(sn([0.20] * 3 + [0.40] * 3, [0.45] * 6, s0=0.2, full_at=2))
        self.assertIsNotNone(sol)
        self.assertIsNone(sol['alt_ontladen'])

    def test_tegenfeit_nu_ontladen_is_de_echte_zelfverbruik_actie(self):
        # handrekenbaar (eta 1, geen slijtage/marge): plan bewaart 0,5 kWh voor uur 1 (0,50). Nu ontladen (0,10) betekent
        # uur 1 uit het net: kosten 0,5*0,50 - 0,5*0,10 = 0,20. Productie meldt 0,00 (ontladen + tegelijk bijladen in uur 0).
        s = sn([0.10, 0.50], [0.5, 0.5], s0=0.5, par=dict(cap_b=5.0, eta=1.0, aanschaf=0.0, cw=2.0, dw=2.0, marge=0.0))
        s['export'] = [0.0, 0.0]
        self.assertAlmostEqual(solve_snapshot(s)['alt_ontladen'], 0.20, 6)


class DecideAanvulling(unittest.TestCase):
    def test_gemeten_zon_boven_100W_laat_zon_de_accu_laden(self):
        sol = dict(a=np.array([1.0, 0, 0]), o=np.zeros(3))
        # plan wil 1 kW laden, prognose 0,3 kWh zon (< helft), te weinig ruimte om netladen te starten
        self.assertEqual(decide(sol, 1.0, 0.3, 150, 50, 5, cw_w=2300, room_kwh=0.1)[:2], ('zelfverbruik', 0))   # 150 W gemeten
        self.assertEqual(decide(sol, 1.0, 0.3, 90, 50, 5, cw_w=2300, room_kwh=0.1)[:2], ('vasthouden', 0))     # 90 W: niet


if __name__ == '__main__': unittest.main()
