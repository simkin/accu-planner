"""r1b: service-tests tegen de ECHTE service.py (nep-HA, nep-klok, tmp-paden, opgeruimd na afloop).
Doodt S04, S06-S10, S13, S14; gouden herspeling van de echte nacht 13/14-12; pint F4 (zaagtand) als expectedFailure."""
import sys, os, json, glob, gzip, shutil, tempfile, unittest, datetime as dt
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H)
import numpy as np
from svc_harness import Clock, FakeHA, load_service, states_from_record, patch_models
NACHT = [json.loads(l) for l in open(os.path.join(H, 'fixtures', 'golden-2026-12-14-nacht.jsonl'))]
def rec_at(hhmm): return [r for r in NACHT if r['t'][11:16] == hhmm][0]
MODE = 'select.anker_solix_solarbank_max_ac_513_operating_mode_device_runs_by_command_in_third_party_controlled'


def boot(r, minuut=0):
    tmp = tempfile.mkdtemp(); clock = Clock(dt.datetime.fromisoformat(r['t']).timestamp() + 60 * minuut)
    ha = FakeHA(states_from_record(r), clock); m = load_service(ha, clock, tmp); patch_models(m, r)
    return m, ha, clock, tmp


class Basis(unittest.TestCase):
    def setUp(self): self.m, self.ha, self.clock, self.tmp = boot(rec_at('22:00'))
    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)
    def tuning(self, **kw):
        with open(self.m.TUNING_FILE, 'w') as f: json.dump(kw, f)
    def state(self, **kw):
        with open(self.m.STATE_FILE, 'w') as f: json.dump(kw, f)
    def records(self): return [json.loads(l) for f in sorted(glob.glob(self.m.LOGDIR + '/decisions-*.jsonl')) for l in open(f)]


class Bedrading(Basis):
    def test_standby_uit_tuning_komt_in_snapshot_en_logboek(self):                         # S10
        self.tuning(standby=0.02); self.m.cycle()
        self.assertEqual(self.m.LAST['snap']['par']['standby'], 0.02)
        self.assertEqual(self.records()[0]['volledig']['snapshot']['par']['standby'], 0.02)

    def test_service_geeft_laadhysterese_en_laadvermogen_door_aan_decide(self):         # S09, S14
        calls = []; real = self.m.decide
        self.m.decide = lambda *a, **k: (calls.append(k), real(*a, **k))[1]
        self.state(stand='laden', t=self.clock.t - 1000, vermogen_w=1500, guard_ts=self.clock.t - 60)
        self.m.cycle()
        self.assertIs(calls[-1]['in_laden'], True)
        self.assertEqual(calls[-1]['cw_w'], 2300)          # min(laadvermogen 2398, CMAX 2350, power_control.max 2329 - 29)


class Guards(Basis):
    def test_handmatig_negeert_dwell(self):                                                # S08
        self.m.cycle(); self.ha.states['input_select.accu_handmatig'] = {'state': 'laden'}; self.clock.t += 60
        b = self.m.cycle(); self.assertEqual((b['stand'], b['reden']), ('laden', 'Handmatig'))

    def test_dwell_houdt_laden_vast_en_actuatiecontrole_blijft_meten(self):              # S13
        now = self.clock.t
        self.state(stand='laden', t=now - 60, vermogen_w=1500, guard_ts=now - 60, laden_since=now - 200, laden_soc=40.0, laden_w=1500)
        self.ha.states['sensor.anker_solix_solarbank_max_ac_513_battery_charging_power'] = {'state': '1500'}
        self.ha.states[MODE] = {'state': 'third_party_control', 'last_changed': '2026-12-13T18:00:00+00:00'}
        b = self.m.cycle(); s = json.load(open(self.m.STATE_FILE))
        self.assertEqual(b['stand'], 'laden'); self.assertTrue(b['reden'].endswith('(even aanhouden)'), b['reden'])
        self.assertIsNotNone(s.get('laden_since'))


class Logboek(Basis):
    def test_cyclus_zonder_plan_logt_geen_oude_snapshot(self):                              # S06
        self.m.cycle(); self.clock.t += 60
        self.ha.states['sensor.frank_insights_electricity_price_now_all_in']['attributes']['prices'] = []
        b = self.m.cycle(); self.assertEqual(b['reden'], 'Te weinig prijzen bekend')
        self.assertNotIn('volledig', self.records()[-1])

    def test_bewaartermijn_grenzen(self):                                                   # S04, S07
        os.makedirs(self.m.LOGDIR, exist_ok=True); now = self.clock.t
        for n, age in (('decisions-x1.jsonl', 1.9), ('decisions-x2.jsonl', 2.1), ('decisions-y1.jsonl.gz', 59.5), ('decisions-y2.jsonl.gz', 60.5)):
            p = os.path.join(self.m.LOGDIR, n); (gzip.open(p, 'wb') if n.endswith('.gz') else open(p, 'w')).close(); os.utime(p, (now - age * 86400,) * 2)
        self.m.cycle(); have = set(os.listdir(self.m.LOGDIR))
        self.assertTrue({'decisions-x1.jsonl', 'decisions-x2.jsonl.gz', 'decisions-y1.jsonl.gz'} <= have, have)
        self.assertFalse({'decisions-x2.jsonl', 'decisions-y2.jsonl.gz'} & have, have)


class GoudenNacht(unittest.TestCase):
    """Echte beslissingen van 13/14-12 (alle wissels). Verandert een codewijziging er één, dan moet dat bewust (fixture bijwerken + diff)."""
    def test_herspeel_echte_beslissingen(self):
        for r in NACHT:
            with self.subTest(t=r['t']):
                m, ha, clock, tmp = boot(r)
                try:
                    m.build_plan({})
                    oud = list(r['volledig']['decide_uit'])
                    if oud[2].startswith('Wachten loont'):         # v15-tie-break (absoluut EUR, bug van 14-12): nu hoort het plan gewoon te blijven vasthouden
                        self.assertEqual(list(m.LAST['plan'])[:2], ['vasthouden', 0]); self.assertFalse(m.LAST['tb']['vuurt'])
                        self.assertGreater(m.LAST['tb']['per_kwh'], 0.03)       # ruim boven de drempel: geen gelijkspel
                    else: self.assertEqual(list(m.LAST['plan']), oud)
                    np.testing.assert_allclose(m.LAST['sol']['o'], r['volledig']['uit']['o'], atol=2e-3)
                finally: shutil.rmtree(tmp, ignore_errors=True)

    def test_tie_break_hangt_niet_af_van_de_minuut_in_het_uur(self):
        out = []
        for uur in ('22:00', '02:00', '03:00', '04:00', '05:00'):
            for minuut in (0, 5, 13, 17, 21, 40, 55):         # live 14-12: om :00 vasthouden, na 13-21 min zelfverbruik (zaagtand)
                m, ha, clock, tmp = boot(rec_at(uur), minuut)
                try: out.append((uur, minuut, m.cycle()['stand']))
                finally: shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual({x[2] for x in out}, {'vasthouden'}, out)


if __name__ == '__main__': unittest.main()
