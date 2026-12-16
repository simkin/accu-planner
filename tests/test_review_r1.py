"""Tests voor de fixes uit review-ronde 1 (14-12): tie-break per kWh + hysterese, tegenfeit = zelfverbruik-actie, tuning-validatie,
atomaire state, klokstap, NaN-veilig loggen. Elk orakel is handrekenbaar of een invariant, niet een kopie van de code."""
import sys, os, json, math, shutil, tempfile, unittest, glob, datetime as dt
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H); sys.path.insert(0, os.path.dirname(H))
import numpy as np
from planner_core import solve_snapshot, decide, tie_break, REDEN_BEWAREN, REDEN_RESTJE
from svc_harness import Clock, FakeHA, load_service, states_from_record, patch_models
NACHT = [json.loads(l) for l in open(os.path.join(H, 'fixtures', 'golden-2026-12-14-nacht.jsonl'))]


def sn(prices, net, s0, frac=None, par=None, **kw):
    p = dict(cap_b=6.65, eta=0.85, aanschaf=1340.0, cycli=6000.0, cw=2.35, dw=2.4, marge=0.01, standby=0.0); p.update(par or {})
    d = dict(par=p, net=list(net), prijs=list(prices), export=[max(x - 0.18, 0) for x in prices], s0=s0, lam=0.0,
             frac=list(frac) if frac is not None else [1.0] * len(prices), full_at=None); d.update(kw); return d


class Tegenfeit(unittest.TestCase):
    def test_per_kwh_maat_is_schaalvrij_in_uurfractie(self):
        pr = [0.30] + [0.30] * 5 + [0.45] * 4
        a = solve_snapshot(sn(pr, [0.5] * 10, s0=1.2, frac=[1.0] + [1.0] * 9))
        b = solve_snapshot(sn(pr, [0.5] * 10, s0=1.2, frac=[0.25] + [1.0] * 9))
        self.assertGreater(a['alt_ontladen_kwh'], 0.05)
        self.assertAlmostEqual(a['alt_ontladen_kwh'], b['alt_ontladen_kwh'], delta=0.15 * a['alt_ontladen_kwh'])   # live bug: absoluut bedrag kromp 4x
        self.assertGreater(a['alt_ontladen'], 2.5 * b['alt_ontladen'])                                              # het absolute bedrag wél (bewijst de oude fout)

    def test_per_kwh_maat_hangt_niet_af_van_hoeveelheid_lading(self):
        pr = [0.30] * 6 + [0.45] * 4
        r = [solve_snapshot(sn(pr, [0.5] * 10, s0=s))['alt_ontladen_kwh'] for s in (1.8, 1.2, 0.6)]   # lading < latere vraag (4 x 0,5 = 2 kWh): anders levert de accu nu sowieso
        self.assertAlmostEqual(r[0], r[1], delta=0.01); self.assertAlmostEqual(r[0], r[2], delta=0.01)

    def test_tegenfeit_laadt_nooit_bij_en_is_fysiek_haalbaar(self):
        # lege voorraad: nu ontladen kan niet -> geen tegenfeit (live: bij 5-8% werd bijladen gebruikt om 'ontladen' haalbaar te maken)
        s = solve_snapshot(sn([0.30] * 3 + [0.45] * 3, [0.5] * 6, s0=0.0))
        self.assertIsNone(s['alt_ontladen']); self.assertIsNone(s['alt_ontladen_kwh'])

    def test_handrekening_per_kwh(self):
        # eta 1, geen slijtage/marge: plan bewaart 0,5 kWh voor uur 1 (0,50), nu is 0,10 -> 0,40 per kWh
        s = sn([0.10, 0.50], [0.5, 0.5], s0=0.5, par=dict(cap_b=5.0, eta=1.0, aanschaf=0.0, cw=2.0, dw=2.0, marge=0.0)); s['export'] = [0.0, 0.0]
        sol = solve_snapshot(s); self.assertAlmostEqual(sol['alt_ontladen'], 0.20, 6); self.assertAlmostEqual(sol['alt_ontladen_kwh'], 0.40, 6)

    def test_standby_uur0_schaalt_met_fractie(self):
        # alles bewaard (geen vraag), vol uur: s1 = (1-sb)*s0; halve fractie: s1 = (1-sb/2)*s0
        a = solve_snapshot(sn([0.3, 0.3], [0, 0], s0=2.0, par=dict(standby=0.1), frac=[1.0, 1.0]))
        b = solve_snapshot(sn([0.3, 0.3], [0, 0], s0=2.0, par=dict(standby=0.1), frac=[0.5, 1.0]))
        self.assertAlmostEqual(float(a['s'][0]), 1.8, 4); self.assertAlmostEqual(float(b['s'][0]), 1.9, 4)


class TieBreak(unittest.TestCase):
    SOL = dict(a=np.zeros(3), alt_ontladen=0.05, alt_ontladen_kwh=0.015, o0_eff=0.4)
    def tb(self, per, actief=False, stand='vasthouden', reden=REDEN_BEWAREN, soc=50, calib=False, wm=0.02, a0=0.0):
        sol = dict(self.SOL, alt_ontladen_kwh=per, a=np.array([a0, 0, 0])); return tie_break(stand, 0, reden, sol, soc, 5, calib, wm, 0.01, actief)
    def test_drempel_grenzen(self):
        self.assertEqual(self.tb(0.0199)[0], 'zelfverbruik'); self.assertEqual(self.tb(0.0201)[0], 'vasthouden')
    def test_hysterese_houdt_vast_tot_marge_plus_hyst(self):
        self.assertEqual(self.tb(0.029, actief=True)[0], 'zelfverbruik'); self.assertEqual(self.tb(0.031, actief=True)[0], 'vasthouden')
        self.assertEqual(self.tb(0.029, actief=False)[0], 'vasthouden')
    def test_nooit_ingrijpen_als_het_plan_laadt_of_andere_reden(self):
        self.assertEqual(self.tb(0.0, a0=0.2)[0], 'vasthouden')                      # plan laadt van het net in dit uur
        self.assertEqual(self.tb(0.0, reden=REDEN_RESTJE)[0], 'vasthouden')            # klein laadrestje: eigen reden, niet tie-breken
        self.assertEqual(self.tb(0.0, soc=6)[0], 'vasthouden'); self.assertEqual(self.tb(0.0, calib=True)[0], 'vasthouden')
    def test_marge_nul_is_uit(self):
        self.assertEqual(self.tb(0.0, wm=0.0)[0], 'vasthouden')
    def test_decide_klein_netrestje_heeft_eigen_reden(self):
        sol = dict(a=np.array([0.13, 0, 0]), o=np.zeros(3))
        st, w, reden = decide(sol, 1.0, 0.0, 0.0, 50, 5, cw_w=2300, room_kwh=3.0)
        self.assertEqual((st, reden), ('vasthouden', REDEN_RESTJE))


class Basis(unittest.TestCase):
    def setUp(self):
        r = NACHT[2]; self.tmp = tempfile.mkdtemp(); self.clock = Clock(dt.datetime.fromisoformat(r['t']).timestamp())
        self.ha = FakeHA(states_from_record(r), self.clock); self.m = load_service(self.ha, self.clock, self.tmp); patch_models(self.m, r)
    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)
    def records(self):
        out = []
        for f in sorted(glob.glob(self.m.LOGDIR + '/decisions-*.jsonl')):
            with open(f) as fh: out += [json.loads(l) for l in fh]
        return out


class Tuning(Basis):
    def write(self, raw):
        with open(self.m.TUNING_FILE, 'w') as f: f.write(raw)
    def test_grenzen_en_foutmeldingen(self):
        for raw, n_err in (('{"standby": -0.05}', 1), ('{"standby": null}', 1), ('{"wacht_marge_kwh": "abc"}', 1), ('{"wacht_marge_kwh": 1e9}', 1),
                           ('{"standby": NaN}', 1), ('{"standby": 0.01,}', 1), ('[]', 1), ('null', 1), ('5', 1), ('', 1), ('{"wacht_marge": 0}', 1)):
            with self.subTest(raw=raw):
                self.write(raw); vals, err = self.m.tuning()
                self.assertEqual(len(err), n_err, err); self.assertTrue(all(math.isfinite(v) and v >= 0 for v in vals.values()))
    def test_fout_in_tuning_geeft_melding_en_cyclus_loopt_door(self):
        self.write('{"standby": -1}'); b = self.m.cycle()
        self.assertIn('stand', b); self.assertTrue(any(c[1] == '/api/services/persistent_notification/create' for c in [(0, p) for p, _ in self.ha.posts if isinstance(p, str)]))
        self.assertTrue(self.records()[0]['tuning_fout'])
        self.write('{}'); self.clock.t += 60; self.m.cycle()
        self.assertTrue(any(p == '/api/services/persistent_notification/dismiss' for p, _ in self.ha.posts if isinstance(p, str)))


class Staat(Basis):
    def test_state_atomair_oude_blijft_bij_schrijffout(self):
        self.m.write_state({'a': 1}); real = json.dump
        def boom(*a, **k): raise OSError('schijf vol')
        self.m.json.dump = boom
        try: self.m.write_state({'a': 2})
        finally: self.m.json.dump = real
        self.assertEqual(self.m.read_state(), {'a': 1})
    def test_klokstap_terug_bevriest_dwell_niet(self):
        self.assertTrue(self.m._jong(1000, 900)); self.assertFalse(self.m._jong(1000, 600)); self.assertFalse(self.m._jong(1000, 4600))   # stap terug van 1 uur
    def test_nan_in_record_geeft_geldige_json(self):
        self.m.write_record({'t': self.m.local_dt(self.clock.t).isoformat(), 'x': float('nan'), 'y': [float('inf'), 1.0], 'z': {'q': float('-inf')}}, self.clock.t)
        r = self.records()[0]; self.assertEqual((r['x'], r['y'], r['z']), (None, [None, 1.0], {'q': None}))


class Meldingen(Basis):
    def test_laadt_terwijl_plan_vasthoudt_geeft_melding_na_5_min(self):
        self.ha.states['sensor.anker_solix_solarbank_max_ac_513_battery_charging_power'] = {'state': '1800'}
        for _ in range(8): self.m.cycle(); self.clock.t += 60
        self.assertTrue(any(p == '/api/services/persistent_notification/create' and d.get('notification_id') == 'accu_laadt_ongevraagd' for p, d in self.ha.posts if isinstance(p, str)))
    def test_geen_melding_bij_normaal_vasthouden(self):
        for _ in range(8): self.m.cycle(); self.clock.t += 60
        self.assertFalse(any(isinstance(p, str) and isinstance(d, dict) and d.get('notification_id') == 'accu_laadt_ongevraagd' for p, d in self.ha.posts))


if __name__ == '__main__': unittest.main()
