# Review ronde 3 — econ (2026-12-16)

## Werkwijze
- Alles op een kopie in de scratchpad: `/tmp/claude-0/s/147429818656/scratchpad/r3-econ/` (sha1 van planner_core gecontroleerd tegen productie). Productie en HA zijn niet aangeraakt; HA alleen gelezen (prijsstatistieken). Dit bestand is de enige schrijfactie in /root/accu-planner.
- Causale replay met de echte `planner_core.py` (solve/decide/tie_break). De wachtwinst-probe is in 300 van 300 steekproeven identiek aan `solve_snapshot`. De logica van `build_plan` is nagebouwd: horizon tot morgen vanaf 14:00, mediaanprofiel van 21 dagen, PV-voorspelling k·GTI·r14 plus de ratio van vandaag, lam, tb_actief-hysterese en mksnap-afronding.
- Periode: dezelfde 337 dagen als in ronde 1, 30-12-2025 t/m 10-12-2026 (8.088 uur). **€/jaar = per kalendermaand opgeschaald (mw)**, want december heeft maar 12 dagen data en mei 22.
- K = aantal beslissingen per uur. K=6 betekent elke 10 minuten.
- Nachtbuffer- en gevoeligheidsruns: 12 parallelle stukken met 72 uur opwarmen en zonder kalibratie. Controle: het vrije plan geeft gechunkt €296,45 en doorlopend €296,33, dus de chunkfout is €0,12.
- Fysica: η 0,85; laden 2,3 kW, ontladen 2,4 kW; gemeten **constante standby van 20 W** (zit in álle strategieën, ongeveer −€39 per 337 dagen, het niveau ligt daardoor lager dan in ronde 1); export tegen de marktprijs m, tenzij anders vermeld. Slijtage = 1340/(cycli·6,65).
- **Rekenbasis: cycli 10000** (`input_number.accu_cycli` staat sinds 15-12 07:25 op 10000). 6000 staat erbij ter vergelijking.

## Oordeel: 1× MEDIUM, verder LOW

**MEDIUM-1 — De stand 'Vol' van de nachtbuffer vervalt nooit vanzelf. Vergeten = tot ~€260/jr.**
`input_select.accu_nachtbuffer` (Uit/Slim/Vol) heeft geen reset: niet in `accu_sturing.yaml` en niet in `service.py` (NB_MODI). Wat 'Vol' elke dag kost t.o.v. het vrije plan:

| Periode | Kosten |
|---|---|
| Hele jaar | −€259,8 |
| Winter (nov–feb) | −€9,3 (€0,08/dag) |
| Voor- en najaar | −€96,2 (€0,79/dag) |
| Zomer (mei–aug) | −€154,4 (€1,26/dag) |

Oplossing: maak 'Vol' eenmalig ("Vol voor morgen"). Na het doel van 07:00 gaat de stand vanzelf terug naar Slim, bijvoorbeeld via een HA-automation om 07:05.

**LOW**
- **L1 — Standaard Slim met 4 kWh is goed.** Van alle varianten is dit de goedkoopste nachtbuffer: −€9,7/jr t.o.v. het vrije plan (−€12,7 bij 6000 cycli). Niet vervangen door een regel op basis van zonoverschot (−€30 tot −€38) of door vaste 50/75/100% (−€97/−€179/−€260). Zie §2.
- **L2 — `buffer_kosten` op het dashboard is ongeveer 2× te hoog.** De LP geeft €0,16 per nacht, maar daarin zitten de planningsmarge (~€0,06, geen echt geld) en het proportionele standbymodel (~€0,06). Realistisch is €0,04–0,10; het gemiddelde in de backtest is €0,077 per buffernacht (9,74/127). Advies: toon het bedrag zonder marge (marge=0 in de tegenfeit-solve), of label het "incl. veiligheidsmarge".
- **L3 — 6000 vs 10000 cycli.** Effect op de beslissingen ≤ €1,6/jr. De getoonde besparing verschuift €22,6/jr, maar dat is alleen boekhouding. 10000 aanhouden (§4).
- **L4 — Frank-terugleverformule 1,21·(m−0,0105).** Het effect op beslissingen is +€0,06/jr: **niet in de planner implementeren**. In de KPI-boekhouding zou het de getoonde besparing met +€4,7/jr verschuiven; optioneel (§5). De formule is een aanname uit STATUS en niet door mij geverifieerd.
- **L5 — Standbymodel.** Als de werkelijke standby constant is, levert LP-standby 0 €4,8/jr op. De twee metingen kunnen constant en proportioneel echter niet onderscheiden, dus eerst meten (§6).
- **L6 — Tie-break.** 0,02+0,01 houden (§1).

## 1. Backtest huidige code: zelfverbruik vs planner (doorlopend, K=6)

| Cycli 10000 | €/jr (mw) | 337 d | Cycli/jr | Standwissels/jr | Moduswissels/jr |
|---|---|---|---|---|---|
| Zelfverbruik | 221,2 | 214,8 | 186 | 0 | 0 |
| Planner zonder tie-break | 296,0 | 274,2 | 239 | 2.355 | 2.126 |
| **Planner 0,02+0,01 (live)** | **296,3** | 274,8 | 246 | **1.908** | **1.666** |
| Planner 0,01+0,005 | 297,6 | 275,9 | 243 | 2.048 | 1.821 |

| Cycli 6000 | €/jr (mw) | 337 d | Standwissels/jr | Moduswissels/jr |
|---|---|---|---|---|
| Zelfverbruik | 204,5 | 198,8 | – | – |
| Planner zonder tie-break | 273,8 | 253,4 | 2.284 | 2.102 |
| Planner 0,02+0,01 | 273,7 | 253,6 | 1.815 | 1.618 |
| Planner 0,01+0,005 | 275,0 | 254,8 | 1.989 | 1.793 |

- De planner verdient ~€75/jr meer dan zelfverbruik: winter +€32,7, zomer +€19,8, rest +€22,9.
- De tie-breakvarianten liggen binnen €1,6/jr van elkaar; dat is ruis voor deze backtest.
- 0,02+0,01 geeft 19% minder standwissels en 22% minder moduswissels dan geen tie-break. **Advies: 0,02+0,01 houden.**
- In de 337 dagen is de tie-break 2.280 keer gevuurd bij 6.787 toetsen.
- K=12 heb ik niet over het hele jaar herhaald (budget). Een controle van 30 winterdagen gaf €0,23 verschil met K=6.
- Ronde 1 (oude code, zonder standby) is niet 1-op-1 vergelijkbaar. Mijn zelfverbruik zonder standby is €237,8 per 337 dagen, gelijk aan de replay van ronde 1 (€237,7).

## 2. Nachtbuffer t.o.v. de ECHTE planner (gechunkt, cycli 10000, K=6, tie-break 0,02+0,01)

Δ = verschil met het vrije plan (€296,5/jr). "Buffernachten" telt de dagen waarop de ondergrens actief was.

| Variant | €/jr | Δ jaar | Δ winter (nov–feb) | Δ zomer (mei–aug) | Δ overig | Cycli/jr (winter) | Netlading kWh/jr | Buffernachten |
|---|---|---|---|---|---|---|---|---|
| **Slim, zonproductie ≥ 4 kWh → overslaan (live)** | 286,7 | **−9,7** | −5,4 | −1,9 | −2,5 | 307 (98) | 1.033 | 127 |
| Slim, verwacht overschot ≥ 50% cap | 258,0 | −38,5 | −8,1 | −15,6 | −14,8 | 314 (104) | 1.192 | 207 |
| Slim-continu (vol − verwacht overschot) | 266,4 | −30,1 | −7,6 | −12,2 | −10,3 | 314 (103) | 1.160 | 255 |
| 50% om 07:00 | 199,2 | −97,2 | −4,4 | −63,1 | −29,7 | 242 (72) | 977 | 337 |
| 75% om 07:00 | 117,2 | −179,2 | −7,4 | −109,6 | −62,3 | 239 (88) | 1.300 | 337 |
| Vol om 07:00 | 36,6 | −259,8 | −9,3 | −154,4 | −96,2 | 241 (103) | 1.671 | 337 |
| (Zelfverbruik, ter referentie) | 221,2 | −75,3 | −32,7 | −19,8 | −22,9 | 186 (6) | 0 | – |

Bij 6000 cycli kost Slim −€12,7/jr (winter −6,7, zomer −2,1, overig −3,9).

**Waarom niet altijd vol?** In de winter is vol bijna gratis: −€9,3 per winter, en 50% scheelt daar maar €4,9. De kosten zitten in voorjaar, najaar en zomer: een volle accu om 07:00 laat geen ruimte voor de zon, en die zon gaat dan voor ~€0,10 het net op. Slim met 4 kWh is in de praktijk "alleen winter en grijze dagen": 98 van de 127 buffernachten vallen in nov–feb.

**Zondrempel-advies: 4 kWh productieverwachting houden.**
- Regels op basis van het verwachte opgeslagen overschot zijn duurder. Ze bufferen ook op lentedagen met matige zon, en dan verdringt geladen netstroom de zon: verlies ~€0,22 per kWh.
- Ik heb geen andere 4 kWh-waarden getest. Een hogere drempel betekent meer buffernachten in voor- en najaar, dus hogere kosten.

**"Accu wordt in de winter beter benut".** Dat klopt in cycli: in nov–feb 42 → 98. In geld kosten die extra wintercycli juist ~€5 per winter. De prijsspreiding in de winter is na 15% verlies en slijtage ongeveer break-even. De buffer is dus een comfortpremie van ~€10/jr, geen verdienmodel. Met Slim verdient de accu nog steeds €65/jr meer dan zelfverbruik.

## 3. Gevoeligheid: airco +3 kWh/dag

Opzet: elke dag 3 willekeurige uren van 1 kWh tussen 09:00 en 21:00; het verbruiksprofiel leert dit gewoon mee.

| | Vrij plan | Slim | Vol |
|---|---|---|---|
| €/jr | 294,7 | – | – |
| Δ t.o.v. vrij plan | – | −9,7 (winter −6,1) | −255,5 (winter −9,8) |

**De conclusie slaat niet om.** Onvoorspelbaar dagverbruik maakt de buffer niet rendabel: de planner vangt winstgevende nachten al zelf.

## 4. Cycli 6000 vs 10000

| Plan \ werkelijkheid | 6000 | 10000 |
|---|---|---|
| Plan met 6000 | 273,9 | 294,8 |
| Plan met 10000 | 274,6 | 296,5 |

- Beslissingseffect ≤ €1,6/jr. Plannen met 10000 is in beide kolommen gelijk of iets beter; dat is ruis.
- De diagonaal (€22,6/jr) is puur afschrijvingsboekhouding.
- Economisch argument (aanname): bij 245–310 cycli/jr duren 6000 cycli 19–24 jaar. Dat is langer dan de verwachte kalenderlevensduur (~15 jaar, niet geverifieerd). De cyclusteller is dan niet bindend, en de marginale slijtage ligt onder 1340/(6000·6,65) = €0,034. Daarom is 10000 (€0,020/kWh) een verdedigbare planwaarde.
- Per nacht: zie §7.

## 5. Frank-terugleverprijs 1,21·(m−0,0105)

| Plan \ werkelijke exportprijs | m | Frank |
|---|---|---|
| Plan met m (nu) | 296,5 | 301,1 |
| Plan met Frank | – | 301,2 |

- Beslissingseffect: **+€0,06/jr** → niet implementeren in de planner.
- Onder het Frank-tarief is de besparing t.o.v. "geen accu" €4,7/jr hoger. Dat komt doordat de formule bij m < €0,06 lager uitkomt dan m, zodat vermeden zomerexport meer waard wordt.
- Alleen relevant voor de KPI-weergave.
- De formule is een aanname (STATUS) en niet geverifieerd tegen de Frank-voorwaarden voor 2027.

## 6. Standby: constant 20 W vs proportioneel 0,005/u

| LP-standby | Vrij plan | Slim | Buffer-Δ |
|---|---|---|---|
| 0,005 proportioneel (nu) | 296,5 | 286,7 | −9,7 |
| 0 (= constant model; constante verliezen beïnvloeden de beslissing niet) | 301,2 | 292,4 | −8,8 |

- **+€4,8/jr (winter +€3,4), maar alleen als de werkelijkheid constant is.**
- De twee metingen onderscheiden het niet:
  - 13-12: 18,7 W tijdens 'vasthouden' bij ~57% SoC. Daar is 0,005 op gefit; proportioneel geeft daar ook 18,2 W.
  - 14-15 dec: 5→3% in ~25 uur (~5,6 W) in zelfverbruik bij een lege accu.
- Hypothese: de standby hangt af van de modus, niet van de laadstand (vasthouden ~19 W, zelfverbruik in rust ~6 W). In dat geval is het huidige model een redelijke proxy.
- Advies: niets wijzigen. Meet eerst 'vasthouden' bij ~90% en bij ~30% SoC, elk 4–6 uur.

## 7. Live beslissingen

**14→15 dec: "niet laden" klopt.** Gerekend op het laatste volledige record (23:46) met de live LP.

| Cycli | Marge | Vrij plan laadt | Gedwongen vol om 07:00 kost |
|---|---|---|---|
| 6000 | 0,01 | 0 kWh | €0,263 |
| 6000 | 0 | 0 kWh | €0,204 |
| 10000 | 0,01 | 0 kWh | €0,177 |
| 10000 | 0 | 0 kWh | €0,118 |

Break-even in het beste uur (€0,369), bij laden tegen €0,286:

| | Laadkosten per geleverde kWh | Resultaat |
|---|---|---|
| 6000 cycli | 0,286/0,85 + 0,036 + 0,01 = €0,383 | verlies |
| 10000 cycli | 0,337 + 0,022 + 0,01 = €0,369 | ±€0,0007/kWh, en dan in één uur |

Alleen met marge 0 én standby 0 laadt de LP 3,2 kWh, voor in totaal €0,014. Ook in dat optimistische geval gaat het om ~1 cent.

De eigen controle van de coördinator (€0,18 slijtage + marge) komt overeen met mijn €0,177.

**15→16 dec (eerste buffernacht).** Het vrije plan had 0 kWh geladen. Alle 7,25 kWh AC tegen €0,27–0,30 waren dus gedwongen.

| Rekenwijze | Cycli 10000 | Cycli 6000 |
|---|---|---|
| LP-meerkosten incl. marge | €0,161 (log: €0,159 ✓) | €0,247 |
| Zonder marge | €0,102 | €0,188 |
| Zonder marge en zonder proportionele standby | €0,038 | – |

Ter vergelijking: de backtest geeft gemiddeld €0,077 per buffernacht. Zie L2.

## 8. Kritiek op buffer_sim.py (coördinator)

1. **Basislijn is zelfverbruik, niet de planner.** T.o.v. de planner kost Vol €260/jr (niet €240) en Slim €9,7 (niet €5).
2. **Slim gebruikt de werkelijke dagproductie** (perfecte voorspelling) en telt de hele dag, terwijl het commentaar 07–19 zegt. Dat is optimistisch.
3. **`hold` blokkeert ontladen tussen 00:00 en 07:00 ook boven het doel.** De accu kan daardoor 's nachts geen PV-lading meer inzetten. Dit overschat vooral de zomerkosten van 50% en 75% (sim −105/−169 tegen planner-buffer −97/−179; de volgorde blijft gelijk).
4. **Laden alleen tussen 00:00 en 07:00.** Goedkopere uren rond 23:00 of de middagdip van de dag ervoor worden gemist.
5. **Geen standby.**
6. **De "jaar"-cijfers zijn 337 dagen**, met december 12 dagen en mei 22. Opgeschaald is dat ~8% meer.
7. **De seizoenscijfers zijn zonder slijtage**, het jaarcijfer met. Dat is gemengd.
8. **Het doel 50% = 50% van de bruikbare capaciteit**; HA bedoelt 50% SoC (3,15 kWh). Klein verschil.

De conclusie (Slim ≈ goedkoop, Vol duur door de zomer, airco verandert weinig) blijft staan.

## 9. Waarom 337 en niet 365 dagen?

- De uurprijsreeks (`..._all_in_2`, PT60M-entry) begint op 29-12-2025.
- Op 7-5 (35 uur) en 12-5 (152 uur) ontbreken prijzen; die dagen vallen af.
- Het venster eindigt op 10-12-2026, omdat de accu op 11-12 is geplaatst.
- **Oudere data is er wel.** De niet-gesuffixte entiteit `sensor.frank_energie_prices_current_electricity_price_all_in` (PT15M-entry) heeft statistieken vanaf 20-11-2025. Ik heb gecontroleerd dat die het gat in mei dekt.
- Daarmee is 11-12-2025 t/m 10-12-2026 (365 dagen) te reconstrueren. Let op: de uurwaarde `state` van de PT15M-sensor is de prijs van het laatste kwartier, niet het uurgemiddelde; dat wijkt ~1,8% af.
- Meter- en PV-data gaan terug tot 2024-10.
- Ik heb dit niet uitgevoerd. De opschaling per maand dekt het grootste deel van het effect af.

## 10. Advies standaard + toggles (HA-dashboard)

- `input_select.accu_nachtbuffer`: **standaard Slim**. Maak **Vol eenmalig**: om 07:05 terug naar Slim (MEDIUM-1). Uit blijft beschikbaar.
- `input_number.accu_nachtbuffer_zon`: **4 kWh houden.**
- `input_number.accu_nachtbuffer_pct`: **100 houden.** In de winter bespaart een lager doel bijna niets, en de airco wil je gedekt hebben.
- `input_number.accu_cycli`: 10000 is prima. Beslissingen veranderen ≤ €1,6/jr; alleen de getoonde besparing schuift €22/jr.
- Dashboardtekst: buffer-meerkosten zonder marge tonen (L2). Bij Vol in mei–sep een waarschuwing "Vol kost nu ~€1,25/dag".
- tuning.json: laten zoals het is (0,02/0,01).

## Aannames (expliciet)
- η 0,85 in plan én werkelijkheid.
- Aanschaf €1.340, 6,65 kWh bruikbaar, laden 2,3 kW, ontladen 2,4 kW.
- Werkelijke standby 20 W constant (behalve in §6).
- Export = m (behalve in §5); Frank-formule uit STATUS, niet geverifieerd.
- Kalenderlevensduur ~15 jaar (§4, niet geverifieerd).
- PV-voorspelling gereconstrueerd uit Open-Meteo historical forecast (≤ 6 uur vooruit) en previous-day run, × k × de ratio van de afgelopen dagen.
- Prijzen voor morgen bekend om 14:00.
- Eindvoorraad gewaardeerd tegen η_d × gemiddelde prijs − slijtage.
- Airco = 3×1 kWh op willekeurige uren tussen 09:00 en 21:00, elke dag.

## Bestanden (scratchpad, vluchtig)
- `/tmp/claude-0/s/147429818656/scratchpad/r3-econ/bt/bt_r3.py`: replay-harnas.
- `/tmp/claude-0/s/147429818656/scratchpad/r3-econ/bt/bt_chunk.py`: gechunkt en parallel.
- `/tmp/claude-0/s/147429818656/scratchpad/r3-econ/bt/agg.py`: optellen per scenario.
- `/tmp/claude-0/s/147429818656/scratchpad/r3-econ/bt/scen.json`: de scenario's.
- `/tmp/claude-0/s/147429818656/scratchpad/r3-econ/bt/res.jsonl`: resultaten per stuk.
- `/tmp/claude-0/s/147429818656/scratchpad/r3-econ/bt/b1.json`: de doorlopende runs uit §1.
- `/tmp/claude-0/s/147429818656/scratchpad/r3-econ/bt/planner_core_nb.py`: kopie met s_lb.
