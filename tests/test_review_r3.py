"""Review-ronde 2 (14-12): --dry-run schrijft niets, meldvlaggen pas na succes, tuning-object, probe-uur schaalvrij, hysterese-vlag, stale/klokstap."""
import sys, os, json, glob, shutil, tempfile, unittest, datetime as dt
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H); sys.path.insert(0, os.path.dirname(H))
from planner_core import solve_snapshot
from svc_harness import Clock, FakeHA, load_service, states_from_record, patch_models
NACHT = [json.loads(l) for l in open(os.path.join(H, 'fixtures', 'golden-2026-12-14-nacht.jsonl'))]
CREATE, DISMISS = '/api/services/persistent_notification/create', '/api/services/persistent_notification/dismiss'


class Basis(unittest.TestCase):
    REC = 2
    def setUp(self):
        r = NACHT[self.REC]; self.tmp = tempfile.mkdtemp(); self.clock = Clock(dt.datetime.fromisoformat(r['t']).timestamp())
        self.ha = FakeHA(states_from_record(r), self.clock); self.m = load_service(self.ha, self.clock, self.tmp); patch_models(self.m, r)
    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)
    def state(self, **kw):
        with open(self.m.STATE_FILE, 'w') as f: json.dump(kw, f)
    def meldingen(self, kind=CREATE, nid=None): return [d['notification_id'] for p, d in self.ha.posts if p == kind and (nid is None or d['notification_id'] == nid)]


class DryRun(Basis):
    def test_dry_run_doet_geen_enkele_schrijfactie_ook_geen_meldingen_of_opruimen(self):
        os.makedirs(self.m.LOGDIR, exist_ok=True); oud = os.path.join(self.m.LOGDIR, 'decisions-oud.jsonl'); open(oud, 'w').close()
        os.utime(oud, (self.clock.t - 9 * 86400,) * 2)
        with open(self.m.TUNING_FILE, 'w') as f: f.write('{"standby": -1}')                    # zou accu_tuning aanmaken
        self.state(forced_notified=True, mismatch_notified=True, tuning_notified=True, log_rot_t=0, guard_ts=self.clock.t - 60)   # zouden dismissen
        import io, contextlib; self.m.DRY = True
        with contextlib.redirect_stdout(io.StringIO()): self.m.cycle()
        self.assertEqual(self.ha.posts, [])                                                     # geen POST: geen state, geen create, geen dismiss
        self.assertTrue(os.path.exists(oud) and not os.path.exists(oud + '.gz'))               # geen rotatie
        with open(self.m.STATE_FILE) as f: self.assertTrue(json.load(f)['forced_notified'])      # state onaangeroerd


class Vlaggen(Basis):
    def forceer(self):
        self.ha.states['sensor.frank_insights_electricity_price_now_all_in']['attributes']['prices'] = []     # 'Te weinig prijzen bekend' = geforceerd
        self.state(stand='zelfverbruik', t=self.clock.t - 8000, forced_since=self.clock.t - 4000, guard_ts=self.clock.t - 60)
    def test_vlag_pas_na_succesvolle_melding(self):
        self.forceer(); real = self.ha.rest
        def kapot(path, method='GET', data=None, retry=True):
            if path == CREATE: self.ha.calls.append((method, path)); return 500, {}
            return real(path, method, data, retry)
        self.ha.rest = kapot; self.m.cycle()
        with open(self.m.STATE_FILE) as f: self.assertFalse(json.load(f).get('forced_notified'))     # HA weigerde: opnieuw proberen
        self.ha.rest = real; self.clock.t += 60; self.m.cycle()
        with open(self.m.STATE_FILE) as f: self.assertTrue(json.load(f).get('forced_notified'))
        self.assertEqual(self.meldingen(CREATE, 'accu_geforceerd'), ['accu_geforceerd'])
    def test_tuningmelding_een_keer_per_wijziging_niet_elke_minuut(self):
        with open(self.m.TUNING_FILE, 'w') as f: f.write('{"standby": -1}')
        for _ in range(6): self.m.cycle(); self.clock.t += 60
        self.assertEqual(self.meldingen(CREATE, 'accu_tuning'), ['accu_tuning'])
        with open(self.m.TUNING_FILE, 'w') as f: f.write('{"standby": 9}')                       # andere fout = andere melding
        self.m.cycle(); self.assertEqual(len(self.meldingen(CREATE, 'accu_tuning')), 2)
        with open(self.m.TUNING_FILE, 'w') as f: f.write('{}')
        self.clock.t += 60; self.m.cycle(); self.assertEqual(self.meldingen(DISMISS, 'accu_tuning'), ['accu_tuning'])


class StaleEnKlok(Basis):
    def test_uitval_en_klokstap_wissen_hysterese_en_ongevraagd_laden(self):
        for stap in (-3600, 400):                                                                # 1 u terug, resp. >150 s uitval
            self.state(stand='vasthouden', t=self.clock.t - 10, tb_actief=True, laad_ongevraagd_since=self.clock.t - 9999, guard_ts=self.clock.t + (stap if stap < 0 else -stap))
            self.m.build_plan({}) if False else None
            self.m.cycle()
            with open(self.m.STATE_FILE) as f: s = json.load(f)
            self.assertNotIn('laad_ongevraagd_since', s)                                          # oude teller mag geen vals alarm geven
            self.clock.t += 60


class Vlag(Basis):
    def test_hysterese_vlag_blijft_bij_toetsloze_zelfverbruik_cyclus(self):
        # tie-break vuurde; volgende cyclus levert het plan zelf (geen toets, stand zelfverbruik): vlag moet blijven
        r = NACHT[2]; m = self.m
        self.state(stand='zelfverbruik', t=self.clock.t - 600, tb_actief=True, guard_ts=self.clock.t - 60)
        m.tie_break = lambda stand, w, reden, *a, **k: ('zelfverbruik', 0, 'Duur uur: accu levert', dict(vuurt=False, toets=False))   # plan levert zelf, geen toets
        m.cycle()
        with open(m.STATE_FILE) as f: self.assertTrue(json.load(f)['tb_actief'])

    def test_lege_accu_beeindigt_de_episode(self):          # r3-qa L2
        m = self.m
        self.state(stand='zelfverbruik', t=self.clock.t - 600, tb_actief=True, guard_ts=self.clock.t - 60)
        self.ha.states['sensor.anker_solix_solarbank_max_ac_513_soc'] = {'state': '5'}
        m.cycle()
        with open(m.STATE_FILE) as f: self.assertFalse(json.load(f).get('tb_actief'))


class ProbeUur(unittest.TestCase):
    def test_per_kwh_hangt_niet_af_van_fractie_van_het_uur(self):
        pr = [0.30] * 6 + [0.45] * 4
        def sn(fr0): return dict(par=dict(cap_b=6.65, eta=0.85, aanschaf=1340.0, cycli=6000.0, cw=2.35, dw=2.4, marge=0.01, standby=0.005), net=[0.5] * 10, prijs=pr,
                                 export=[max(x - 0.18, 0) for x in pr], s0=1.2, lam=0.0, frac=[fr0] + [1.0] * 9, full_at=None)
        v = [solve_snapshot(sn(f))['alt_ontladen_kwh'] for f in (1.0, 0.7, 0.3, 0.12)]
        self.assertGreater(v[0], 0.03)
        for x in v[1:]: self.assertAlmostEqual(x, v[0], delta=0.003)                                # r2: was 0,026 -> 0,018 binnen één uur


if __name__ == '__main__': unittest.main()
