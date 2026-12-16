# Contra-expertise review thuisaccu-planner (`bb1ca61bf4`)

**Oordeel in 3 zinnen:**
De wiskundige basis van de LP (`planner_core.py`) en de fail-safe naar Zelfverbruik zijn degelijk, en een onafhankelijke backtest op `history.json` bevestigt dat de planner ~€70–77/jr meer opbrengt dan Zelfverbruik en dat `Slim` (4 kWh) onder de aanname η=0,85 ~€7–10/jr kost. In productie zitten echter drie directe regressies/defecten — waaronder twee in de zojuist uitgerolde LOW-ronde (`bb1ca61bf4`): `laad_factor = 0,94` knijpt ook het echte laadvermogen naar 2150 W, de uurgrens-doorlaadfix (`frac0 < 0.1`) is dode code door `frac[0] >= 0.1`, en de HA-automation `accu_planner_hersteld` mist de `> 900s`-conditie uit ronde 3. Daarnaast wijzen de echte HA-metingen (13–16 dec) op een lager rendement (~81% actief / ~75% incl. rust) en modus-afhankelijke standby (~19 W in `third_party_control`, ~9,5 W leeg in `self_consumption`), waardoor het aanhouden van 100% nachtbuffer bij 80% rendement ~€15/jr kost en 60–75% economisch verstandiger is.

---

## 1. Economie (onafhankelijke backtest op `history.json`)

Onafhankelijk nagebouwd in `/tmp/gemini-accu/gemini_bt.py` (zonder scripts uit eerdere rondes) met `history.json` + `gti_cols.json` (`oost`), causale 21-daagse verbruiksmediaan en 14-daagse PV-ratio, over 8.140 gemeenschappelijke meter+prijs-uren (339,2 dagen: 30-12-2025 t/m 10-12-2026; ontbrekend PV-gat 3–12 nov gevuld uit `k·gti·0,85` terwijl `net = imp − exp` exact uit de P1-meter komt; jaarcijfers maandgeschaald zoals gebruikelijk). **Let op (AANNAME/kader):** omdat teruglevering tegen marktprijs `m` is gewaardeerd (geen saldering), gelden deze bedragen voor de situatie vanaf 2027; onder saldering in 2026 is de zon-opbrengst veel lager.

| Scenario (`cycli=10000` tenzij anders vermeld) | 339d (€) | €/jr (mw) | Winter (€/jr) | Zomer (€/jr) | Overig (€/jr) | Δ t.o.v. basis | Cycli/jr | Netlading kWh/jr |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Zelfverbruik (`eta=0,85`, `sb=20W const`) | 214,8 | 219,7 | -13,1 | 137,1 | 95,7 | – | 194 | 0 |
| LP `Uit` (`K=1`, `eta=0,85`, `sb=20W const`) | 277,2 | 296,3 | 19,0 | 156,6 | 120,7 | +76,6 vs ZV | 252 | 501 |
| LP `Uit` (`K=6`, `eta=0,85`, `sb=20W const`) | 282,0 | 301,3 | 19,4 | 158,8 | 123,1 | +81,6 vs ZV | 250 | 509 |
| LP `Slim` 4 kWh (`K=1`, `eta=0,85`, `sb=20W`) | 269,6 | 288,7 | 12,2 | 156,3 | 120,2 | -7,6 vs LP Uit | 305 | 905 |
| LP `Slim` 4 kWh (`K=6`, `eta=0,85`, `sb=20W`) | 275,0 | 294,3 | 13,3 | 158,5 | 122,5 | -7,0 vs LP Uit | 302 | 903 |
| LP `Vol` 100% (`K=1`, `eta=0,85`, `sb=20W`) | 21,4 | 30,5 | 8,2 | 2,1 | 20,3 | -265,8 vs LP Uit | 260 | 1754 |
| Perfecte DP (`eta=0,85`, `sb=20W const`) | 299,0 | 322,7 | 28,3 | 168,6 | 125,9 | +26,4 vs LP Uit | 271 | – |
| **Modus-afhankelijke standby** (ZV 6 W, `third_party` 19 W) | | | | | | | | |
| Zelfverbruik (`sb=mode_dep 6W`) | 243,2 | 251,4 | 0,5 | 144,9 | 105,9 | – | 199 | 0 |
| LP `Uit` (`sb=mode_dep`) | 299,1 | 320,6 | 29,5 | 163,1 | 128,1 | +69,2 vs ZV | 256 | 495 |
| LP `Slim` 4 kWh (`sb=mode_dep`) | 289,6 | 310,8 | 20,7 | 162,7 | 127,4 | -9,8 vs LP Uit | 310 | 899 |
| **Gevoeligheid werkelijk rendement** (`sb=20W const`) | | | | | | | | |
| Zelfverbruik (`eta_real=0,80`) | 201,7 | 206,2 | -13,8 | 130,5 | 89,5 | – | 192 | 0 |
| LP `Uit` (`eta_real=0,80`, `plan=0,85`) | 257,2 | 274,0 | 12,1 | 149,3 | 112,7 | +67,8 vs ZV | 251 | 518 |
| LP `Uit` (`eta_real=0,80`, `plan=0,80`) | 256,7 | 273,0 | 11,3 | 149,2 | 112,5 | +66,8 vs ZV | 236 | 405 |
| LP `Slim` 4 kWh (`eta_real=0,80`, `plan=0,85`) | 243,7 | 259,1 | -1,5 | 148,9 | 111,7 | **-14,9 vs LP Uit** | 304 | 936 |
| Zelfverbruik (`eta_real=0,75`) | 187,8 | 191,9 | -14,5 | 123,5 | 82,9 | – | 191 | 0 |
| LP `Uit` (`eta_real=0,75`, `plan=0,85`) | 234,6 | 249,0 | 4,7 | 140,9 | 103,4 | +57,1 vs ZV | 250 | 540 |
| **Slijtage, exportformule, bufferdoel, airco** | | | | | | | | |
| LP `Uit` (`cycli=6000`, €0,034/kWh) | 255,5 | 273,0 | 14,7 | 146,7 | 111,6 | +69,9 vs ZV6k | 241 | 424 |
| LP `Slim` (`cycli=6000`) | 244,6 | 261,8 | 4,7 | 146,4 | 110,7 | -11,2 vs LP Uit | 293 | 825 |
| LP `Uit` (`wear=0`, kasstroom) | 312,2 | 333,6 | 26,9 | 171,2 | 135,5 | +88,9 vs ZV0 | 278 | 691 |
| LP `Uit` (Frank export `1,21*(m-0,0105)`) | 281,5 | 300,9 | 18,5 | 160,4 | 122,0 | +4,6 vs `pe=m` | 252 | 503 |
| LP `Slim` drempel `2 kWh` / `6 kWh` | 274,2 / 267,1 | 293,5 / 286,1 | 16,5 / 11,4 | 156,3 / 156,1 | 120,7 / 118,5 | -2,8 / -10,2 | 281 / 318 | 718 / 1008 |
| LP `Slim` doel `75%` / `60%` | 272,2 / 273,9 | 290,7 / 292,2 | 13,8 / 15,1 | 156,4 / 156,5 | 120,5 / 120,6 | **-5,6 / -4,1** | 291 / 282 | 804 / 735 |
| Onverwachte airco `+3 kWh/dag` (09–21u): `Uit` vs `Slim` | 263,1 vs 254,5 | 281,5 vs 272,8 | 16,4 vs 8,7 | 151,2 vs 150,9 | 113,9 vs 113,2 | **-8,7 vs LP Uit** | 243 vs 302 | 597 vs 1040 |

**Conclusies economie:**
1. **"Planner ≈ +€75/jr t.o.v. zelfverbruik" klopt onder η=0,85** (mijn `K=1` met archief-GTI geeft +€76,6/jr; `K=6` geeft +€81,6/jr; `r3-econ` met weerberichtfout zat op +€75,1/jr). Bij modus-afhankelijke standby (~6 W leeg vs ~19 W vasthouden) is het +€69,2/jr; bij werkelijk rendement η=0,80 is het +€67,8/jr.
2. **"Nachtbuffer Slim kost ~€10/jr" klopt alleen bij η=0,85** (-€7,0 tot -€9,8/jr). Bij η=0,80 **verdubbelt de verliespost van `Slim` naar -€14,9/jr** (winteropbrengst zakt van +€12,1 naar -€1,5/jr), omdat `Slim` ~400 kWh/jr extra netstroom rondpompt bij krappe spreads.
3. **Slijtage €0,020/kWh (`1340 / (10000 × 6,65)`) is voor de *planner* goed verdedigbaar, maar om een andere reden dan "10.000 echte cycli":** AANNAME: LFP-specificatie van Anker is doorgaans ~6.000 cycli / 10 jaar garantie (~12–15 jaar kalenderlevensduur). Bij 250–305 cycli/jr is 6.000 cycli pas na 20–24 jaar bereikt. De **kalenderlevensduur** is dus bindend, niet de cyclusteller; de echte marginale slijtage per extra kWh ligt daardoor dichter bij €0,00–€0,02/kWh dan bij €0,034/kWh. In `accu_kpi` voor terugverdientijd geldt echter de kasstroom (`wear=0`: ~€334/jr → ~4,0 jaar terugverdientijd bij η=0,85; bij η=0,80 ~€305/jr → ~4,4 jaar).
4. **Rendement 0,85:** Gemeten data (zie §4) duiden erop dat 0,85 licht optimistisch is (actief ~81% bij lage ontlaadlast, ~75% incl. 15 uur stilstand).

---

## 2. Nachtbuffer en eerste buffernacht (16-12 02:00–07:00)

- **Is "om 07:00 vol (100%)" de juiste vorm voor overdag-airco?** **Nee.** Op een doorsnee winterdag (zoals 16-12) ligt het goedkoopste nachtuur op €0,270 en het duurste dag/avond-uur op €0,348–€0,353 (middagdip 11–13u zelfs €0,299–€0,307). Bij η=0,85 + €0,022 slijtage kost netstroom via de accu €0,340–€0,377/kWh geleverd (bij η=0,80 zelfs €0,360–€0,400/kWh). **De airco overdag direct uit het net voeden is dus meestal goedkoper dan nachtbufferstroom uit de accu.** Zelfs als je 3 kWh/dag *onvoorspelbaar* overdag verbruik toevoegt (buiten `huisverbruik_profiel`), verliest `Slim 100%` nog steeds **-€8,7/jr** t.o.v. `LP Uit` (in `r3-econ` §3 leerde het profiel die 3 kWh ook nog eens mee, waardoor die test het echte airco-risico niet eens mat).
- **100% vs 60–75%:** De eis `100%` (6,65 kWh) dwong op 16-12 om 4 nachturen te gebruiken; als het niet door een crash was onderbroken, is het verschil met `75%` (~5 kWh) dat je het op-één-na-duurste nachtuur (02:00 €0,286 of 06:00 €0,302) vermijdt en ~1,7 kWh ruimte houdt voor onverwachte zon. In de backtest halveert `60%` het verlies van `Slim` van -€7,6 naar **-€4,1/jr**.
- **Zondrempel 4 kWh:** Redelijk als *winter-aan/zomer-uit*-schakelaar (81–127 nachten/jr). Let wel op dat `zon` in `service.py:264` totale PV-opwek is, geen overschot (bij 4 kWh opwek gaat ~2 kWh direct het huis in), maar een hogere drempel (6 kWh) wordt direct duurder (-€10,2/jr).
- **Analyse nacht 16-12 (`decisions-2026-12-16.jsonl`):**
  - `02:00`: SoC 4%, `min_at = [4, 6.65]`. Vrij plan (`Uit`) zou **0,00 kWh** laden (obj €4,1203). `Slim` plande `[0.35, 2.30, 2.30, 2.30]` kWh AC voor 02–05u (€0,286/0,270/0,274/0,281), `buffer_kosten = €0,161` (`excl_marge = €0,102`).
  - `02:57`: Uur 02:00 was vol (`0,334 kWh` AC geladen, SoC 10%); de planner schakelde naar `vasthouden` (`Lading bewaren voor een beter uur`), waardoor de 5-minuten-dwell het laden om `03:00` (€0,270!) drie minuten tegenhield tot `03:03`.
  - `03:14–03:17` (4 cycli) en `04:15–04:59` (46 cycli): deterministische `TypeError`-crash (`alt_ontladen_kwh=None`). Om `04:19` viel HA terug op `self_consumption` (`0,263 kWh` ontladen tegen €0,274; SoC zakte van 44% naar 42%).
  - `05:00–07:00`: Door de gemiste lading moest de LP alsnog `2,226 kWh` bijladen in het duurdere uur `06:00` (€0,302). Eindstand om `07:00`: SoC **97%**, o.a. doordat `r - 0.01` en de `frac[0] >= 0,1`-klem het vermogen tussen `06:47` en `06:59` terugschroefden (`2250 → 2200 → 2150 → 1950 W`).

---

## 3. Faalgedrag & bewust open gelaten punten

- **HA-uitval:** Als HA stopt of herstart terwijl de accu in `third_party_control` staat (bv. `2300 W` laden of `0 W` vasthouden), houdt het Anker-apparaat dat laatste setpoint **onbeperkt** vast (geen hardware-watchdog). Bij HA-herstart met draaiende planner herstelt `accu_sturing_uitvoeren` (trigger `homeassistant: start`) direct naar `self_consumption` tot `sensor.accu_plan` weer gepost wordt.
- **Prijsfeed-uitval:** Fail-safe: bij verouderde/lege `prices` wordt `len(hours) < 3` → `Te weinig prijzen bekend` → `zelfverbruik`; vanaf 18:00 waarschuwt `accu_prijzen` (eenmalig — zie LOW-bevinding) en na 1 uur geforceerd waarschuwt `accu_geforceerd`.
- **Modbus-uitval:** `operating_mode` `unavailable`/`unknown` blokkeert de executor-conditie (`accu_sturing.yaml:149`); een bevroren maar niet-`unavailable` `soc` bij laden wordt na 7 min gevangen door `no_soc` → `Actuatiefout` → 15 min Zelfverbruik. Een bevroren `soc` bij ontladen of `vasthouden` blijft wel onopgemerkt als `operating_mode` niet `unavailable` is.
- **NAS-herstart / planner-uitval:** Na 300 s verlopen hartslag zet HA de accu terug naar `self_consumption` (fail-safe). `state.json` en `crash.json` zijn atomair met `fsync` / `os.replace`.
- **DST (zomer-/wintertijd):** Getest op 28-03-2027 en 31-10-2027 in Python: `parse_prices`, `nachtbuffer`, `vol_eenmalig` en `pv_model` (`d1`, `d2`) rekenen allemaal via UTC-timestamps en `timedelta(days=1)` op `ZoneInfo` en zijn DST-veilig.
- **Oordeel bewust open gelaten punten:**
  1. **`ops-L5` (laatste plan volgen tot einde prijsuur i.p.v. na 5 min terug naar Zelfverbruik):** **Terecht open gelaten / niet doen.** Als de planner crasht tijdens `vasthouden`, zou je tot 55 minuten zonopslag of avondontlading blokkeren; bovendien verbergt het bugs in de planner en maakt het de fail-safe executor onnodig complex. Nu `uitleg_fout` geïsoleerd is en `accu_crash` meldt, is de 5-min-terugval veiliger.
  2. **Fysieke standbymeting (90% en 30%):** **Terecht uitgesteld** naar een vlakke prijsdag, maar met een belangrijke nuance uit bestaande logs (zie §4).
  3. **Volledig jaar backtest (365d via PT15M):** **Terecht open gelaten**; kalendermaand-opschaling dekt het verlies van dec 11–29 en mei 7–18 grotendeels af.

---

## 4. Model vs werkelijkheid (gemeten in logs & HA-statistieken)

1. **Laadsnelheid (`2250–2300 W` commando):**
   In `16-12 05:00–07:00` (gemiddeld commando ~2275 W) mat HA's `accu_laden_energie` **2,221 kWh** (05–06u) en **2,226 kWh** (06–07u), oftewel **97,7% van het gevraagde AC-vermogen** (niet 94%!). De SoC steeg van 42% → 70% → 97% (+55% = **3,85 kWh** bij `7,0 kWh` nominaal), wat neerkomt op **`etac = 3,85 / 4,447 = 0,866`** (of `~0,88–0,90` over 03–07u incl. afronding), lager dan het model `sqrt(0,85) = 0,922`.
2. **Standby-verlies (`0,005/u` proportioneel vs constant):**
   - `13-12 06:00–21:00` (`vasthouden` in `third_party_control`, SoC 59% → 55%): `-0,28 kWh / 15u` = **18,7 W**.
   - `14-12 05:43–20:23` (`zelfverbruik` leeg, SoC 5% → 4% in 7u22m, 4% → 3% in 7u18m): `-0,14 kWh / 14,67u` = **9,5 W** (en daarna 16 uur op de 3%-ondergrens zonder verdere daling).
   - Het proportionele model `0,005 * s` voorspelt bij 4–5% SoC ~1,5 W (6× te laag). Het echte standby-verlies is vrijwel zeker **modus-afhankelijk**: ~19 W wanneer de omvormer in `third_party_control` actief blijft vs ~9,5 W in `self_consumption` (tot de 3%-vloer).
3. **Rendement (0,85 aanname vs gemeten):**
   - Volledige geïsoleerde cyclus `13-12 04:00` (5%) → `05:59` (59%) → `14-12 06:00` (5%, na 15u vasthouden): **4,173 kWh** AC geladen, **3,141 kWh** AC ontladen → **75,3% round-trip incl. rust**. Zonder de 15u rust (55% → 5% = 50/54 van geladen energie, 9u ontladen à ~350 W): `3,141 / (4,173 × 50/54)` = **81,3% actief** (bij `etac ≈ 0,906`, `etad ≈ 0,897`).
   - `16-12 07:00–09:33` (ontladen 97% → 77% = -1,40 kWh DC, AC uit = 1,118 kWh): **79,9% `etad`** (marge ±4% door integer SoC-afronding).
   - **Totale 108-uurs balans** (`accu_kpi`): 12,30 kWh geladen, 4,84 kWh ontladen; bij η=0,85 had `voorraad` ~6,05 kWh moeten zijn, terwijl 77% SoC maar 5,04 kWh bruikbaar vertegenwoordigt (~1,0 kWh verschil door lager rendement + standby).
4. **PV- & verbruiksmodel:** `accu_kpi` laat voor 12–15 dec zien: verbruiksvoorspelling `15,8 / 15,7 / 15,0 / 14,8 kWh` vs werkelijk `15,0 / 13,8 / 14,8 / 12,3 kWh` (keurig binnen ~10%). PV-voorspelling `1,8 / 0,6 / 0,2 / 0,6 kWh` vs werkelijk `2,0 / 1,0 / 0,5 / 1,9 kWh` (`zon_factor = 0,56` door winterschaduw op oost-panelen). Ook valt op dat `accu_laden_energie` directe `solar_power` meetelt (`15-12 12–13u`: `ch = 0,056 / 0,036 kWh` bij `sp = 55,9 / 36,0 W`).

---

## 5. Bevindingen (code, HA en KPI)

### MEDIUM-1: `laad_factor = 0,94` knijpt ook het echte hardware-laadvermogen naar 2150 W *(nieuw)*
- **Waar:** `service.py:297` en `service.py:365` (`planner_core.py:121, 131`)
- **Faalscenario:** `service.py:297` geeft `cw * 0,94 = 2,162 kW` mee aan `Par`, waardoor `solve()` `sol['a'][0]` begrenst op `≤ 2,162 kWh/u`. Vervolgens berekent `decide()` op `planner_core.py:121` het hardware-setpoint direct uit `sol['a'][0]`: op de snapshot van `16-12 05:00` levert dit **`w = 2150 W` i.p.v. `2300 W`** (-6,5%). Daardoor laadt de accu in het echt ook 6,5% trager (`~26,4%/u` i.p.v. `28%/u`), blijft het model sneller dan de werkelijkheid, en moet een krappe nachtbuffer langer in duurdere uren laden.
- **Voorgestelde fix:** Houd `par.cw` gelijk aan het AC-commando (`cw / 1000.0`) en schaal óf in `decide()` bij vol vermogen (`a0 / laad_factor` als `a0 >= 0,95 * cw_w * laad_factor`), óf modelleer het gemeten verschil daar waar het echt zit: iets lager laadrendement (`etac ≈ 0,88`) of aparte `eff_cw` die niet het Watt-commando aftopt.

### MEDIUM-2: `r3-LP-6` ("doorladen op uurgrens") is dode code in productie *(nieuw)*
- **Waar:** `planner_core.py:134` en `service.py:326`
- **Faalscenario:** `decide()` controleert `if in_laden and frac0 < 0.1 and ...`. Echter `service.py:326` klemt `frac[0] = max(..., 0.1)`. Daardoor is `frac0` in live `service.py` altijd `≥ 0,1` en is `frac0 < 0.1` **onbereikbaar**. Op de echte `16-12 02:57`-snapshot (`frac0 = 0,1`, `a[0] = 0,0`, `a[1] = 2,3`, `in_laden=True`) geeft de huidige code `bb1ca61bf4` nog steeds `vasthouden` terug, gevolgd door 3 minuten dwell-pauze om `03:00` (€0,270; ~0,1 kWh misgelopen). De nieuwe unit-test `tests/test_r3_low.py:22` ving dit niet omdat hij `decide()` direct aanriep met synthetische `frac0 = 0.05`.
- **Voorgestelde fix:** Geef `frac_real` (ongeklemd onder 0,1) of `frac0 <= 0.1001` mee voor de uurgrens-check (of gebruik `frac_real` als extra arg in `decide`), en voeg een `ServiceCyclus`-test op `:57` toe in `test_r3_low.py`.

### MEDIUM-3: `accu_planner_hersteld` vuurt valse storingsmeldingen bij elke HA-herstart en korte hapering *(nieuw)*
- **Waar:** `review/ha-package-accu_sturing.yaml.kopie:219-234`
- **Faalscenario:** In `r3-ops M1` was de voorgestelde HA-automation voorzien van `conditions: ["{{ (now() - trigger.from_state.last_changed).total_seconds() > 900 }}"]`. In `accu_sturing.yaml` is deze conditie weggelaten. Gevolg: elke keer dat HA herstart (waarbij `binary_sensor.accu_planner_ok` 1 minuut op `off` start en dan naar `on` gaat) of bij elke korte 4-minuten-vertraging (>180s `accu_planner_ok`, maar <300s executor-terugval), maakt `accu_planner_hersteld` een blijvende notificatie *"De planner was stil... In die tijd stond de accu op Zelfverbruik"* — ook als de planner niet stil lag en de accu niet terugviel.
- **Voorgestelde fix:** Voeg `for: "00:15:00"` aan een `from: "off"`-trigger (of de conditie `trigger.from_state.state == 'off'` + duur > 900 s sinds `last_changed`) toe aan `accu_planner_hersteld`, of herstel alleen als `accu_planner_storing` ook echt getriggerd heeft.

### LOW-1: `r - 0,01` marge + `frac[0] >= 0,1` clamp knijpen laadvermogen in het laatste kwartier *(nieuw)*
- **Waar:** `planner_core.py:53, 120` en `service.py:326`
- **Faalscenario:** `lb = min(..., r - 0.01, ...)` laat `0,01 kWh` DC (`0,01085 kWh` AC) speling in het laatste bufferuur (`06:00`), waardoor `a0` daalt met `10,85 / frac0` Watt: op `16-12` zakte het commando daardoor van `2250 W` naar `2200 W` (`06:47`, `frac0=0,214`) en `2150 W` (`06:54`, `frac0=0,1`). Daarna (06:58, SoC 97%, `room ≈ 0,18 kWh`) rekende `frac[0] = 0,1` (6 min) terwijl er nog maar 1,8 min over was (`frac_real = 0,03`), wat `0,195 / 0,1` = **1950 W** opleverde i.p.v. 2300 W (en bij 98,5% SoC slechts ~900 W).
- **Voorgestelde fix:** Gebruik `r - 1e-4` in `planner_core.py:53`, en bereken `w` in `decide()` met de echte resterende fractie `frac_real` (of alleen klemmen voor stabiliteit in de LP, niet in de vermogensconversie `a0 = sol['a'][0] / frac_real * 1000`).

### LOW-2: 6-uurs herhaalmelding (`r3-ops L4`) is maar bij 2 van de 6 meldingen ingebouwd *(onvolledig opgelost r3-ops L4)*
- **Waar:** `service.py:478` (`accu_tuning`), `:493` (`accu_prijzen`), `:513` (`accu_geforceerd`), `:613` (`accu_crash`)
- **Faalscenario:** Na `bb1ca61bf4` herhalen alleen `accu_modus` (`:470`) en `accu_laadt_ongevraagd` (`:484`) na 6 uur. De vier andere persistente meldingen gebruiken nog een booleaanse vlag (`True`). Als HA om `19:00` herstart terwijl morgenprijzen ontbreken (`accu_prijzen`) of als `sensor.accu_plan` urenlang vastzit op `Geen laadstand` (`accu_geforceerd`), verdwijnt de notificatie in HA maar blijft de vlag `True` in `state.json`/`crash.json`, en komt er nooit meer een herinnering.
- **Voorgestelde fix:** Gebruik overal hetzelfde timestamp-patroon (`now - float(s.get(...) or 0) > 6 * 3600`).

### LOW-3: `kpi.py` onderschat slijtage met 8,7% en rekent met `+0,5 kWh` voorraadmarge zonder standby *(eerder gevonden door Antigravity 15-12 + nieuw)*
- **Waar:** `kpi.py:106, 108, 110`
- **Faalscenario:** (a) Regel 110 trekt `o * WEAR` af i.p.v. `(o / ETA_S) * WEAR` (zie Antigravity 15-12). (b) Regel 106 zet `usable = (sc - lim)/100 * cap + 0.5` en heeft geen standby in de balans. Zodra de echte verliezen (standby + lager rendement) >0,5 kWh oplopen (zoals vandaag `16-12 09:33` bij 77% SoC: `usable = 5,54` vs `stock = 5,73`), boekt `lost` dat verschil ineens als verlies in het lopende uur, wat vandaag `dag: -€0,12` veroorzaakte.
- **Voorgestelde fix:** Gebruik `(o / ETA_S) * WEAR` op regel 110, lees `lim` uit `LIME` in HA i.p.v. hardcoded `5.0`, en boek een kleine standby (~12 W/u of modus-afhankelijk) continu af in `ledger()` zonder `+0.5` buffer.

### LOW-4: `accu_handmatig != 'auto'` is `True` bij `unavailable`/`unknown` *(nieuw)*
- **Waar:** `review/ha-package-accu_sturing.yaml.kopie:158`
- **Faalscenario:** `states('input_select.accu_handmatig') != 'auto'` evalueert als `True` wanneer de helper tijdens opstarten of na een fout `unavailable`/`unknown` is. Als `input_boolean.accu_sturing` op `off` staat maar `accu_handmatig` `unknown` is, beschouwt `accu_sturing_uitvoeren` de sturing als `aan=True`.
- **Voorgestelde fix:** Vervang door `states('input_select.accu_handmatig') in ['laden', 'vasthouden', 'zelfverbruik']`.

### LOW-5: Actuatiebewaking breekt bij `charging_limit < 100%` *(nieuw)*
- **Waar:** `service.py:456-457`
- **Faalscenario:** Als de gebruiker ooit `number.anker_solix_..._charging_limit` op bv. `80%` zet, begint de BMS-taper rond `75–79%`. Zowel `no_power` (`soc < 90`) als `no_soc` (`s['laden_soc'] < 90`) checken een harde `90%`, waardoor een valse `Actuatiefout` ontstaat en de accu 15 min gaat ontladen.
- **Voorgestelde fix:** Vervang `90` en `98` door `chg - 10` en `chg - 2`.

---

## 6. Waar ik het oneens ben met eerdere reviews

1. **Standby-verlies leeg (`r3-econ` §6: "5,6 W" vs werkelijk 9,5 W; en "20 W in alle strategieën"):**
   `r3-econ` berekende `5→3% in ~25 uur (~5,6 W)` voor `14–15 dec` in zelfverbruik. In `decisions-2026-12-14.jsonl` daalde de SoC echter van `5%` (`05:43`) → `4%` (`13:05`) → `3%` (`20:23`): dat is **14,67 uur**, oftewel **9,5 W**, waarna de batterij 16 uur op de 3%-bodem bleef hangen tot de zon op `15-12 12:47` iets bijlaadde. Ook is het oneerlijk om in de backtest `20 W` continu af te trekken bij *Zelfverbruik* (die in de winter vrijwel continu leeg in `self_consumption` staat). In mijn modus-afhankelijke run zakt het voordeel van `LP Uit` t.o.v. Zelfverbruik daardoor van +€76,6 naar **+€69,2/jr**, terwijl het nadeel van `Slim` toeneemt tot **-€9,8/jr**.

2. **Nachtbuffer voor airco overdag (`r3-econ` §2, §3 en §10: "100% houden"):**
   `r3-econ` §3 testte "+3 kWh airco" maar liet `load_model` die extra last *"gewoon meeleren"*, wat precies het doel van de nachtbuffer (*onverwachte, handmatige* airco) tenietdoet. Maar ook in mijn eigen test met **echt onvoorspelbare** +3 kWh/dag overdag (09–21u) blijft `Slim` 100% verliesgevend (**-€8,7/jr** t.o.v. `LP Uit`), omdat de netprijs overdag vrijwel altijd onder de rondgepompte nachtprijs + 15–20% verlies + slijtage ligt. Daarnaast adviseert `r3-econ` §10 om `100%` aan te houden ("bespaart in de winter bijna niets"), terwijl mijn backtest laat zien dat `60–75%` het verlies van `Slim` bijna halveert (-€7,6 → -€4,1 à -€5,6/jr) én nog ~1,7–2,6 kWh ruimte laat voor onverwachte middagzon.

3. **Oorzaak tragere laadsnelheid (`r3-LP` R3-LP-2 & fix in `bb1ca61bf4`):**
   `r3-LP-2` constateerde `28%/u` i.p.v. `30,3%/u` en schreef dat toe aan laadvermogen (`laad_factor = 0,94`). De HA-energiemeter toont echter dat de accu op `16-12 05:00–07:00` **2,223 kWh/u AC** trok (97,7% van het setpoint ~2275 W), terwijl de SoC maar **27,5%/u** (1,925 kWh DC) steeg. Het gat zit dus niet in het AC-vermogen maar in een lager laadrendement (`etac ≈ 0,87–0,88` i.p.v. `0,922`). De gekozen fix `par.cw *= 0,94` trekt bovendien het gecommandeerde vermogen omlaag naar `2150 W` (MEDIUM-1).

4. **Werkelijk rendement 0,85 (`r3-econ` aanname & `STATUS`):**
   Zowel de cyclus van 13–14 dec (75,3% incl. 15u rust; ~81,3% actief) als de metingen op 16 dec (`etac ≈ 0,87–0,88`, `etad ≈ 0,80`) wijzen op een werkelijk rendement van **~80%**, geen 85%. Dat verandert de conclusie voor `LP Uit` weinig (+€68/jr), maar **verdubbelt de kosten van `Slim`** van ~€7,6 naar **~€14,9/jr** (winteropbrengst wordt negatief: -€1,5/jr).

5. **Claim over `bb1ca61bf4` ("uurgrens opgelost" en "logboek vandaag 0 afwijkingen"):**
   Zoals aangetoond in MEDIUM-2 is de uurgrens-fix (`planner_core.py:134`) in productie onbereikbaar doordat `service.py:326` `frac[0] >= 0,1` afdwingt. Bovendien meldde `replay_log.py log/decisions-2026-12-16.jsonl` inderdaad 0 afwijkingen, maar controleerde hij door de versiefilter maar **1** volledig record (`bb1ca61bf4` draaide pas vanaf 09:29; de overige 53 records werden overgeslagen).

---

## 7. Gebruikte commando's (alleen op kopie `/tmp/gemini-accu`)

```bash
# 0. Kopie maken (productie alleen-lezen)
sudo cp -r /root/accu-planner /tmp/gemini-accu && sudo chown -R "$USER:$USER" /tmp/gemini-accu

# 1. Testsuite draaien (157 tests, 17,8s, OK)
cd /tmp/gemini-accu && python3 -m unittest discover -s tests

# 2. Logboek replay controleren (1 volledig record op bb1ca61bf4, 53 eerdere overgeslagen)
cd /tmp/gemini-accu && python3 replay_log.py log/decisions-2026-12-16.jsonl

# 3. Onafhankelijke backtest over 32 scenario's (history.json + gti_cols.json, 290s)
cd /tmp/gemini-accu && python3 -B gemini_bt.py

# 4. Reproductie bugs op echte snapshots uit decisions-2026-12-16.jsonl:
#    - MEDIUM-1 (laad_factor=0.94 -> 2150 W op 05:00 snapshot)
#    - MEDIUM-2 (frac0=0.1 -> vasthouden op 02:57 snapshot i.p.v. doorladen)
#    - LOW-1 (r-0.01 + frac0=0.1 -> vermogen zakt 2250 -> 2200 -> 2150 -> 1950 W op 06:42-06:59)
python3 -B -c "
import json, sys; sys.path.insert(0, '/tmp/gemini-accu')
from planner_core import solve_snapshot, decide
recs = [json.loads(l) for l in open('/tmp/gemini-accu/log/decisions-2026-12-16.jsonl')]
for hhmm, lf, in_l in [('02:57', 1.0, True), ('05:00', 0.94, True)]:
    r = [x for x in recs if x['t'][11:16] == hhmm and x.get('volledig')][0]
    sn = json.loads(json.dumps(r['volledig']['snapshot'])); sn['par']['cw'] *= lf
    sol = solve_snapshot(sn); di = r['volledig']['decide_in']
    print(hhmm, 'lf=', lf, decide(sol, di['frac0'], di['surplus_fc_kwh'], di['surplus_meas_w'], di['soc'], di['lim'], cw_w=di['cw_w'], room_kwh=di['room_kwh'], in_laden=in_l))
"
```
*(HA-statistieken voor 11–16 dec zijn uitsluitend read-only opgevraagd via `ha_get_history` / `ha_get_state`.)*
