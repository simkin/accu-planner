"""Ronde-2-voorstel: tests voor de overlevers in de NIEUWE code (tie-break-lus, logboek = gebruikte invoer, meldingen, klokstap,
tuning-grenzen). Elk orakel is een handrekening, een invariant of een spion op de echte aanroep; geen kopie van de code.
Draait tegen de echte service.py via svc_harness (nep-HA, nep-klok, tmp-paden)."""
import sys, os, json, glob, shutil, tempfile, unittest, datetime as dt
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H); sys.path.insert(0, os.path.dirname(H))
import numpy as np
from svc_harness import Clock, FakeHA, load_service, states_from_record, patch_models
with open(os.path.join(H, 'fixtures', 'golden-2026-12-14-nacht.jsonl')) as _f: NACHT = [json.loads(l) for l in _f]
def rec_at(hhmm): return [r for r in NACHT if r['t'][11:16] == hhmm][0]
PRICE = 'sensor.frank_insights_electricity_price_now_all_in'
BATCH = 'sensor.anker_solix_solarbank_max_ac_513_battery_charging_power'
CREATE, DISMISS = '/api/services/persistent_notification/create', '/api/services/persistent_notification/dismiss'


class Basis(unittest.TestCase):
    REC = '02:13'                                   # plan: vasthouden/bewaren, per_kwh = 0,0778 (scale-vrij: gelijk aan 02:00)
    def setUp(self):
        r = rec_at(self.REC); self.tmp = tempfile.mkdtemp(); self.clock = Clock(dt.datetime.fromisoformat(r['t']).timestamp())
        self.ha = FakeHA(states_from_record(r), self.clock); self.m = load_service(self.ha, self.clock, self.tmp); patch_models(self.m, r)
    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)
    def tuning(self, **kw):
        with open(self.m.TUNING_FILE, 'w') as f: json.dump(kw, f)
    def state(self, **kw):
        with open(self.m.STATE_FILE, 'w') as f: json.dump(kw, f)
    def rstate(self):
        with open(self.m.STATE_FILE) as f: return json.load(f)
    def records(self):
        out = []
        for p in sorted(glob.glob(self.m.LOGDIR + '/decisions-*.jsonl')):
            with open(p) as f: out += [json.loads(l) for l in f]
        return out
    def notes(self, kind, nid): return [d for p, d in self.ha.posts if p == kind and isinstance(d, dict) and d.get('notification_id') == nid]
    def step(self, n=1):
        out = []
        for _ in range(n): out.append(self.m.cycle()); self.clock.t += 60
        return out


class HystereseInDeLus(Basis):
    """R01-R05: de hysterese werkt alleen als de service tb_actief bewaart en teruggeeft; dat testte niets."""
    def test_actief_blijft_tot_marge_plus_hyst_en_knoppen_werken(self):
        self.tuning(wacht_marge_kwh=0.08, wacht_hyst_kwh=0.01); self.step()                 # 0,0778 < 0,08: vuurt
        self.assertTrue(self.m.LAST['tb']['vuurt']); self.assertTrue(self.rstate()['tb_actief'])
        self.tuning(wacht_marge_kwh=0.075, wacht_hyst_kwh=0.01); self.step()                # in de band: alleen dankzij hysterese (0,085)
        self.assertTrue(self.m.LAST['tb']['actief']); self.assertTrue(self.m.LAST['tb']['vuurt'])
        self.assertEqual(self.records()[-1]['tb']['drempel'], 0.085)
        self.tuning(wacht_marge_kwh=0.075, wacht_hyst_kwh=0.001); self.step()               # hyst-knop: 0,076 < 0,0778 -> stopt
        self.assertFalse(self.m.LAST['tb']['vuurt']); self.assertFalse(self.rstate()['tb_actief'])

    def test_niet_actief_dan_geen_extra_marge(self):
        self.tuning(wacht_marge_kwh=0.075, wacht_hyst_kwh=0.01)
        for _ in range(3): self.step(); self.assertFalse(self.m.LAST['tb']['vuurt'])        # omgekeerde opslag (R05) zou hier gaan zagen


class LogboekIsGebruikteInvoer(Basis):
    """R32-R37, P10, P11: het record moet gelijk zijn aan wat decide()/tie_break() ECHT kregen (spion), in een niet-triviale staat."""
    def test_record_gelijk_aan_echte_aanroepen(self):
        seen = {}; rd, rt = self.m.decide, self.m.tie_break
        def spy_d(*a, **k): seen['d'] = (a, k); seen['d_out'] = rd(*a, **k); return seen['d_out']
        def spy_t(*a, **k): seen['t'] = (a, k); seen['t_out'] = rt(*a, **k); return seen['t_out']
        self.m.decide, self.m.tie_break = spy_d, spy_t
        now = self.clock.t; self.tuning(wacht_marge_kwh=0.08)
        self.state(stand='laden', t=now - 1000, vermogen_w=1500, guard_ts=now - 60, tb_actief=True)      # in_laden én hysterese actief
        self.m.cycle(); r = self.records()[0]; v = r['volledig']
        a, k = seen['d']
        self.assertEqual(v['decide_in'], dict(frac0=a[1], surplus_fc_kwh=a[2], surplus_meas_w=a[3], soc=a[4], lim=a[5], room_kwh=k['room_kwh'], cw_w=k['cw_w'], in_laden=k['in_laden'], surplus1_fc_kwh=k['surplus1_fc_kwh']))
        self.assertIs(v['decide_in']['in_laden'], True)
        ta = seen['t'][0]
        self.assertEqual(list(v['decide_ruw']), list(ta[:3]))                                  # invoer van de tie-break, niet de uitkomst
        self.assertEqual(v['ctx']['calib'], ta[6]); self.assertEqual(v['ctx']['tuning']['wacht_marge_kwh'], ta[7])
        self.assertEqual(r['tb'], seen['t_out'][3]); self.assertIs(r['tb']['actief'], True); self.assertIs(r['tb']['toets'], True); self.assertIs(r['tb']['vuurt'], True)
        self.assertEqual(list(v['decide_uit']), list(seen['t_out'][:3]))
        self.assertAlmostEqual(v['uit']['alt_ontladen_kwh'], self.m.LAST['sol']['alt_ontladen_kwh'], 9); self.assertAlmostEqual(v['uit']['o0_eff'], self.m.LAST['sol']['o0_eff'], 9)

    def test_lopende_kalibratie_staat_in_ctx(self):                                           # R34 (+ decide_ruw is NA de kalibratie-override)
        now = self.clock.t; self.state(calib=now - 600, last_full=now - 26 * 86400, guard_ts=now - 60)
        self.m.cycle(); v = self.records()[0]['volledig']
        self.assertIs(v['ctx']['calib'], True); self.assertTrue(v['decide_ruw'][2].startswith('Kalibratie'), v['decide_ruw'])
        self.assertIsNotNone(v['snapshot']['full_at'])


class Meldingen(Basis):
    def test_laadt_ongevraagd_pas_na_5_min_ook_bij_400W_en_wordt_opgeruimd(self):          # R20, R21, R23
        self.ha.states[BATCH] = {'state': '400'}
        self.step(5); self.assertEqual(self.notes(CREATE, 'accu_laadt_ongevraagd'), [])       # minuut 0-4: nog niet
        self.step(2); self.assertEqual(len(self.notes(CREATE, 'accu_laadt_ongevraagd')), 1)
        self.ha.states[BATCH] = {'state': '0'}; self.step(); self.assertEqual(len(self.notes(DISMISS, 'accu_laadt_ongevraagd')), 1)

    def test_laadt_ongevraagd_teller_reset_bij_onderbreking(self):                           # R23b
        self.ha.states[BATCH] = {'state': '1800'}; self.step(4)
        self.ha.states[BATCH] = {'state': '0'}; self.step(1)
        self.ha.states[BATCH] = {'state': '1800'}; self.step(4)
        self.assertEqual(self.notes(CREATE, 'accu_laadt_ongevraagd'), [])

    def test_zon_laadt_bij_zelfverbruik_is_geen_alarm(self):                                # R22
        self.ha.states['input_boolean.accu_sturing'] = {'state': 'off'}; self.ha.states[BATCH] = {'state': '1800'}
        self.step(8); self.assertEqual(self.notes(CREATE, 'accu_laadt_ongevraagd'), [])

    def test_geforceerd_na_een_uur_met_modus_en_weer_opgeruimd(self):                       # R24, R25, R25b
        self.ha.states[PRICE]['attributes']['prices'] = []
        self.step(31); self.assertEqual(self.notes(CREATE, 'accu_geforceerd'), [])
        self.step(31); n = self.notes(CREATE, 'accu_geforceerd'); self.assertEqual(len(n), 1); self.assertIn('self_consumption', n[0]['message'])
        self.ha.states[PRICE]['attributes']['prices'] = states_from_record(rec_at(self.REC))[PRICE]['attributes']['prices']; self.step()
        self.assertEqual(len(self.notes(DISMISS, 'accu_geforceerd')), 1)

    def test_handmatig_is_stil(self):                                                        # R26
        self.ha.states['input_select.accu_handmatig'] = {'state': 'vasthouden'}
        self.step(62); self.assertEqual(self.notes(CREATE, 'accu_geforceerd'), [])

    def test_na_uitval_geen_alarm_op_oude_timer(self):                                       # R28
        now = self.clock.t; self.state(forced_since=now - 7200, guard_ts=now - 3600)
        self.ha.states[PRICE]['attributes']['prices'] = []; self.step()
        self.assertEqual(self.notes(CREATE, 'accu_geforceerd'), [])


class Guards(Basis):
    def test_sturing_uit_negeert_dwell(self):                                                # S03
        now = self.clock.t; self.state(stand='laden', t=now - 60, vermogen_w=1500, guard_ts=now - 60)
        self.ha.states['input_boolean.accu_sturing'] = {'state': 'off'}
        b = self.m.cycle(); self.assertEqual((b['stand'], b['reden']), ('zelfverbruik', 'Sturing staat uit'))

    def test_dwell_is_vijf_minuten(self):                                                    # R40
        now = self.clock.t; self.state(stand='laden', t=now - 200, vermogen_w=1500, guard_ts=now - 60)
        b = self.m.cycle(); self.assertEqual(b['stand'], 'laden'); self.assertTrue(b['reden'].endswith('(even aanhouden)'))

    def test_klokstap_terug_in_de_service(self):                                             # R06b, R06c
        now = self.clock.t; self.state(stand='laden', t=now + 3600, vermogen_w=1500, guard_ts=now - 60)
        b = self.m.cycle(); self.assertEqual(b['stand'], 'vasthouden'); self.assertIsNone(self.rstate().get('laden_since'))


class TuningGrenzen(Basis):
    def test_exacte_grenzen(self):                                                           # R15, R15b, R15c
        for raw, n in (({'standby': 0.05}, 0), ({'standby': 0.051}, 1), ({'wacht_marge_kwh': 0.2}, 0), ({'wacht_marge_kwh': 0.21}, 1),
                       ({'wacht_hyst_kwh': 0.1}, 0), ({'wacht_hyst_kwh': 0.11}, 1)):
            with self.subTest(raw=raw):
                self.tuning(**raw); self.assertEqual(len(self.m.tuning()[1]), n)


class KalibratieLus(Basis):
    """K01-K08: het kalibratiepad draait in productie voor het eerst rond 6-1-2027 en had op serviceniveau geen enkele test."""
    REC = '02:00'
    SOCE = 'sensor.anker_solix_solarbank_max_ac_513_soc'
    MODE = 'select.anker_solix_solarbank_max_ac_513_operating_mode_device_runs_by_command_in_third_party_controlled'
    def setUp(self):
        super().setUp(); self.pr = self.ha.states[PRICE]['attributes']['prices']
    def goedkoopst(self, *idx):
        for i in idx: self.pr[i].update(all_in=-0.05, market=-0.05)
    def soc(self, v): self.ha.states[self.SOCE] = {'state': f'{v:.1f}'}
    def apparaat(self, n, soc):
        out = []
        for _ in range(n):
            self.soc(round(soc)); b = self.m.cycle(); out.append((round(soc), b))
            if b['stand'] == 'laden': soc = min(soc + b['vermogen_w'] * 0.92 / 60 / 7000 * 100, 100.0)
            self.ha.states[BATCH] = {'state': str(b['vermogen_w'] if b['stand'] == 'laden' else 0)}
            self.ha.states[self.MODE] = {'state': 'third_party_control' if b['stand'] in ('laden', 'vasthouden') else 'self_consumption', 'last_changed': '2026-12-13T18:00:00+00:00'}
            self.clock.t += 60
        return out, soc

    def test_volledige_kalibratie_in_het_goedkoopste_uur(self):                              # K01, K05, K06, K08
        now = self.clock.t; self.state(last_full=now - 26 * 86400, guard_ts=now - 60); self.goedkoopst(0)
        out, soc = self.apparaat(60, 80.0)
        self.assertEqual((out[0][1]['stand'], out[0][1]['vermogen_w'], out[0][1]['reden']), ('laden', 2300, 'Kalibratie: accu volledig laden'))
        self.assertTrue(all(b['reden'] == 'Kalibratie: accu volledig laden' for s, b in out if s < 99.5), [(s, b['reden']) for s, b in out][:45])
        self.assertGreaterEqual(soc, 99.5); st = self.rstate()
        self.assertNotIn('calib', st); self.assertLess(self.clock.t - st['last_full'], 3600); self.assertLess(self.clock.t - st['calib_end'], 3600)

    def test_geen_start_als_het_goedkoopste_haalbare_uur_later_is(self):                     # K01, K04
        now = self.clock.t; self.state(last_full=now - 26 * 86400, guard_ts=now - 60)
        self.pr[0].update(all_in=0.40, market=0.30); self.goedkoopst(2); self.soc(80)
        b = self.m.cycle()
        self.assertFalse(b['reden'].startswith('Kalibratie')); self.assertNotIn('calib', self.rstate())
        self.assertEqual(self.m.LAST['snap']['full_at'], 2)                                    # wel een kalibratieplan: vol op uur 2

    def test_maximaal_4_uur_daarna_20_uur_rust(self):                                        # K02, K07
        now = self.clock.t; self.state(last_full=now - 26 * 86400, calib=now - 4 * 3600 + 30, guard_ts=now - 60); self.goedkoopst(0, 1, 2); self.soc(97)
        self.assertEqual(self.m.cycle()['reden'], 'Kalibratie: accu volledig laden')
        self.clock.t += 60; b = self.m.cycle(); st = self.rstate()
        self.assertFalse(b['reden'].startswith('Kalibratie')); self.assertNotIn('calib', st); self.assertAlmostEqual(st['calib_end'], self.clock.t, delta=1)
        self.clock.t += 3600; b = self.m.cycle()
        self.assertFalse(b['reden'].startswith('Kalibratie')); self.assertNotIn('calib', self.rstate())
        self.assertIsNone(self.m.LAST['snap']['full_at'])                                       # ook geen vol-eis in het plan tijdens de rust

    def test_bms_stopt_onder_99_5_telt_na_15_min_als_vol(self):                              # K03
        now = self.clock.t; self.state(last_full=now - 26 * 86400, calib=now - 3600, calib_hi=99.0, calib_hi_t=now - 880, guard_ts=now - 60)
        self.goedkoopst(0); self.soc(99)
        self.assertEqual(self.m.cycle()['reden'], 'Kalibratie: accu volledig laden')
        self.clock.t += 60; self.m.cycle(); st = self.rstate()
        self.assertNotIn('calib', st); self.assertAlmostEqual(st['last_full'], self.clock.t, delta=1)


class KernAanvulling(unittest.TestCase):
    def test_marge_nul_is_uit_ook_als_hysterese_actief_was(self):                            # P09
        from planner_core import tie_break, REDEN_BEWAREN
        sol = dict(a=np.zeros(3), alt_ontladen=0.002, alt_ontladen_kwh=0.005, o0_eff=0.4)
        self.assertEqual(tie_break('vasthouden', 0, REDEN_BEWAREN, sol, 50, 5, False, 0.0, 0.01, True)[0], 'vasthouden')

    def test_per_kwh_bij_voorraadbegrenzing_handrekening(self):                             # P13, P18
        # eta 1, geen slijtage/marge; uur 0 vraagt 2,0 kWh (o0_max 2,0) maar er is 0,5 kWh: o_eff 0,5.
        # Nu ontladen bespaart 0,5*0,10, kost 0,5*0,50 in uur 1 -> 0,20 EUR, per kWh 0,40 (= 0,50 - 0,10).
        from planner_core import solve_snapshot
        sn = dict(par=dict(cap_b=5.0, eta=1.0, aanschaf=0.0, cycli=6000.0, cw=2.0, dw=2.0, marge=0.0, standby=0.0), net=[2.0, 0.5], prijs=[0.10, 0.50],
                  export=[0.0, 0.0], s0=0.5, lam=0.0, frac=[1.0, 1.0], full_at=None)
        s = solve_snapshot(sn)
        self.assertAlmostEqual(s['o0_max'], 2.0, 9); self.assertAlmostEqual(s['o0_eff'], 0.5, 9)
        self.assertAlmostEqual(s['alt_ontladen'], 0.20, 6); self.assertAlmostEqual(s['alt_ontladen_kwh'], 0.40, 6)


if __name__ == '__main__': unittest.main()
