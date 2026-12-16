"""r1b: tests die pas groen zijn NA de r1b-patch (patches/service.py.diff, planner_core.py.diff). Logboek-volledigheid en toetsbaarheid."""
import sys, os, io, json, glob, shutil, tempfile, unittest, subprocess, contextlib, datetime as dt
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H); sys.path.insert(0, os.path.dirname(H))
from svc_harness import Clock, FakeHA, load_service, states_from_record, patch_models
from planner_core import decide, tie_break
NACHT = [json.loads(l) for l in open(os.path.join(H, 'fixtures', 'golden-2026-12-14-nacht.jsonl'))]
def rec_at(hhmm): return [r for r in NACHT if r['t'][11:16] == hhmm][0]


class Basis(unittest.TestCase):
    REC = '22:00'
    def setUp(self):
        r = rec_at(self.REC); self.tmp = tempfile.mkdtemp(); self.clock = Clock(dt.datetime.fromisoformat(r['t']).timestamp())
        self.ha = FakeHA(states_from_record(r), self.clock); self.m = load_service(self.ha, self.clock, self.tmp); patch_models(self.m, r)
    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)
    def records(self): return [json.loads(l) for f in sorted(glob.glob(self.m.LOGDIR + '/decisions-*.jsonl')) for l in open(f)]


class Importeerbaar(unittest.TestCase):
    def test_import_zonder_token_zonder_ha_zonder_root_paden(self):
        d = tempfile.mkdtemp()
        try:
            for f in ('service.py', 'planner_core.py'): shutil.copy(os.path.join(os.path.dirname(H), f), d)      # géén .token
            p = subprocess.run([sys.executable, '-c', 'import service; assert service.ha_api is None; print(service.CODE_VERSION)'],
                               cwd=d, env=dict(PATH=os.environ.get('PATH', ''), ACCU_HOME=d, PYTHONDONTWRITEBYTECODE='1'), capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
        finally: shutil.rmtree(d, ignore_errors=True)


class Herleidbaar(Basis):
    def test_beslissing_volledig_uit_een_record_zonder_gokken(self):
        self.m.cycle(); r = self.records()[0]; v = r['volledig']; di = v['decide_in']; sol = dict(v['uit'])
        import numpy as np; sol = {k: (np.asarray(x) if isinstance(x, list) else x) for k, x in sol.items()}
        ruw = decide(sol, di['frac0'], di['surplus_fc_kwh'], di['surplus_meas_w'], di['soc'], di['lim'], cw_w=di['cw_w'], room_kwh=di['room_kwh'], in_laden=di['in_laden'], surplus1_fc_kwh=di.get('surplus1_fc_kwh', 0.0))
        self.assertEqual(list(ruw), list(v['decide_ruw']))
        tn = v['ctx']['tuning']
        fin = tie_break(*ruw, sol, di['soc'], di['lim'], v['ctx']['calib'], tn['wacht_marge_kwh'], tn['wacht_hyst_kwh'], r['tb']['actief'])
        self.assertEqual(list(fin[:3]), list(v['decide_uit']))
        self.assertEqual(r['v'], self.m.CODE_VERSION); self.assertTrue(v['solver']['ok'])

    def test_compact_record_beantwoordt_waarom_vasthouden(self):
        self.clock.t += 0; self.m.cycle(); r = self.records()[-1]
        for k in ('frac0', 'tb', 'guard', 'v'): self.assertIn(k, r)
        self.assertEqual(set(r['tb']), {'wm', 'hyst', 'actief', 'drempel', 'alt', 'o0_eff', 'per_kwh', 'toets', 'vuurt'})


class Volume(Basis):
    def test_afronding_in_redentekst_geeft_geen_extra_volledig_record(self):
        for _ in range(15): self.m.cycle(); self.clock.t += 60                       # 22:00-22:14 (< 15 min): alt zakt 0,019 -> 0,014 ('€0.02' -> '€0.01')
        self.assertEqual(sum('volledig' in r for r in self.records()), 1)
    def test_eerste_cyclus_van_elk_uur_is_volledig(self):
        self.clock.t = dt.datetime.fromisoformat('2026-12-13T22:50:10+01:00').timestamp()
        for _ in range(12): self.m.cycle(); self.clock.t += 60
        self.assertIn('volledig', [r for r in self.records() if r['t'][11:16] == '23:00'][0])


class Tuning(Basis):
    def test_ongeldige_tuning_wordt_gemeld_en_nl_komma_geaccepteerd(self):
        with open(self.m.TUNING_FILE, 'w') as f: json.dump({'standby': '0,01', 'standbi': 1, 'wacht_marge_kwh': 9}, f)
        self.m.cycle(); r = self.records()[0]
        self.assertEqual(r['volledig']['ctx']['tuning'], {'laad_factor': 1.0, 'standby': 0.01, 'wacht_marge_kwh': 0.02, 'wacht_hyst_kwh': 0.01})
        self.assertEqual(len(r['tuning_fout']), 2, r['tuning_fout'])


class Fouten(Basis):
    def test_mislukte_cyclus_laat_een_foutrecord_achter(self):
        def boom(*a, **k): raise ConnectionError('HA weg')
        self.ha.rest = boom
        with self.assertRaises(ConnectionError): self.m.cycle()
        self.assertIn('ConnectionError', self.records()[-1]['fout'])
    def test_dry_run_schrijft_niets(self):
        self.m.DRY = True; out = io.StringIO()
        with contextlib.redirect_stdout(out): self.m.cycle()
        self.assertEqual(self.ha.posts, []); self.assertFalse(os.path.exists(self.m.STATE_FILE)); self.assertFalse(glob.glob(self.m.LOGDIR + '/*'))
        self.assertIn('"stand"', out.getvalue())


if __name__ == '__main__': unittest.main()


class TuningWijziging(Basis):
    def test_tuning_wijziging_geeft_direct_een_volledig_record(self):
        self.m.cycle(); self.clock.t += 60; self.m.cycle()                          # 2e minuut: compact
        with open(self.m.TUNING_FILE, 'w') as f: json.dump({'wacht_marge_kwh': 0}, f)
        self.clock.t += 60; self.m.cycle(); rs = self.records()
        self.assertEqual(['volledig' in r for r in rs], [True, False, True])
        self.assertEqual(rs[-1]['volledig']['ctx']['tuning']['wacht_marge_kwh'], 0.0)


if __name__ == '__main__': unittest.main()
