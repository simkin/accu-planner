# Reviewronde 3 — QA / observability (r3-qa)

Datum: 2026-12-15/16. Geanalyseerde versies: **06270daa3e** (start ronde), **837db69c95** (nachtbuffer, live 15-12 07:56),
**9247fb1525** (crashfix). *Noot 16-12 09:06:* inmiddels staat **d52c6a07d5** live. Die versie zet alleen try/except om `nachtbuffer()` en om de uitlegtekst, met `LAST['uitleg_fout']`; de LP en de beslislogica zijn ongewijzigd. Mijn bevindingen blijven gelden. Wel maskeert dit vangnet voortaan fouten. Laat `OptioneleSolveruitvoer` daarom ook `m.LAST.get('uitleg_fout') is None` asserten, en neem `uitleg_fout` op in het logrecord. Alle analyses gedaan op kopieën in `/tmp/claude-0/s/147429818656/scratchpad/r3-qa/`
(`ap` = 06270daa3e, `ap2` = 837db69c95, `ap3` = 9247fb1525). In productie heb ik niets gewijzigd en niets herstart. HA heb ik alleen gelezen
(prijzen, nachtbuffer-helpers, `sensor.accu_plan`). Dit bestand is de enige schrijfactie in /root/accu-planner.

## Oordeel

**Niet** "geen HIGH/MEDIUM meer". Er staat **geen HIGH meer open**: de crash van 16-12 is in 9247fb1525 generiek gefixt en dat heb ik
geverifieerd. Er staan **2 MEDIUM** open:
- **M1:** testgaten op veiligheids- en invoerpaden. De fix is klaar: neem `tests/test_r3_qa.py` over (bijlage A).
- **M2:** mislukte cycli zijn niet uit het logboek te herspelen.

Daarnaast zijn er 7 LOW-bevindingen.

## 1. Suite

| versie | tests | resultaat |
|---|---|---|
| 06270daa3e | 95 | groen (12,6 s) |
| 9247fb1525 | 113 | groen |
| 9247fb1525 + `test_r3_qa.py` | 137 | groen, 6 expectedFailure (= de gedocumenteerde defecten L1, L2, L3, L5 en M2 ×2) |

## 2. Waarom ving geen enkele test de crash van 16-12 (service.py:387)?

**Oorzaak.** `alt_ontladen` is het tegenfeit met de echte uurfractie. Dat lost op. `alt_ontladen_kwh` is de volle-uur-probe: `frac0=1`,
een grotere geforceerde ontlading `e1` en `a0_fix=0`. Onder een krappe harde eis is die probe onoplosbaar en levert hij `None`. De
uitlegtekst formatteerde die `None` met `:.3f`, met een TypeError als gevolg.

Live gevolg: tussen 03:14 en 04:59 crashten 50 cycli. Van 04:15 tot 05:00 was er geen vers plan, dus HA viel terug op Zelfverbruik.
De SoC zakte van 44 naar 42%, en om 07:00 stond de accu op 97% in plaats van 100%.

Waarom geen test dit ving:
1. **Alle servicetests starten uit de gouden nacht van 13/14-12.** In die records zijn `alt_ontladen` en `alt_ontladen_kwh` óf allebei
   gevuld óf allebei None. `test_nachtbuffer.ServiceCyclus` draait één cyclus om 22:00 bij SoC 50, en daar bindt de buffer niet.
2. **Kerntests toetsen de uitvoer van `solve_snapshot`, niet hoe de service die uitvoer gebruikt.** Geen enkele test maakt de combinatie
   "het ene optionele veld wel gevuld, het andere None".
3. **Er is geen gesloten-lustest.** De combinatie ontstaat pas nadat de accu een tijd geladen heeft en de eis krap wordt. In mijn simulatie
   gebeurde dat tussen 03:13 en 05:13; live tussen 03:14 en 04:59.
4. **Het defect zat er al sinds 06270daa3e, in het kalibratiepad (`full_at`).** Mijn simulatie op 06270daa3e crasht in minuut 27
   (SoC 44) met dezelfde TypeError, toen op :359. `KalibratieLus` start met het goedkoopste uur = uur 0 en SoC 80; daar is de probe
   oplosbaar. Live was dit voor het eerst misgegaan bij de eerste kalibratie, rond **2027-01-06 10:00** (born/last_full 12-12 09:59 + 25 d).

**Testvormen die dit vangen.** Beide staan in bijlage A. Ik heb ze op alle drie de versies gedraaid: **rood op 06270daa3e en
837db69c95, groen op 9247fb1525**.
- **(a) Contracttest op de naad solver → service** (`OptioneleSolveruitvoer`, ~3 s). Een wrapper rond `solve_snapshot` zet elke
  deelverzameling van `alt_ontladen, alt_laden, alt_ontladen_kwh, o0_eff, o0_probe, buffer_kosten` op None, dus alle 64 combinaties,
  met nachtbuffer Vol. Invariant: de cyclus crasht niet. Deze test vangt de hele klasse, ook velden die er later bijkomen.
  `CrashRegressie` pint maar één combinatie.
- **(b) Property-test over service-cycli in een gesloten lus** (`NachtSimulatie`, ~5 s). Het apparaat volgt het commando en de SoC
  integreert per minuut. Invariant: geen enkele cyclus crasht. Drie scenario's:
  - krappe buffer om 03:00 bij SoC 14: rood vanaf minuut 20;
  - krappe buffer om 04:00 bij SoC 44: rood vanaf minuut 23;
  - kalibratievenster om 02:00 bij SoC 30: rood in minuut 27, op beide oude versies.

  Een volle nacht van 540 cycli (`nacht_sim.py`) reproduceerde het live-venster bijna exact.

## 3. Mutatieanalyse

`mut/run_mut.py`: elke mutant in een eigen kopie, volledige suite.

- **Ronde 1, 06270daa3e:** 80 mutanten, 53 gedood, **27 overleefden**.
  - Volledig onbewaakt: de **actuatiebewaking**. S11 haalt de hele controle weg en alle 95 tests blijven groen. Hetzelfde geldt voor
    S12–S15 en voor S26 (actuatiemelding wordt nooit opgeruimd).
  - Verder: modusmelding (S20, S21), het wissen na uitval (S03, S04), aangehouden laden zonder vermogen (S17), de volle-uur-probe (P12),
    logprecisie (S52, S53) en de economische invoer (S60, S61, S65, S66, S31).
- **Met `test_r3_qa.py`:** 19 van die 27 gedood. Er blijven 8 over:
  - P02 (`<` versus `<=`): quasi-equivalent.
  - S06: equivalent. Een toets zonder vuren laat de stand op `vasthouden`, dus de tak is onbereikbaar.
  - P24, S37, S41, S62, S63: effect verwaarloosbaar of praktisch onbereikbaar.
  - S27: zie L1.
- **Nachtbuffer, 9247fb1525:** 21 mutanten. De productiesuite doodt er 13. Overlevers:
  - N04: grens `>=` versus `>`.
  - N08: `nachtbuffer` staat niet in het volledige record.
  - N10: kalibratiepad zonder `min_at`.
  - N11: `kosten` wordt nooit gevuld.
  - N12: equivalent, want de helper-minimum 20 ligt boven lim.
  - N14: haalbaarheidsklem zonder standby.
  - N16: tegenfeit ontladen zonder buffer.
  - N20: probe-basis zonder buffer.

  Zie L7.

### Oordeel per risicogebied
- **Tie-break-lus en flapperen.** Goed gedekt: alle tie-break- en hysteresemutanten sterven behalve P02 (quasi-equivalent). P12 sterft
  nu door `ProbeEchteData`. Op echte data van 13-12 22:00 zou de maat zonder volle-uur-probe zakken van 0,038 naar 0,027 over het uur.
  Live heeft de nieuwe tie-break nog nooit gevuurd (14–16-12 was de accu leeg of aan het laden). Restpunten: L2 en L3, en de zaagtand
  in het setpoint (L4).
- **Kalibratiepad.** De K-tests doden de kalibratiemutanten, maar alleen in goedaardige toestanden; de latente crash uit §2 bewijst dat.
  `NachtSimulatie`-scenario 3 dekt dit nu.
- **Logfideliteit.** Zie §5. Herspelen van geslaagde cycli is exact. Mislukte cycli zijn niet te herspelen (M2).
- **Economie.** De LP-economie is goed gedekt (P30–P36 sterven). De service-invoer was ongedekt: eindwaarde × factor, middeling van
  kwartierprijzen, `cap_b` met laadlimiet, de deeluurfractie. `EconomischeInvoer` en `Deeluur` dekken dat nu. De Frank-terugleverprijs
  is geaccepteerd en meld ik niet opnieuw.
- **Notificaties.** `accu_laadt_ongevraagd`, `accu_geforceerd` en `accu_tuning` waren gedekt. `accu_modus` (S20, S21) en
  `accu_actuatie` (S11–S15, S26) waren dat niet; nu wel. Eén defect: L1.

## 4. Bevindingen

### HIGH
Geen open.

Opgelost in 9247fb1525: de TypeError op service.py:387. De fix is generiek, dus hij dekt ook het kalibratiepad. Geverifieerd met
(a) en (b) uit §2.

### MEDIUM

**M1. Testgaten op veiligheids- en invoerpaden** (`tests/*`; service.py:430-450, 452-466, 570; nachtbuffer)

*Faalscenario.* Een regressie in de actuatiebewaking komt groen door de hele suite. Haal je de controle volledig weg (S11), dan staat de
accu bij een Anker die het commando negeert zonder melding vast op "laden". Hetzelfde geldt voor de modusmelding (S21: nooit verstuurd)
en voor eindwaarde, kwartierprijzen, laadlimiet en deeluur. Bovendien is `tests/test_review_r3.py:65` vacuüm: met `BATCH=0` wist de
else-tak de teller toch, dus de test controleert de uitval-wislogica niet. Voor de nachtbuffer was er geen gesloten-lus- of
None-contracttest, en daardoor crashte de eerste bindende nacht (§2).

*Fix.* Neem `tests/test_r3_qa.py` over (bijlage A). Die doodt 19 van de 27 overlevers plus de crashklasse. Vul aan met de vier
nachtbuffer-asserts uit L7.

**M2. Mislukte cycli zijn niet herspeelbaar** (service.py:350-353, 398, 557-561)

*Faalscenario.* `LAST['snap']` wordt pas gezet in de else-tak, dus alleen als er een oplossing is. Twee gevallen laten daardoor alleen de
laatste 800 tekens traceback achter, zonder invoer:
- "Planner vond geen oplossing", bijvoorbeeld een onoplosbare `full_at`/`min_at`-combinatie of de HiGHS-tijdslimiet van 10 s. Na een
  uur volgt de melding `accu_geforceerd`, maar het log heeft niets om te herspelen.
- Elke exceptie ná het oplossen, zoals de crash van 16-12.

Juist dit zijn de gevallen waarvoor het logboek bestaat ("genoeg om te herberekenen").

*Fix.*
- Zet `LAST['snap'] = snap` direct na elke `mksnap`.
- Laat `log_decision` bij `sol is None` een volledig record schrijven met de snapshot en `uit=None`.
- Laat de except-tak van `cycle()` `snapshot=LAST.get('snap')` en `decide_in=LAST.get('decide_in')` aan het foutrecord toevoegen.

*Test.* `MisluktIsHerspeelbaar` (2× expectedFailure).

### LOW

**L1.** service.py:459 zet `mismatch_notified = True` vóór `notify()`. Weigert HA de melding, dan komt de modusmelding nooit meer.

*Fix:* zet de vlag pas als `notify()` True geeft, zoals al gebeurt bij `accu_laadt_ongevraagd` (:474).
*Test:* `Modusmelding.test_vlag_pas_na_succesvolle_melding`. Voor :474 ontbreekt nog een vergelijkbare test (mutant S27).

**L2.** service.py:397: `tb_actief` overleeft een lege accu, omdat elke cyclus zelfverbruik zonder toets is (Accu leeg, Duur uur, Zon
laadt). De eerste toets van een nieuwe episode, dagen later, gebruikt dan drempel marge+hyst (0,03) in plaats van 0,02. Het effect is
klein en gaat de veilige kant op (eerder inzetten).

*Fix:* wis `tb_actief` bij `soc <= lim+1` of na meer dan 2 uur zonder toets.
*Test:* `HystereseEpisode`.

**L3.** planner_core.py:139: "Onverwacht zonoverschot" heeft geen hysterese. Bij een overschot van 300 ± 80 W (wolken) zie je 6
standwissels in 45 minuten, en elke wissel is een moduswissel van het apparaat. Alleen de dwell remt dat af. In de winter speelt dit
weinig, in het voorjaar wel.

*Fix:* een vlag `in_zon` met aan-drempel +300 W en uit-drempel +150 W, naar analogie van `in_laden`.
*Test:* `Flapperen`.

**L4.** planner_core.py:126: het setpoint springt elke 1-2 minuten tussen 2250 en 2300 W. Live op 16-12 gebeurde dat tussen 03:03 en
06:02 ongeveer 90 keer. Oorzaak: `a0/frac0·1000` is 2299,99…, en `//50` floort dat naar 2250. Gevolgen:
- de helft van de tijd 2% minder laadvermogen;
- onnodige Modbus-schrijfacties;
- het vermogen is niet te herleiden uit de gelogde reeksen met 4 decimalen (strikte replay 16-12 05:47: 2300 versus 2250).

*Fix:* `int((x + 1e-6) // 50 * 50)` en `w_ruw` loggen in `decide_in`.

**L5.** service.py:444-445: no_soc tegen de BMS-taper. Een meetvenster dat boven 90% opnieuw start, toetst op +0,5% in 7 minuten. Dat
gebeurt na een HA-herstart, na meer dan 150 s uitval of na een eerdere fout. Ligt de echte laadstroom onder 98% lager dan ~600 W, dan
volgt een valse Actuatiefout en 15 minuten zelfverbruik (ontladen) midden in een kalibratie of nachtbuffer. Live op 16-12 laadde de accu
met 2,15 kW tot 97%, dus het risico is klein; daarom LOW.

*Fix:* toets `no_soc` alleen onder 90% (dezelfde grens als `no_power`).
*Test:* `Actuatie.test_kalibratie_taper_na_herstart_geeft_geen_valse_actuatiefout`.

**L6.** `replay_log.py` (alleen concrete punten bovenop het open punt "verbeteringen"):
- :22: `--list` crasht op foutrecords (KeyError 'stand'). Dat faalt nu juist op 16-12, met 50 foutrecords.
- :27: vergelijkt alleen `o`, met tolerantie 2e-3; decide, tie-break en guards niet.
- Er is geen controle op `v`. Daardoor geven 43 oude records (`v=None`) een valse AFWIJKING; met `planner_core.v6.py` herspelen ze exact.
- :30: what-if kan alleen `par` wijzigen, niet `min_at` of `full_at`. "Wat als de buffer Uit/80% stond" is zo niet te beantwoorden.

*Fix:*
- gebruik `r.get('stand', 'FOUT')`;
- neem de checks van `replay_strict.py` over (bijlage B);
- waarschuw als `r['v'] != CODE_VERSION`;
- voeg `--set min_at=none|kWh` toe.

`min_at` zelf herspeelt correct: 15-12 en 16-12 hebben 151 volledige records, waarvan 88 met `min_at`, met 0 afwijkingen. `--set` laat
`min_at` intact.

**L7.** Nachtbuffer-dekking (overlevers N08, N10, N16, N20). Niet getest:
- `attrs.nachtbuffer` in het volledige record;
- de combinatie kalibratie + buffer;
- de tegenfeiten onder een buffer (alleen "vuurt niet" wordt getoetst).

*Fix:*
- assert `record['volledig']['attrs']['nachtbuffer']['actief']` in `ServiceCyclus`;
- een kalibratiescenario met Vol;
- een handrekening voor `alt_ontladen` en `alt_ontladen_kwh` onder een bindende buffer.

## 5. Zijn de logs voldoende om een beslissing achteraf te debuggen?

**Ja voor geslaagde cycli.** `replay_strict.py` (bijlage B) herspeelt een record in 21 stappen: solver-uitvoer op 4 decimalen, tegenfeiten,
`decide()` met kalibratie-override, `tie_break()` met trace, `plan_*`, guards → eindstand, en de compacte velden. Resultaat:
- **Alle 248 volledige records met `v`** (14-16-12) zijn exact. De enige uitzondering is het herleiden van het vermogen uit afgeronde
  reeksen op 16-12 05:47 (L4).
- **3 willekeurige records** (seed 20261215) zijn **EXACT** op alle 21 checks:
  - 14-12 18:31:18 (06270daa3e);
  - 10:47:34 (e0c00f67c6);
  - 22:47:18 (06270daa3e).

  Kanttekening: alle drie staan op "Accu leeg", de enige stand in de geversioneerde logs van 14/15-12. Daarom herspeelt
  `LogIsHerspeelbaar` ook niet-triviale toestanden in de harness exact: tie-break vuurt, netladen, kalibratie en dwell.
- **Compacte records** beantwoorden het "waarom" (tb-trace, guard, `frac0`). Een volledig record komt er bij elke wijziging, elk uur en
  minstens elke 15 minuten.

**Nee voor mislukte cycli** (M2). Bij **oude records** moet je de juiste codeversie kiezen (L6).

## Bestanden (scratchpad, vluchtig)
- `/tmp/claude-0/s/147429818656/scratchpad/r3-qa/ap/tests/test_r3_qa.py` (= bijlage A)
- `/tmp/claude-0/s/147429818656/scratchpad/r3-qa/replay_strict.py` (= bijlage B; gebruik: `python3 -B replay_strict.py CODEDIR LOG[:regel]`)
- `/tmp/claude-0/s/147429818656/scratchpad/r3-qa/nacht_sim.py` (volle nacht, gesloten lus)
- `/tmp/claude-0/s/147429818656/scratchpad/r3-qa/mut/` (`run_mut.py`, `mutants.py`, `mutants_nb.py`, resultaten in `*.json`)


## Bijlage A — tests/test_r3_qa.py (24 tests: 18 groen, 6 expectedFailure = gedocumenteerde defecten)

```python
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

    @unittest.expectedFailure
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

    @unittest.expectedFailure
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
    di = v['decide_in']; ruw = decide(sol, di['frac0'], di['surplus_fc_kwh'], di['surplus_meas_w'], di['soc'], di['lim'], cw_w=di['cw_w'], room_kwh=di['room_kwh'], in_laden=di['in_laden'])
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
    @unittest.expectedFailure
    def test_na_accu_leeg_begint_een_nieuwe_episode_zonder_hysterese(self):
        """DEFECT (r3-qa L2): tb_actief blijft staan zolang elke cyclus zelfverbruik zonder toets is ('Accu leeg', 'Duur uur', 'Zon laadt'),
        dus ook dagen later. De eerste toets van een nieuwe episode krijgt dan drempel marge+hyst i.p.v. marge."""
        self.tuning(wacht_marge_kwh=0.08); self.step(); self.assertTrue(self.rstate()['tb_actief'])
        self.soc(5); self.step(3)                                                   # accu leeg: episode voorbij
        self.soc(23); self.tuning(wacht_marge_kwh=0.075, wacht_hyst_kwh=0.01); self.step()   # weer lading (zon), per 0,0778 in de band
        self.assertFalse(self.m.LAST['tb']['vuurt'], self.m.LAST['tb'])


# ---------------------------------------------------------------- 8. flapperen bij wisselend zonoverschot
class Flapperen(Basis):
    @unittest.expectedFailure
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
    @unittest.expectedFailure
    def test_geen_oplossing_logt_toch_de_snapshot(self):
        """DEFECT (r3-qa M2): LAST['snap'] wordt pas gezet als er een oplossing is (service.py build_plan, else-tak). 'Planner vond geen
        oplossing' -- juist het geval dat je wilt herspelen (min_at/full_at-klem, HiGHS-tijdslimiet) -- laat geen snapshot achter."""
        self.m.solve_snapshot = lambda sn: None; b = self.m.cycle()
        self.assertTrue(b['reden'].startswith('Planner vond')); self.assertIn('snapshot', self.records()[-1].get('volledig') or {})
    @unittest.expectedFailure
    def test_exceptie_na_het_oplossen_logt_de_snapshot(self):
        """DEFECT (r3-qa M2): het foutrecord (cycle()) bevat alleen de traceback; de crash van 16-12 was niet uit het log te herspelen."""
        def boem(*a, **k): raise TypeError('unsupported format string passed to NoneType.__format__')
        self.m.tie_break = boem
        with self.assertRaises(TypeError): self.m.cycle()
        self.assertIn('snapshot', self.records()[-1])


if __name__ == '__main__': unittest.main()
```

## Bijlage B — replay_strict.py (strikte herspeling van een logrecord)

```python
#!/usr/bin/env python3
"""Strikte herspeling van één logrecord: solver-uitvoer, decide(), kalibratie-override, tie_break(), guards -> eindstand.
Gebruik: python3 -B replay_strict.py CODEDIR LOGFILE[:regelnr] ...   (regelnr 1-based; zonder regelnr: alle volledige records)
Vergelijkt ALLES wat in het record staat; meldt per stap OK/AFWIJKING. Geen I/O buiten lezen."""
import sys, os, json, math
code = sys.argv[1]; sys.path.insert(0, code)
import numpy as np
from planner_core import solve_snapshot, decide, tie_break, REDEN_BEWAREN

FORCE = ('Sturing staat uit', 'Geen laadstand', 'Te weinig prijzen', 'Planner vond', 'Actuatiefout', 'Verbruiksprofiel', 'Geen accucap', 'Handmatig')


def r4(v): return [round(float(x), 4) for x in v]


def check(rec, verbose=True):
    out = []; ok = True
    def note(stap, good, info=''):
        nonlocal ok; ok &= bool(good); out.append(f"   {'OK ' if good else 'XX '} {stap}{(': ' + info) if info else ''}")
    v = rec['volledig']; sn = v['snapshot']; u = v['uit']
    sol = solve_snapshot(sn)
    note('solver oplosbaar', sol is not None)
    if sol is None: return ok, out
    for k in ('a', 'o', 's', 'g', 'waarde'):
        d = float(np.max(np.abs(np.array(r4(sol[k])) - np.array(u[k])))) if len(u[k]) else 0.0
        note(f'uit.{k} (4 dec)', d <= 1e-4 + 1e-12, f'max|Δ|={d:.2g}')
    note('uit.obj', abs(round(float(sol['obj']), 4) - u['obj']) <= 1e-4, f"{round(float(sol['obj']), 4)} vs {u['obj']}")
    for k in ('alt_ontladen', 'alt_laden', 'alt_ontladen_kwh', 'o0_eff', 'o0_max', 'a0_max'):
        if k not in u: continue
        a, b = sol.get(k), u[k]
        same = (a is None and b is None) or (a is not None and b is not None and abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(b))))
        note(f'uit.{k}', same, f'{a!r} vs {b!r}' if not same else f'{b!r}')
    if 'decide_in' not in v or 'decide_ruw' not in v:
        note('decide_in/decide_ruw aanwezig (code >= e0c00f67c6)', False, 'oud record: beslissing niet herleidbaar'); return ok, out
    di = v['decide_in']
    ruw = decide(sol, di['frac0'], di['surplus_fc_kwh'], di['surplus_meas_w'], di['soc'], di['lim'], cw_w=di['cw_w'], room_kwh=di['room_kwh'], in_laden=di['in_laden'])
    calib = v['ctx']['calib']
    if calib and di['soc'] is not None and di['soc'] < 99.5:                      # service.py: kalibratie-override na decide()
        ruw = ('laden', int(min(di['cw_w'], 2350.0) // 50 * 50), 'Kalibratie: accu volledig laden')
    note('decide() + kalibratie-override == decide_ruw', list(ruw) == list(v['decide_ruw']), f'{list(ruw)} vs {v["decide_ruw"]}')
    # ook met de GELOGDE (afgeronde) uit-reeksen: kan een lezer zonder solver de beslissing herleiden?
    solL = {k: (np.asarray(x) if isinstance(x, list) else x) for k, x in u.items()}
    ruwL = decide(solL, di['frac0'], di['surplus_fc_kwh'], di['surplus_meas_w'], di['soc'], di['lim'], cw_w=di['cw_w'], room_kwh=di['room_kwh'], in_laden=di['in_laden'])
    if calib and di['soc'] is not None and di['soc'] < 99.5: ruwL = ruw
    note('decide() op gelogde (afgeronde) reeksen', list(ruwL) == list(v['decide_ruw']), f'{list(ruwL)}')
    tn = v['ctx']['tuning']
    fin = tie_break(*v['decide_ruw'], sol, di['soc'], di['lim'], calib, tn['wacht_marge_kwh'], tn['wacht_hyst_kwh'], rec['tb']['actief'])
    note('tie_break() == decide_uit', list(fin[:3]) == list(v['decide_uit']), f'{list(fin[:3])}')
    note('tie_break-trace == rec.tb', fin[3] == rec['tb'], '' if fin[3] == rec['tb'] else f'{fin[3]} vs {rec["tb"]}')
    # plan (vóór guards): decide_uit, tenzij een geforceerde reden de beslissing overschreef
    forced_plan = any(rec['plan_reden'].startswith(x) for x in FORCE)
    if not forced_plan:
        note('plan_stand/plan_reden == decide_uit', [rec['plan_stand'], rec['plan_reden']] == list(v['decide_uit'])[0:3:2], f"{rec['plan_stand']}/{rec['plan_reden']}")
    g = rec['guard']
    if g.get('fout'): exp = ('zelfverbruik', 'Actuatiefout: accu volgt het commando niet')
    elif g.get('aangehouden'): exp = (g['vorige'], rec['plan_reden'] + ' (even aanhouden)')
    else: exp = (rec['plan_stand'], rec['plan_reden'])
    note('guards -> eindstand/reden', (rec['stand'], rec['reden']) == exp, f"{rec['stand']}/{rec['reden']}" + ('' if (rec['stand'], rec['reden']) == exp else f' verwacht {exp}'))
    # compacte velden uit de oplossing
    p0 = sn['prijs'][0]; inzet = math.sqrt(sn['par']['eta']) * (p0 - sn['par']['marge']) - sn['par']['aanschaf'] / (sn['par']['cycli'] * sn['par']['cap_b'])
    note('prijs_nu/inzetten herleidbaar', rec['prijs_nu'] == round(p0, 3) and rec['inzetten'] == round(inzet, 3), f"{rec['prijs_nu']}, {rec['inzetten']} vs {round(p0, 3)}, {round(inzet, 3)}")
    exp_alt = None if sol.get('alt_ontladen') is None else round(sol['alt_ontladen'], 3)
    note('alt_ontl/alt_laden herleidbaar', rec['alt_ontl'] == exp_alt and rec['alt_laden'] == (None if sol.get('alt_laden') is None else round(sol['alt_laden'], 3)), f"{rec['alt_ontl']}, {rec['alt_laden']}")
    return ok, out


if __name__ == '__main__':
    for arg in sys.argv[2:]:
        fn, _, ln = arg.partition(':')
        lines = open(fn).read().splitlines()
        idx = [int(ln) - 1] if ln else [i for i, l in enumerate(lines) if '"volledig"' in l]
        nok = 0
        for i in idx:
            rec = json.loads(lines[i])
            if 'volledig' not in rec: print(f'{fn}:{i + 1} {rec["t"]} compact record: geen snapshot'); continue
            ok, out = check(rec)
            nok += not ok
            if ln or not ok:
                print(f'{os.path.basename(fn)}:{i + 1}  t={rec["t"]}  v={rec.get("v")}  stand={rec["stand"]}  reden={rec["reden"]!r}  -> {"EXACT" if ok else "AFWIJKING"}')
                print('\n'.join(out))
        if not ln: print(f'{fn}: {len(idx)} volledige records, {nok} met afwijking')
```
