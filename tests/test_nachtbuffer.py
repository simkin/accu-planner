"""Nachtbuffer (Uit/Slim/Vol): om 07:00 lokaal minstens pct% vol, goedkoopste uren kiest de LP. Slim slaat dagen met veel zon over."""
import sys, os, json, glob, shutil, tempfile, unittest, datetime as dt
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from zoneinfo import ZoneInfo
import numpy as np
from planner_core import solve_snapshot, tie_break, REDEN_BEWAREN
from svc_harness import Clock, FakeHA, load_service, states_from_record, patch_models

AMS = ZoneInfo('Europe/Amsterdam')
def ts(y, mo, d, h, mi=0): return int(dt.datetime(y, mo, d, h, mi, tzinfo=AMS).timestamp())
def uren(start, n): h0 = start // 3600 * 3600; return [h0 + 3600 * i for i in range(n)]
def lokaal(h): return dt.datetime.fromtimestamp(h, AMS).hour


def sc(prices, k=None, kwh=None, s0=0.0, net=0.45, cw=2.35, **par):
    n = len(prices); p = dict(cap_b=6.65, eta=0.85, aanschaf=1340.0, cycli=10000.0, cw=cw, dw=2.4, marge=0.01, standby=0.005); p.update(par)
    return dict(par=p, net=[net] * n, prijs=list(prices), export=[0.1] * n, s0=s0, lam=0.0, frac=[1.0] * n, full_at=None,
                min_at=None if k is None else [k, kwh])


class Selectie(unittest.TestCase):
    """De pure keuzefunctie: welk uur, hoeveel, en wanneer niet."""
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp(); cls.tmp = tmp; c = Clock(ts(2026, 12, 15, 12))
        cls.m = load_service(FakeHA({}, c), c, tmp)
    @classmethod
    def tearDownClass(cls): shutil.rmtree(cls.tmp, ignore_errors=True)
    def nb(self, now, n=36, modus='Slim', zon_td=1.0, zon_tm=1.0, soc=10.0, drempel=4.0, pct=100.0):
        h = uren(now, n); return h, self.m.nachtbuffer(now, h, soc, 5.0, 7.0, 6.65, zon_td, zon_tm, modus=modus, zon_drempel=drempel, pct=pct)

    def test_uit_en_onbekend_doen_niets(self):
        for mod in ('Uit', 'banaan', ''):
            _, (mn, nb) = self.nb(ts(2026, 12, 15, 23), modus=mod); self.assertIsNone(mn); self.assertFalse(nb['actief'])

    def test_vol_om_23u_doelt_op_einde_uur_06(self):
        h, (mn, nb) = self.nb(ts(2026, 12, 15, 23), modus='Vol')
        self.assertEqual(lokaal(h[mn[0]]), 6); self.assertAlmostEqual(mn[1], 6.65, 2); self.assertTrue(nb['actief'])

    def test_na_07u_geldt_morgen(self):
        h, (mn, _) = self.nb(ts(2026, 12, 15, 7, 10), modus='Vol')
        self.assertEqual(h[mn[0]], ts(2026, 12, 16, 6))

    def test_tussen_06_en_07_is_het_lopende_uur(self):
        h, (mn, _) = self.nb(ts(2026, 12, 16, 6, 30), modus='Vol'); self.assertEqual(mn[0], 0)

    def test_buiten_prijshorizon_geen_eis(self):
        _, (mn, nb) = self.nb(ts(2026, 12, 15, 10), n=12, modus='Vol')        # prijzen tot 22:00: 07:00 morgen onbekend
        self.assertIsNone(mn); self.assertIn('buiten', nb['reden'])

    def test_slim_zon_boven_drempel_slaat_over(self):
        _, (mn, nb) = self.nb(ts(2026, 12, 15, 23), zon_tm=5.0); self.assertIsNone(mn); self.assertIn('zon', nb['reden'])
        _, (mn, _) = self.nb(ts(2026, 12, 15, 23), zon_tm=3.9); self.assertIsNotNone(mn)

    def test_slim_gebruikt_zon_van_de_dag_van_het_doel(self):
        # om 01:00 is het doel vandaag 07:00: zon_vandaag telt, zon_morgen niet
        _, (mn, _) = self.nb(ts(2026, 12, 16, 1), zon_td=9.0, zon_tm=0.0); self.assertIsNone(mn)
        _, (mn, _) = self.nb(ts(2026, 12, 15, 23), zon_td=9.0, zon_tm=0.0); self.assertIsNotNone(mn)

    def test_slim_zonder_zonverwachting_laadt(self):
        _, (mn, _) = self.nb(ts(2026, 12, 15, 23), zon_td=None, zon_tm=None); self.assertIsNotNone(mn)

    def test_vol_negeert_zon(self):
        _, (mn, _) = self.nb(ts(2026, 6, 15, 23), modus='Vol', zon_tm=30.0); self.assertIsNotNone(mn)

    def test_percentage(self):
        _, (mn, nb) = self.nb(ts(2026, 12, 15, 23), modus='Vol', pct=50.0)
        self.assertAlmostEqual(mn[1], (50 - 5) / 100 * 7.0, 3); self.assertEqual(nb['doel_pct'], 50)

    def test_zomertijd_nacht(self):
        # 28-03-2027 02:00 -> 03:00: het doel blijft 07:00 lokale tijd (CEST), en het uur ervoor begint om 06:00 CEST
        h, (mn, _) = self.nb(ts(2027, 3, 27, 22), modus='Vol')
        self.assertEqual(h[mn[0]], ts(2027, 3, 28, 6)); self.assertEqual(lokaal(h[mn[0]] + 3600), 7)
        h, (mn, _) = self.nb(ts(2026, 10, 24, 22), modus='Vol')                # wintertijd: 25-10 03:00 -> 02:00
        self.assertEqual(lokaal(h[mn[0]] + 3600), 7)


class LP(unittest.TestCase):
    """De eis in de LP: goedkoopste uren vóór het doel, nooit onoplosbaar, en eerlijke kosten."""
    def test_laadt_in_goedkoopste_uren_voor_het_doel(self):
        p = [0.30, 0.28, 0.29, 0.27, 0.31, 0.33, 0.33, 0.33]                  # vlak: zonder eis geen reden om te laden
        vrij = solve_snapshot(sc(p)); self.assertLess(float(vrij['a'].sum()), 0.05)
        sol = solve_snapshot(sc(p, k=4, kwh=4.0))
        self.assertGreaterEqual(sol['s'][4], 3.99)
        self.assertEqual(set(np.where(sol['a'] > 0.05)[0]) <= {1, 2, 3}, True, sol['a'].round(2))   # 0,28/0,29/0,27, niet 0,30/0,31
        self.assertGreater(sol['buffer_kosten'], 0.0)

    def test_onhaalbaar_doel_blijft_oplosbaar(self):
        sol = solve_snapshot(sc([0.3] * 6, k=0, kwh=6.65))                    # 1 uur x 2,35 kW: nooit 6,65 kWh
        self.assertIsNotNone(sol); self.assertGreater(sol['s'][0], 1.9); self.assertLess(sol['s'][0], 2.2)

    def test_geen_eis_geen_kosten(self):
        self.assertIsNone(solve_snapshot(sc([0.3] * 6))['buffer_kosten'])

    def test_volle_buffer_wordt_s_nachts_niet_leeggetrokken_door_tie_break(self):
        """Na het bereiken van het doel mag de tie-break de accu niet vóór 07:00 aanspreken: de LP rekent het herladen mee."""
        p = [0.29, 0.29, 0.29, 0.36, 0.36, 0.36]
        sol = solve_snapshot(sc(p, k=2, kwh=6.6, s0=6.65))
        st, w, reden, tb = tie_break('vasthouden', 0, REDEN_BEWAREN, sol, 100.0, 5.0, False, 0.02, 0.01)
        self.assertFalse(tb['vuurt'], tb); self.assertEqual(st, 'vasthouden')


class ServiceCyclus(unittest.TestCase):
    """Eén echte cyclus met nep-HA op een gelogde nacht: helper aan -> eis in snapshot + uitleg in attributen en logboek."""
    REC = os.path.join(os.path.dirname(__file__), 'fixtures', 'golden-2026-12-14-nacht.jsonl')
    def setUp(self):
        with open(self.REC) as f: recs = [json.loads(l) for l in f if l.strip()]
        r = [x for x in recs if 'volledig' in x][0]
        self.tmp = tempfile.mkdtemp(); self.clock = Clock(dt.datetime.fromisoformat(r['t']).timestamp())
        states = states_from_record(r)
        states['input_select.accu_nachtbuffer'] = {'state': 'Vol', 'attributes': {}}
        self.ha = FakeHA(states, self.clock); self.m = load_service(self.ha, self.clock, self.tmp); patch_models(self.m, r); self.r = r
    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)
    def test_eis_staat_in_snapshot_en_attributen(self):
        self.m.cycle()
        snap = self.m.LAST.get('snap'); self.assertIsNotNone(snap)
        nb = None
        for p, d in self.ha.posts:
            if isinstance(d, dict) and (d.get('attributes') or {}).get('nachtbuffer') is not None: nb = d['attributes']['nachtbuffer']
        self.assertIsNotNone(nb, 'nachtbuffer ontbreekt in sensor.accu_plan')
        self.assertTrue(nb['actief'], nb)                                          # gelogde nacht: 07:00 ligt binnen de prijshorizon
        self.assertIsNotNone(snap['min_at']); self.assertEqual(lokaal(snap['uren'][snap['min_at'][0]] + 3600), 7)
        self.assertIn('kosten', nb)
        self.assertEqual(nb['modus'], 'Vol')


if __name__ == '__main__':
    unittest.main()


class CrashRegressie(ServiceCyclus):
    """Live 16-12 03:14-04:59: alt_ontladen gevuld, alt_ontladen_kwh None (volledig-uur-probe onoplosbaar onder de nachtbuffer) -> TypeError in de uitlegtekst."""
    def test_alt_ontladen_zonder_per_kwh_crasht_niet(self):
        echt = self.m.solve_snapshot
        def nep(sn):
            sol = echt(sn)
            if sol is not None: sol['alt_ontladen'] = 0.12; sol['alt_ontladen_kwh'] = None
            return sol
        self.m.solve_snapshot = nep
        out = self.m.cycle()
        recs = []
        for p in sorted(glob.glob(self.m.LOGDIR + '/decisions-*.jsonl')):
            with open(p) as f: recs += [json.loads(l) for l in f]
        self.assertTrue(recs and all('stand' in r for r in recs), [r.get('fout', '')[-200:] for r in recs if 'stand' not in r])


class CrashMelding(ServiceCyclus):
    """r3-ops M1/M2: uitlegfouten laten de cyclus niet vallen; echte codefouten >=3x -> melding, bij herstel bijgewerkt."""
    def notes(self): return [d for p, d in self.ha.posts if isinstance(d, dict) and d.get('notification_id') == 'accu_crash']
    def test_uitlegfout_valt_niet(self):
        echt = self.m.solve_snapshot
        def nep(sn):
            sol = echt(sn)
            if sol is not None: sol['buffer_kosten'] = 'kapot'      # alleen in de uitleg gebruikt
            return sol
        self.m.solve_snapshot = nep
        b = self.m.cycle(); self.assertIn('stand', b); self.assertIn('uitleg_fout', self.m.LAST)
    def test_drie_crashes_melden_en_herstel_werkt_bij(self):
        echt = self.m._cycle
        def stuk(): raise TypeError('test')
        self.m._cycle = stuk
        for i in range(3):
            with self.assertRaises(TypeError): self.m.cycle()
            self.clock.t += 60
        self.assertEqual(len(self.notes()), 1); self.assertIn('fout in de code', self.notes()[0]['title'])
        self.assertTrue(os.path.exists(os.path.join(self.tmp, 'crash.json')))
        self.m._cycle = echt; self.m.cycle()
        self.assertEqual(len(self.notes()), 2); self.assertIn('verholpen', self.notes()[1]['title'])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'crash.json')))
    def test_netwerkfout_meldt_niet(self):
        def weg(): raise ConnectionError('HA weg')
        self.m._cycle = weg
        for i in range(5):
            with self.assertRaises(ConnectionError): self.m.cycle()
        self.assertEqual(self.notes(), [])


class VolEenmalig(ServiceCyclus):
    """r3-econ MEDIUM-1: Vol vervalt na het eerstvolgende 07:00-doel naar Slim."""
    def test_vol_springt_na_0705_terug_naar_slim(self):
        self.m.cycle(); self.assertIn('vol_tot', json.load(open(self.m.STATE_FILE)))
        doel = json.load(open(self.m.STATE_FILE))['vol_tot']; self.assertEqual(lokaal(doel), 7)
        self.clock.t = doel + 360; self.m.cycle()
        sel = [d for p_, d in self.ha.posts if p_.endswith('/input_select/select_option')]
        self.assertEqual(sel, [{'entity_id': 'input_select.accu_nachtbuffer', 'option': 'Slim'}])
        self.assertNotIn('vol_tot', json.load(open(self.m.STATE_FILE)))
    def test_niet_voor_het_doel(self):
        self.m.cycle(); self.clock.t += 600; self.m.cycle()
        self.assertFalse([d for p_, d in self.ha.posts if p_.endswith('/input_select/select_option')])

class KostenExclMarge(unittest.TestCase):
    def test_excl_marge_kleiner_en_niet_negatief(self):
        p = [0.30, 0.28, 0.29, 0.27, 0.31, 0.33, 0.33, 0.33]
        sol = solve_snapshot(sc(p, k=4, kwh=4.0))
        self.assertLess(sol['buffer_kosten_excl_marge'], sol['buffer_kosten']); self.assertGreaterEqual(sol['buffer_kosten_excl_marge'], 0.0)
