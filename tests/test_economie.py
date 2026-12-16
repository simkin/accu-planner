"""VOORSTEL-tests met onafhankelijk orakel (gesloten formules), geen herhaling van de solver-vergelijkingen.
Draaien naast de bestaande tests: python3 -m unittest discover -s tests"""
import sys, os, math, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import numpy as np
from planner_core import Par, solve_snapshot, decide


ETA, ETAD, WEAR, MARGE = 0.85, math.sqrt(0.85), 1340.0 / (6000.0 * 6.65), 0.01     # onafhankelijk van Par: gesloten formule, niet par.wear


def sc(prices, net=0.45, s0=2.0, lam=0.0, frac=None, pe=None, full_at=None, **par):
    """Scenario als snapshot. net: scalar of lijst (kWh per uur, negatief = zonoverschot). lam=0 tenzij de test het nodig heeft."""
    n = len(prices)
    p = dict(cap_b=6.65, eta=0.85, aanschaf=1340.0, cycli=6000.0, cw=2.35, dw=2.4, marge=0.01, standby=0.0); p.update(par)
    netv = list(np.full(n, net, float)) if np.isscalar(net) else list(net)
    return dict(par=p, net=netv, prijs=list(prices), export=[max(x - 0.18, 0) for x in prices] if pe is None else list(pe),
                s0=s0, lam=lam, frac=[1.0] * n if frac is None else list(frac), full_at=full_at)


class Economie(unittest.TestCase):
    def test_break_even_laden_ontladen(self):
        """Laden tegen pc en ontladen tegen pd loont precies vanaf pd* = pc/eta + wear/etad + marge. Pint eta, wear en marge op +-0,001."""
        pc = 0.20
        be = pc / ETA + WEAR / ETAD + MARGE
        for delta, laadt in ((+0.001, True), (-0.001, False)):
            sol = solve_snapshot(sc([pc] * 3 + [be + delta] * 3, s0=0.0))
            self.assertEqual(float(sol['a'].sum()) > 0.1, laadt, (delta, sol['a'].round(3)))

    def test_eindwaarde_lam_is_waarde_per_opgeslagen_kwh(self):
        """Ontladen loont zolang etad*p - wear - marge*etad > lam. Pint teken en schaal van lam."""
        p = 0.30
        thr = ETAD * p - WEAR - MARGE * ETAD
        for lam, houdt in ((thr + 0.001, True), (thr - 0.001, False)):
            sol = solve_snapshot(sc([p] * 4, s0=1.0, lam=lam))
            self.assertEqual(float(sol['o'].sum()) < 0.05, houdt, (lam, sol['o'].round(3)))

    def test_standby_exponentieel_verval_zonder_actie(self):
        """Geen last (net=0) en geen reden om te laden: s_t = s0*(1-sb)^(t+1). Onafhankelijk van de matrixopbouw."""
        sol = solve_snapshot(sc([0.30] * 6, net=0.0, s0=2.0, standby=0.01))
        np.testing.assert_allclose(sol['s'], [2.0 * 0.99 ** (t + 1) for t in range(6)], atol=1e-6)

    def test_deeluur_begrenst_energie_en_vermogen(self):
        """Uur 0 is half voorbij (frac 0,5): o <= netf = net*0,5 en o <= dw*0,5; a <= cw*0,5."""
        pr = [0.60] + [0.20] * 3; fr = [0.5, 1, 1, 1]
        self.assertAlmostEqual(solve_snapshot(sc(pr, net=1.0, s0=5.0, dw=0.8, frac=fr))['o'][0], 0.4, 5)   # dw*frac bindt
        self.assertAlmostEqual(solve_snapshot(sc(pr, net=1.0, s0=5.0, dw=3.5, frac=fr))['o'][0], 0.5, 5)   # net*frac bindt
        self.assertAlmostEqual(solve_snapshot(sc([0.01] + [0.60] * 3, net=1.0, s0=0.0, cw=2.0, frac=fr))['a'][0], 1.0, 5)   # cw*frac bindt

    def test_accu_exporteert_niet_via_ontladen(self):
        sol = solve_snapshot(sc([0.60] * 4, net=0.2, s0=6.0, pe=[0.55] * 4))
        self.assertTrue((sol['o'] <= 0.2 + 1e-9).all(), sol['o']); self.assertTrue((sol['g'] >= -1e-9).all(), sol['g'])

    def test_zonoverschot_opslaan_of_exporteren_hangt_van_exportprijs(self):
        net = [-2.0, 0.5, 0.5, 0.5]; pr = [0.70, 0.50, 0.50, 0.50]
        low = solve_snapshot(sc(pr, net=net, s0=0.0, pe=[0.05] * 4))
        self.assertAlmostEqual(low['a'][0], 1.5 / 0.85, 4)                                          # export weinig waard: sla op wat later nodig is (1,5 kWh / eta)
        high = solve_snapshot(sc(pr, net=net, s0=0.0, pe=[0.60, 0.40, 0.40, 0.40]))                 # export (0,60) > opslaan (eta*0,50 - slijtage)
        self.assertLess(high['a'][0], 0.01); self.assertAlmostEqual(high['g'][0], -2.0, 5)

    def test_export_boven_importprijs_geeft_geen_oplossing(self):
        """Voorwaarde pe <= pa: anders is de LP onbegrensd (importeren + exporteren tegelijk). Nu: stil None. Zie voorstel: assert/clamp in solve()."""
        self.assertIsNone(solve_snapshot(sc([0.30] * 3, pe=[0.40] * 3)))

    def test_s0_buiten_bereik_blijft_oplosbaar(self):
        for s0 in (-1.0, 0.0, 6.65, 8.0, 100.0):
            self.assertIsNotNone(solve_snapshot(sc([0.3] * 6, net=0.0, s0=s0, lam=0.1)), s0)

    def test_kalibratie_vol_op_uur_en_onhaalbaar(self):
        sn = sc([0.30] * 6, s0=1.0, full_at=3)
        self.assertGreaterEqual(solve_snapshot(sn)['s'][3], 6.65 * 0.995 - 1e-6)
        sn['full_at'] = None; self.assertLess(solve_snapshot(sn)['s'][3], 6.0)                      # zonder eis geen reden om vol te laden
        self.assertIsNone(solve_snapshot(sc([0.30] * 4, s0=0.0, full_at=1, cw=0.5)))               # 2 uur x 0,5 kW is niet genoeg

    def test_tegenfeit_analytisch_en_nul_als_plan_het_al_doet(self):
        # prijs stijgt (onder break-even 0,399, dus geen bijladen): nu ontladen verspilt energie aan het goedkope uur: extra kosten = o0_max*(0,38-0,30)
        sol = solve_snapshot(sc([0.30, 0.38, 0.38], s0=0.8))
        self.assertAlmostEqual(sol['alt_ontladen'], 0.45 * 0.08, 5)
        # plan ontlaadt nu al maximaal -> tegenfeit kost niets
        sol = solve_snapshot(sc([0.60, 0.20, 0.20], s0=2.0))
        self.assertAlmostEqual(sol['o'][0], sol['o0_max'], 6); self.assertAlmostEqual(sol['alt_ontladen'], 0.0, 6)
        sol = solve_snapshot(sc([0.01] + [0.60] * 6, net=1.0, s0=0.0))
        self.assertAlmostEqual(sol['a'][0], sol['a0_max'], 6); self.assertAlmostEqual(sol['alt_laden'], 0.0, 6)
        # laden nu terwijl het plan wacht kost wel iets
        # laden nu (0,40) terwijl het plan niets doet: 2,35 kWh inkoop; daarna ontladen we alle 3 uur (o <= 0,45 = verbruik): bespaart 0,45*(0,40+0,20+0,20), kost slijtage+marge over 1,35 kWh
        sol = solve_snapshot(sc([0.40, 0.20, 0.20], s0=0.0))
        self.assertAlmostEqual(sol['alt_laden'], 0.40 * 2.35 - 0.45 * (0.20 + 0.20) + 0.90 * (WEAR / ETAD + MARGE), 5)   # r2: tegenfeit laden zonder gelijktijdig ontladen (o0_fix=0)

    def test_schaduwprijs_is_afgeleide_van_de_kosten(self):
        """waarde[0] = -d(obj)/d(opslagbalans). Controle met eindige differentie op s0: -(1-sb)*waarde[0]."""
        sn = sc([0.30] * 4 + [0.50] * 3, s0=1.0, standby=0.01); w = solve_snapshot(sn)['waarde'][0]; d = 0.01
        up = dict(sn, s0=sn['s0'] + d); dn = dict(sn, s0=sn['s0'] - d)
        fd = (solve_snapshot(up)['obj'] - solve_snapshot(dn)['obj']) / (2 * d)
        self.assertAlmostEqual(fd, -(1 - 0.01) * w, 4)

    def test_par_args_roundtrip(self):
        p = Par(cap_b=5.5, eta=0.8, aanschaf=1000.0, cycli=5000.0, cw=1.5, dw=2.0, marge=0.02, standby=0.004)
        self.assertEqual(vars(p), vars(Par(**p.args)))


def S(a=0.0, o=0.0):
    return dict(a=np.array([a, 0, 0]), o=np.array([o, 0, 0]))


class DecideTabel(unittest.TestCase):
    """Elke tak van decide() met grenswaarden. (kwargs, verwacht (stand, w, reden-begin))"""
    CASES = [
        # naam, sol, args, kwargs, verwacht
        ('vol 99.5', S(), (1.0, 0, 0, 99.5, 5), {}, ('zelfverbruik', 0, 'Accu vol')),
        ('net niet vol 99.4', S(), (1.0, 0, 0, 99.4, 5), {}, ('vasthouden', 0, 'Lading bewaren')),
        ('net niet vol 95', S(), (1.0, 0, 0, 95, 5), {}, ('vasthouden', 0, 'Lading bewaren')),
        ('laden 2000 W', S(a=2.0), (1.0, 0, 0, 30, 5), dict(cw_w=2300, room_kwh=3), ('laden', 2000, 'Goedkoop')),
        ('laden begrensd op cw_w', S(a=2.0), (1.0, 0, 0, 30, 5), dict(cw_w=1500, room_kwh=3), ('laden', 1500, 'Goedkoop')),
        ('laden afgerond op 50 W', S(a=1.234), (1.0, 0, 0, 30, 5), dict(cw_w=2300, room_kwh=3), ('laden', 1200, 'Goedkoop')),
        ('laden minimaal 300 W (g0=200)', S(a=0.2), (1.0, 0, 0, 30, 5), dict(cw_w=2300, room_kwh=3), ('laden', 300, 'Goedkoop')),
        ('laden + gemeten zon telt mee (g0+m)', S(a=1.0), (1.0, 0, 400, 30, 5), dict(cw_w=2300, room_kwh=3), ('laden', 1400, 'Goedkoop')),
        ('deeluur: a0 = a/frac (0,4 kWh in 0,5 u = 800 W)', S(a=0.4), (0.5, 0, 0, 30, 5), dict(cw_w=2300, room_kwh=3), ('laden', 800, 'Goedkoop')),
        ('zon-deel niet uit net: a0=sf=500', S(a=0.5), (1.0, 0.5, 500, 30, 5), dict(cw_w=2300, room_kwh=3), ('zelfverbruik', 0, 'Zon laadt')),
        ('hysterese: g0=120 niet in_laden -> niet starten', S(a=0.12), (1.0, 0, 0, 30, 5), dict(room_kwh=3), ('vasthouden', 0, 'Klein laadrestje')),
        ('hysterese: g0=120 wel in_laden -> doorgaan', S(a=0.12), (1.0, 0, 0, 30, 5), dict(room_kwh=3, in_laden=True), ('laden', 300, 'Goedkoop')),
        ('ruimte 0,1: niet starten', S(a=1.0), (1.0, 0, 0, 30, 5), dict(room_kwh=0.1), ('vasthouden', 0, 'Klein laadrestje')),
        ('ruimte 0,1: doorgaan als in_laden', S(a=1.0), (1.0, 0, 0, 30, 5), dict(room_kwh=0.1, in_laden=True), ('laden', 1000, 'Goedkoop')),
        ('ruimte 0,01: ook in_laden stopt', S(a=1.0), (1.0, 0, 0, 30, 5), dict(room_kwh=0.01, in_laden=True), ('vasthouden', 0, 'Klein laadrestje')),
        ('zon blijft uit', S(a=0.5), (1.0, 0.4, 50, 50, 5), dict(room_kwh=3), ('vasthouden', 0, 'Verwachte zon blijft uit')),
        ('zon blijft uit, maar accu al leeg -> zon laadt', S(a=0.5), (1.0, 0.4, 50, 6, 5), dict(room_kwh=3), ('zelfverbruik', 0, 'Zon laadt')),
        ('zon komt wel (meting hoog)', S(a=0.5), (1.0, 0.4, 500, 50, 5), dict(room_kwh=3), ('zelfverbruik', 0, 'Zon laadt')),
        ('zon >= helft van a0, meting laag, sf klein', S(a=0.3), (1.0, 0.15, 0, 50, 5), dict(room_kwh=3), ('zelfverbruik', 0, 'Zon laadt')),
        ('geen meting -> m=sf', S(a=0.5), (1.0, 0.4, None, 50, 5), dict(room_kwh=3), ('zelfverbruik', 0, 'Zon laadt')),
        ('klein netrestje: bewaren', S(a=0.2), (1.0, 0, 0, 50, 5), dict(room_kwh=0.0), ('vasthouden', 0, 'Klein laadrestje')),
        ('duur uur', S(o=0.5), (1.0, 0, 0, 50, 5), {}, ('zelfverbruik', 0, 'Duur uur')),
        ('o0 net onder drempel (99 W) = bewaren', S(o=0.099), (1.0, 0, 0, 50, 5), {}, ('vasthouden', 0, 'Lading bewaren')),
        ('accu leeg op lim+1', S(), (1.0, 0, 0, 6, 5), {}, ('zelfverbruik', 0, 'Accu leeg')),
        ('accu net boven leeg', S(), (1.0, 0, 0, 6.5, 5), {}, ('vasthouden', 0, 'Lading bewaren')),
        ('onverwacht zonoverschot (m=sf+300)', S(), (1.0, 0, 300, 50, 5), {}, ('zelfverbruik', 0, 'Onverwacht')),
        ('onverwacht zonoverschot net niet (m=sf+299)', S(), (1.0, 0, 299, 50, 5), {}, ('vasthouden', 0, 'Lading bewaren')),
        ('negatieve meting telt als 0 (g0+m)', S(a=2.0), (1.0, 0, -500, 30, 5), dict(cw_w=2300, room_kwh=3), ('laden', 2000, 'Goedkoop')),
        ('negatieve zonprognose telt als 0 (g0)', S(a=2.0), (1.0, -0.3, 0, 30, 5), dict(cw_w=2300, room_kwh=3), ('laden', 2000, 'Goedkoop')),
        ('deeluur 0,25: 0,2 kWh in 15 min = 800 W', S(a=0.2), (0.25, 0, 0, 30, 5), dict(cw_w=2300, room_kwh=3), ('laden', 800, 'Goedkoop')),
        ('soc onbekend (None) is niet leeg', S(), (1.0, 0, 0, None, 5), {}, ('vasthouden', 0, 'Lading bewaren')),
        ('ruimte exact op drempel 0,2 start wel', S(a=1.0), (1.0, 0, 0, 30, 5), dict(room_kwh=0.2), ('laden', 1000, 'Goedkoop')),
        ('onverwacht zonoverschot maar accu >= 95%', S(), (1.0, 0, 800, 96, 5), {}, ('vasthouden', 0, 'Lading bewaren')),
    ]

    def test_tabel(self):
        for naam, sol, args, kw, (st, w, rd) in self.CASES:
            with self.subTest(naam):
                r = decide(sol, *args, **kw)
                self.assertEqual((r[0], r[1]), (st, w)); self.assertTrue(r[2].startswith(rd), r[2])


if __name__ == '__main__': unittest.main()
