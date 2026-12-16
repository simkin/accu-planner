"""Ronde 3 (QA, 15-12): tests voor de paden die de mutatierun als onbewaakt aanwees.
Elk orakel is een handrekening, een invariant of een herberekening uit het record; geen kopie van de code.
Draait tegen de echte service.py via svc_harness (nep-HA, nep-klok, tmp-paden).
@expectedFailure = gedocumenteerd defect (r3-qa.md): de test beschrijft het GEWENSTE gedrag en wordt groen na de fix."""
import sys, os, json, glob, math, shutil, tempfile, unittest, datetime as dt
H = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, H); sys.path.insert(0, os.path.dirname(H))
import numpy as np
from planner_core import solve_snapshot, decide, tie_break
from svc_harness import Clock, FakeHA, load_service, states_from_record, patch_models
with open(os.path.join(H, 'fixtures', 'golden-2026-12-14-nacht.jsonl')) as _f: NACHT = [json.loads(l) for l in _f]
def rec_at(hhmm): return [r for r in NACHT if r['t'][11:16] == hhmm][0]
A = 'sensor.anker_solix_solarbank_max_ac_513_'
SOCE, BATCH = A + 'soc', A + 'battery_charging_power'
MODE = 'select.anker_solix_solarbank_max_ac_513_operating_mode_device_runs_by_command_in_third_party_controlled'
PRICE, HANDM, PVP = 'sensor.frank_insights_electricity_price_now_all_in', 'input_select.accu_handmatig', 'sensor.garage_solaredge_se5k_power'
CREATE, DISMISS = '/api/services/persistent_notification/create', '/api/services/persistent_notification/dismiss'
OUD = '2026-12-13T18:00:00+00:00'                     # modus staat al lang op third_party_control


class Basis(unittest.TestCase):
    REC = '02:13'                                       # plan: vasthouden/bewaren, per_kwh 0,0778
    MIN = 0
    def setUp(self):
        r = rec_at(self.REC); self.tmp = tempfile.mkdtemp(); self.clock = Clock(dt.datetime.fromisoformat(r['t']).timestamp() + 60 * self.MIN)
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
    def soc(self, v): self.ha.states[SOCE] = {'state': f'{v:.1f}'}
    def mode(self, state='third_party_control', changed=OUD): self.ha.states[MODE] = {'state': state, 'last_changed': changed}
    def step(self, n=1, before=None):
        out = []
        for i in range(n):
            if before: before(i)
            out.append(dict(self.m.cycle())); self.clock.t += 60
        return out


# ---------------------------------------------------------------- 1. actuatiebewaking (S11-S15, S26 overleefden)
class Actuatie(Basis):
    """Apparaat volgt 'laden' niet: na >4 min terugval naar zelfverbruik, 15 min, melding, daarna opruimen. Nul tests tot nu toe."""
    def setUp(self):
        super().setUp(); self.ha.states[HANDM] = {'state': 'laden'}; self.soc(40); self.mode(); self.ha.states[BATCH] = {'state': '0'}
    def test_accu_volgt_niet_fout_na_4_min_15_min_zelfverbruik_dan_opruimen(self):
        out = self.step(21); st = [(b['stand'], b['reden'].split(':')[0]) for b in out]
        self.assertEqual(st[:5], [('laden', 'Handmatig')] * 5, st)                  # 0-240 s: nog meten
        self.assertEqual(st[5:20], [('zelfverbruik', 'Actuatiefout')] * 15, st)    # >240 s: fout, 15 min vasthouden aan zelfverbruik
        self.assertEqual(st[20], ('laden', 'Handmatig'))                            # daarna opnieuw proberen
        self.assertEqual(len(self.notes(CREATE, 'accu_actuatie')), 1); self.assertEqual(len(self.notes(DISMISS, 'accu_actuatie')), 1)
    def test_ha_herstart_modus_net_gewisseld_geen_vals_alarm(self):
        def vers(i): self.mode(changed=dt.datetime.fromtimestamp(self.clock.t - 30, dt.timezone.utc).isoformat())
        out = self.step(9, before=vers)
        self.assertFalse(any(b['reden'].startswith('Actuatiefout') for b in out), [b['reden'] for b in out])
    def test_vermogen_ok_maar_laadstand_beweegt_niet_fout_na_7_min(self):
        self.soc(95); self.ha.states[BATCH] = {'state': '2300'}                    # sensor zegt laden, laadstand staat stil
        st = [b['reden'].split(':')[0] for b in self.step(9)]
        self.assertEqual(st[:8], ['Handmatig'] * 8, st); self.assertEqual(st[8], 'Actuatiefout')

    def test_kalibratie_taper_na_herstart_geeft_geen_valse_actuatiefout(self):
        """DEFECT (r3-qa M1b): SoC-sensor heeft 1%-stappen. Start het meetvenster boven 90% (na HA-herstart, uitval >150 s of een eerdere
        fout) en levert de BMS in de CV-fase ~400 W, dan duurt 1% (70 Wh) ~10 min > 7 min: no_soc vuurt vals, midden in de kalibratie."""
        self.ha.states[HANDM] = {'state': 'auto'}; now = self.clock.t
        self.state(calib=now - 3 * 3600, last_full=now - 26 * 86400, guard_ts=now - 60, stand='laden', t=now - 3 * 3600, vermogen_w=2300)
        for p in self.ha.states[PRICE]['attributes']['prices'][:3]: p.update(all_in=-0.05, market=-0.05)
        self.ha.states[BATCH] = {'state': '400'}
        socs = [96 + (i // 10) for i in range(14)]                                  # 400 W: elke ~10 min +1%
        out = self.step(14, before=lambda i: self.soc(socs[i]))
        self.assertTrue(all(b['reden'] == 'Kalibratie: accu volledig laden' for b in out), [(s, b['reden'][:20]) for s, b in zip(socs, out)])


# ---------------------------------------------------------------- 2. modusmelding (S20, S21 overleefden)
class Modusmelding(Basis):
    def test_melding_na_5_min_een_keer_en_opgeruimd(self):                          # plan vasthouden, apparaat self_consumption
        self.step(6); self.assertEqual(self.notes(CREATE, 'accu_modus'), [])
        self.step(2); n = self.notes(CREATE, 'accu_modus'); self.assertEqual(len(n), 1)
        self.assertIn('third_party_control', n[0]['message']); self.assertIn('self_consumption', n[0]['message'])
        self.mode(); self.step(); self.assertEqual(len(self.notes(DISMISS, 'accu_modus')), 1)

    def test_vlag_pas_na_succesvolle_melding(self):
        """DEFECT (r3-qa L1): service.py:427 zet mismatch_notified vóór notify(); weigert HA de melding, dan komt hij nooit meer."""
        real = self.ha.rest; kapot = {'aan': True}
        def rest(path, method='GET', data=None, retry=True):
            if path == CREATE and kapot['aan']: self.ha.calls.append((method, path)); return 500, {}
            return real(path, method, data, retry)
        self.ha.rest = rest; self.step(8); kapot['aan'] = False; self.step(2)
        self.assertEqual(len(self.notes(CREATE, 'accu_modus')), 1)


# ---------------------------------------------------------------- 3. uitval wist timers en hysterese (S03, S04 overleefden: oude test was leeg)
class UitvalWist(Basis):
    def test_oude_ongevraagd_timer_geeft_na_uitval_geen_direct_alarm(self):
        for g in (-400, +3600):                                                     # >150 s uitval, resp. klokstap terug
            with self.subTest(guard=g):
                now = self.clock.t; self.ha.posts.clear()
                self.state(stand='vasthouden', t=now - 1000, laad_ongevraagd_since=now - 9999, guard_ts=now + g)
                self.ha.states[BATCH] = {'state': '1800'}                           # accu laadt terwijl plan vasthoudt: timer loopt écht
                self.m.cycle(); self.assertEqual(self.notes(CREATE, 'accu_laadt_ongevraagd'), [])
                self.assertAlmostEqual(self.rstate()['laad_ongevraagd_since'], now, delta=1)
                self.clock.t += 60
    def test_hysterese_vlag_vervalt_na_uitval(self):
        self.tuning(wacht_marge_kwh=0.075, wacht_hyst_kwh=0.01)                       # per 0,0778 ligt in de band [0,075, 0,085)
        now = self.clock.t; self.state(stand='vasthouden', t=now - 1000, tb_actief=True, guard_ts=now - 60)
        self.m.cycle(); self.assertTrue(self.m.LAST['tb']['vuurt'])                  # controle: zonder uitval houdt de hysterese vast
        self.clock.t += 60; now = self.clock.t
        self.state(stand='vasthouden', t=now - 1000, tb_actief=True, guard_ts=now - 400)
        self.m.cycle(); self.assertFalse(self.m.LAST['tb']['actief']); self.assertFalse(self.m.LAST['tb']['vuurt'])


# ---------------------------------------------------------------- 4. volle-uur-probe (P12 overleefde)
class ProbeEchteData(unittest.TestCase):
    """Met de echte avond van 13-12 (heterogene latere prijzen) hangt de maat zonder volle-uur-probe af van de minuut: 0,038 -> 0,027."""
    def test_per_kwh_gelijk_over_het_uur_op_echte_snapshot(self):
        sn = rec_at('22:00')['volledig']['snapshot']; v = []
        for fr in (1.0, 0.75, 0.5, 0.25, 0.12):
            s2 = json.loads(json.dumps(sn)); s2['frac'][0] = fr; v.append(solve_snapshot(s2)['alt_ontladen_kwh'])
        for x in v[1:]: self.assertAlmostEqual(x, v[0], delta=0.001, msg=v)


# ---------------------------------------------------------------- 5. logfideliteit in niet-triviale staten (S52, S53 overleefden)
def herspeel(tc, rec):
    """Herbereken een volledig record: solver -> uit (exact op 4 dec), decide + kalibratie-override -> decide_ruw, tie_break -> decide_uit/tb, guards -> eindstand."""
    v = rec['volledig']; sn = v['snapshot']; sol = solve_snapshot(sn); tc.assertIsNotNone(sol)
    for k in ('a', 'o', 's', 'g', 'waarde'): tc.assertEqual([round(float(x), 4) for x in sol[k]], v['uit'][k], k)
    for k in ('alt_ontladen', 'alt_laden', 'alt_ontladen_kwh', 'o0_eff'): tc.assertEqual(sol.get(k), v['uit'][k], k)
    di = v['decide_in']; ruw = decide(sol, di['frac0'], di['surplus_fc_kwh'], di['surplus_meas_w'], di['soc'], di['lim'], cw_w=di['cw_w'], room_kwh=di['room_kwh'], in_laden=di['in_laden'], surplus1_fc_kwh=di.get('surplus1_fc_kwh', 0.0))
    if v['ctx']['calib'] and di['soc'] < 99.5: ruw = ('laden', int(min(di['cw_w'], 2350.0) // 50 * 50), 'Kalibratie: accu volledig laden')
    tc.assertEqual(list(ruw), list(v['decide_ruw']))
    tn = v['ctx']['tuning']; fin = tie_break(*ruw, sol, di['soc'], di['lim'], v['ctx']['calib'], tn['wacht_marge_kwh'], tn['wacht_hyst_kwh'], rec['tb']['actief'])
    tc.assertEqual(list(fin[:3]), list(v['decide_uit'])); tc.assertEqual(fin[3], rec['tb'])
    tc.assertEqual((rec['plan_stand'], rec['plan_reden']), (fin[0], fin[2]))
    g = rec['guard']; exp = (g['vorige'], rec['plan_reden'] + ' (even aanhouden)') if g['aangehouden'] else (rec['plan_stand'], rec['plan_reden'])
    tc.assertEqual((rec['stand'], rec['reden']), exp)
    return fin


class LogIsHerspeelbaar(Basis):
    def eerste(self): return [r for r in self.records() if 'volledig' in r][-1]
    def test_tie_break_vuurt(self):
        self.tuning(wacht_marge_kwh=0.08); self.m.cycle(); self.assertTrue(herspeel(self, self.eerste())[3]['vuurt'])
    def test_netladen(self):
        self.soc(40)
        for p in self.ha.states[PRICE]['attributes']['prices'][:1]: p.update(all_in=-0.05, market=-0.05)
        self.m.cycle(); self.assertEqual(herspeel(self, self.eerste())[0], 'laden')
    def test_kalibratie(self):
        now = self.clock.t; self.state(calib=now - 600, last_full=now - 26 * 86400, guard_ts=now - 60); self.soc(80)
        for p in self.ha.states[PRICE]['attributes']['prices'][:2]: p.update(all_in=-0.05, market=-0.05)
        self.m.cycle(); self.assertEqual(herspeel(self, self.eerste())[2], 'Kalibratie: accu volledig laden')
    def test_dwell_houdt_vast(self):
        now = self.clock.t; self.state(stand='zelfverbruik', t=now - 100, guard_ts=now - 60)
        self.m.cycle(); r = self.eerste(); herspeel(self, r); self.assertTrue(r['guard']['aangehouden'])


# ---------------------------------------------------------------- 6. economische invoer in service.py (S60, S61, S65, S66, S31 overleefden)
class EconomischeInvoer(Basis):
    def test_eindwaarde_volgt_factor(self):
        self.ha.states['input_number.accu_eindwaarde'] = {'state': '0.3'}; self.m.cycle()
        sn = self.m.LAST['snap']; p = sn['par']; q = self.m.price_history()[0]
        verwacht = max(math.sqrt(p['eta']) * q - p['aanschaf'] / (p['cycli'] * p['cap_b']), 0.0) * 0.3
        self.assertAlmostEqual(sn['lam'], verwacht, 5)
    def test_kwartierprijzen_worden_uurgemiddelde(self):
        q = [('00', 0.20, 0.05), ('15', 0.30, 0.10), ('30', 0.40, 0.15), ('45', 0.50, 0.20)]
        raw = [{'start': f'2026-12-15T10:{mm}:00+01:00', 'all_in': a, 'market': m} for mm, a, m in q] + [{'start': '2026-12-15T11:00:00+01:00', 'all_in': 9.9}]
        h = int(dt.datetime.fromisoformat('2026-12-15T10:00:00+01:00').timestamp())
        got = self.m.parse_prices(raw); self.assertEqual(set(got), {h})
        self.assertAlmostEqual(got[h][0], 0.35, 9); self.assertAlmostEqual(got[h][1], 0.125, 9)
    def test_laadlimiet_verkleint_capaciteit_en_blokkeert_kalibratie(self):
        now = self.clock.t; self.state(last_full=now - 26 * 86400, guard_ts=now - 60); self.soc(60)
        self.ha.states['number.anker_solix_solarbank_max_ac_513_charging_limit'] = {'state': '90'}
        for p in self.ha.states[PRICE]['attributes']['prices'][:1]: p.update(all_in=-0.05, market=-0.05)
        self.m.cycle(); sn = self.m.LAST['snap']
        self.assertAlmostEqual(sn['par']['cap_b'], 7.0 * (90 - 5.0) / 100, 9)
        self.assertIsNone(sn['full_at']); self.assertNotIn('calib', self.rstate())


class Deeluur(Basis):
    REC, MIN = '02:00', 45                                                          # 02:45:10: nog 890 s in dit uur
    def test_fractie_van_het_lopende_uur(self):
        self.m.cycle(); self.assertAlmostEqual(self.m.LAST['snap']['frac'][0], 890 / 3600, 4)
        self.assertAlmostEqual(self.m.LAST['decide_in']['frac0'], 890 / 3600, 6)


# ---------------------------------------------------------------- 7. tie-break-lus: hysterese overleeft een lege accu
class HystereseEpisode(Basis):
    def test_na_accu_leeg_begint_een_nieuwe_episode_zonder_hysterese(self):
        """DEFECT (r3-qa L2): tb_actief blijft staan zolang elke cyclus zelfverbruik zonder toets is ('Accu leeg', 'Duur uur', 'Zon laadt'),
        dus ook dagen later. De eerste toets van een nieuwe episode krijgt dan drempel marge+hyst i.p.v. marge."""
        self.tuning(wacht_marge_kwh=0.08); self.step(); self.assertTrue(self.rstate()['tb_actief'])
        self.soc(5); self.step(3)                                                   # accu leeg: episode voorbij
        self.soc(23); self.tuning(wacht_marge_kwh=0.075, wacht_hyst_kwh=0.01); self.step()   # weer lading (zon), per 0,0778 in de band
        self.assertFalse(self.m.LAST['tb']['vuurt'], self.m.LAST['tb'])


# ---------------------------------------------------------------- 8. flapperen bij wisselend zonoverschot
class Flapperen(Basis):
    def test_onverwacht_zonoverschot_rond_300W_wisselt_niet_elke_dwell(self):
        """DEFECT (r3-qa L3): 'Onverwacht zonoverschot' (decide, planner_core.py:129) heeft geen hysterese; alleen de dwell remt.
        Overschot 300 +- 80 W (wolken): 6 standwissels in 45 min, elk een moduswissel van het apparaat."""
        import random
        rng = random.Random(1); out = self.step(45, before=lambda i: self.ha.states.__setitem__(PVP, {'state': str(450 + rng.gauss(300, 80))}))
        st = [b['stand'] for b in out]
        self.assertLessEqual(sum(a != b for a, b in zip(st, st[1:])), 2, ''.join(s[0] for s in st))


# ---------------------------------------------------------------- 9. aangehouden laden behoudt vermogen (S17 overleefde)
class DwellVermogen(Basis):
    def test_aangehouden_laden_houdt_het_vermogen_vast(self):
        now = self.clock.t; self.state(stand='laden', t=now - 200, vermogen_w=1500, guard_ts=now - 60)
        b = self.m.cycle(); self.assertEqual((b['stand'], b['vermogen_w']), ('laden', 1500))


# ---------------------------------------------------------------- 10. crashklasse van 16-12 (TypeError service.py:387, latent sinds kalibratiepad)
OPTIONEEL = ('alt_ontladen', 'alt_laden', 'alt_ontladen_kwh', 'o0_eff', 'o0_probe', 'buffer_kosten')
class OptioneleSolveruitvoer(Basis):
    """Contract op de naad solve_snapshot -> service: elk optioneel veld mag ONAFHANKELIJK None zijn (onder full_at/min_at kan het
    volle-uur-probe-tegenfeit onoplosbaar zijn terwijl het tegenfeit met de echte uurfractie oplost). Alle 64 combinaties."""
    def test_elke_combinatie_van_none_geeft_plan_en_record(self):
        import itertools
        self.ha.states['input_select.accu_nachtbuffer'] = {'state': 'Vol'}
        echt = self.m.solve_snapshot; fouten = []
        for n in range(len(OPTIONEEL) + 1):
            for weg in itertools.combinations(OPTIONEEL, n):
                def nep(sn, weg=weg):
                    sol = echt(sn)
                    if sol is not None:
                        for k in OPTIONEEL: sol[k] = None if k in weg else (0.05 if sol.get(k) is None else sol[k])
                    return sol
                self.m.solve_snapshot = nep
                try: self.m.cycle()
                except Exception as e: fouten.append((weg, repr(e)[:70]))
                self.clock.t += 60
        self.assertEqual(fouten, [], f'{len(fouten)} van 64 combinaties crashen')


class NachtSimulatie(unittest.TestCase):
    """Gesloten lus (property over service-cycli): apparaat volgt het commando, SoC integreert, minuut voor minuut.
    Invariant: geen enkele cyclus crasht. Scenario's: nachtbuffer krap (reproduceert live 16-12 03:14-04:59) en kalibratievenster."""
    SCEN = (('03:00', 14, 0.40, 0, 1, 'Slim', 50), ('04:00', 44, 0.40, 0, 1, 'Slim', 50), ('02:00', 30, None, 4, 26, 'Uit', 230))
    def test_geen_enkele_cyclus_crasht(self):
        for rec, soc0, p0, goedkoop, lf, modus, n in self.SCEN:
            with self.subTest(rec=rec, soc=soc0, modus=modus, kalibratie=lf >= 25):
                r = rec_at(rec); tmp = tempfile.mkdtemp(); clock = Clock(dt.datetime.fromisoformat(r['t']).timestamp())
                st0 = states_from_record(r); st0['input_select.accu_nachtbuffer'] = {'state': modus}; pr = st0[PRICE]['attributes']['prices']
                if p0 is not None: pr[0].update(all_in=p0, market=(p0 - 0.129) / 1.21)
                for x in pr[:goedkoop]: x.update(all_in=-0.05, market=-0.05)
                ha = FakeHA(st0, clock); m = load_service(ha, clock, tmp); patch_models(m, r)
                with open(m.STATE_FILE, 'w') as f: json.dump(dict(last_full=clock.t - lf * 86400, guard_ts=clock.t - 60), f)
                soc = float(soc0); fouten = []; st = 'zelfverbruik'; w = 0
                try:
                    for i in range(n):
                        ha.states[SOCE] = {'state': str(round(soc))}
                        try: b = m.cycle(); st, w = b['stand'], b['vermogen_w']
                        except Exception as e: fouten.append((i, round(soc), repr(e)[:50]))
                        p = (min(w, 2300) if soc < 100 else 0) if st == 'laden' else (-450 if st == 'zelfverbruik' and soc > 5 else 0)
                        soc = min(max(soc + p * 0.95 / 60 / 7000 * 100, 0.0), 100.0)
                        ha.states[BATCH] = {'state': str(max(p, 0))}
                        ha.states[MODE] = {'state': 'self_consumption' if st == 'zelfverbruik' else 'third_party_control', 'last_changed': OUD}
                        clock.t += 60
                finally: shutil.rmtree(tmp, ignore_errors=True)
                self.assertEqual(fouten, [], f'{len(fouten)} gecrashte cycli, eerste {fouten[:1]}')


# ---------------------------------------------------------------- 11. mislukte cycli moeten herspeelbaar zijn
class MisluktIsHerspeelbaar(Basis):
    def test_geen_oplossing_logt_toch_de_snapshot(self):
        """DEFECT (r3-qa M2): LAST['snap'] wordt pas gezet als er een oplossing is (service.py build_plan, else-tak). 'Planner vond geen
        oplossing' -- juist het geval dat je wilt herspelen (min_at/full_at-klem, HiGHS-tijdslimiet) -- laat geen snapshot achter."""
        self.m.solve_snapshot = lambda sn: None; b = self.m.cycle()
        self.assertTrue(b['reden'].startswith('Planner vond')); self.assertIn('snapshot', self.records()[-1].get('volledig') or {})
    def test_exceptie_na_het_oplossen_logt_de_snapshot(self):
        """DEFECT (r3-qa M2): het foutrecord (cycle()) bevat alleen de traceback; de crash van 16-12 was niet uit het log te herspelen."""
        def boem(*a, **k): raise TypeError('unsupported format string passed to NoneType.__format__')
        self.m.tie_break = boem
        with self.assertRaises(TypeError): self.m.cycle()
        self.assertIn('snapshot', self.records()[-1])


if __name__ == '__main__': unittest.main()
