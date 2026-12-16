# Review ronde 3: LP-wiskunde (LP + beslislaag + nachtbuffer)

Datum: 16-12-2026. Gereviewde versies: 06270daa3e (LP/tie-break), 837db69c95 (nachtbuffer) en live 9247fb1525 (crashfix service.py:387-388).
Alles is op kopieën gedraaid (scratchpad); in productie en HA is niets gewijzigd.

**Conclusie:** in de LP en de beslislaag zelf zijn er geen HIGH/MEDIUM meer. Er is één MEDIUM op het raakvlak met ops (R3-LP-1): een crash valt stil terug op Zelfverbruik. Door de nachtbuffer kost dat nu echt iets: in de nacht van 16-12 werd de buffer daardoor niet vol.

## Wat ik heb nagerekend (alles klopt)

- **Tests.** 95 groen op 06270daa3e, 111 op 837db69c95 en 113 op 9247fb1525.
- **Opslagbalans met standby·frac** (planner_core.py:37/41). Ik heb `s_t = (1-σ·frac_t)·s_(t-1) + ηc·a - o/ηd` en de netbalans nagerekend op 52 echte snapshots. De grootste afwijking is 1,1e-16.
- **Schaduwprijs.** `waarde = -eqlin.marginals` (planner_core.py:64) is gelijk aan de eindige differentie:
  - voor t=0 via s0: afwijking ≤ 3,9e-13 over 15 snapshots;
  - voor t>0 via een injectie in de balans: afwijking ≤ 4,4e-13 over 10 punten.
- **o_eff en de probe.** `o_eff = min(o0_max, ηd·(1-σ·f0)·s0)` is precies de fysieke grens. De probe `e1` is hetzelfde met frac0=1. `per_kwh ≥ 0` geldt per constructie (z1 is b1 met extra eisen).
- **Tegenfeiten.** `alt_ontladen` (a0_fix=0) en `alt_laden` (o0_fix=0) modelleren zelfverbruik en laden zonder dat er tegelijk geladen en ontladen wordt. Uitzondering: R3-LP-5.
- **Eindwaarde lam.** De eenheid klopt: € per opgeslagen kWh, `0,5·(ηd·q75 - wear)`.
- **Export-gating.**
  - `o ≤ max(net·frac, 0)`: de accu exporteert nooit.
  - De klem `pe ≤ pa` (service) houdt de LP begrensd.
  - Bij negatieve prijzen kan de LP geen energie 'verbranden' in zon-uren, want daar is o ≤ 0.
- **Replay.**
  - De records van 15-12 (huidige code) wijken 0 keer af.
  - De 24 afwijkingen op 13/14-12 komen allemaal uit de oude code (van vóór standby·frac). Dat is verwacht. replay_log filtert niet op `v`; dat staat al als open punt in de STATUS.
- **Rekentijd.** Een LP-oplossing kost mediaan 4 ms.

## Tie-break: flappert hij? Trekt hij 's nachts goedkope uren leeg?

Ik heb een gesloten-lussimulatie gedraaid met de minuutstap, de echte meterlast, een profielvoorspelling, de dwell, decide, tie_break en de hysteresevlag. Testdag: 12-01-2026, start op 3,3 kWh.

**Flapperen: nee.**

| Variant | Wissels per dag |
|---|---|
| Huidig (marge 0,02 + hysterese 0,01) | 2 |
| Zonder hysterese | 4 |

Live op 16-12 ook geen geflapper.

**'s Nachts leegtrekken: ja, maar zo is het ontworpen.** De tie-break vuurde van 00:00 tot 04:39 en van 07:00 tot 08:16, bij per_kwh 0,014–0,030. Hij leverde 2,88 kWh tegen €0,215–0,223, terwijl de ochtend €0,248 kostte en de avond €0,254–0,263. Tussen 03:00 en 04:39 vuurde hij alleen nog dankzij de hysterese (per 0,028–0,030).

Economisch is dat neutraal:

| Variant | Kosten | Restlading | Toelichting |
|---|---|---|---|
| A: huidig | €3,669 | 0 | |
| B: geen tie-break | €3,874 | 1,0 kWh (≈ €0,20 waard) | per saldo ≈ gelijk aan A |
| C: geen hysterese | €3,660 | | 1 ct goedkoper, 2 wissels meer |

Dit past bij de econ-backtest (+€3,4/jaar). Geen bevinding, behalve R3-LP-3.

## Nachtbuffer (min_at)

**Basis-solve nooit onoplosbaar.**
- planner_core.py:49-53: `lb = min(kwh, r - 0,01, 0,995·cap)`, waarbij r het maximale-laadtraject is (cw·frac, standby, cap_b).
- full_at en min_at zijn allebei ondergrenzen die dat traject haalt. Met een buffer erbij is de solve dus oplosbaar zodra full_at alleen oplosbaar is.
- Geverifieerd op alle snapshots van 16-12.
- Kalibratie samen met de buffer geeft geen nieuw onoplosbaar pad.

**Welke solves kunnen onder min_at onoplosbaar worden:**
- **z (alt_ontladen, :88) en z1 (probe, :97): ja.** Ze verbieden laden in uur 0, en daar houdt de klem geen rekening mee.
  - 16-12 om 02:00, 03:00, 03:03 en 04:00–06:56: beide onoplosbaar. Het plan was toen 'laden', dus zonder gevolg.
  - Om 03:14 en vanaf 04:15: z oplosbaar en z1 niet. Dat was de crashtoestand; 9247fb1525 vangt hem nu correct af.
- **b1 en vrij (buffer_kosten): nee.** Ze hebben hun eigen klem, of geen eis.
- **alt_laden (:100): niet door min_at.** Meer laden helpt een ondergrens alleen maar. Hij is wel al langer onoplosbaar bij een volle accu; zie R3-LP-5.

**Is 'probe onoplosbaar → per_kwh None → tie-break vuurt niet' semantisch juist? Ja.** Onoplosbaar betekent: een vol uur ontladen zonder bij te laden maakt het haalbare bufferdoel onhaalbaar. Onder een harde eis zijn de kosten dan oneindig, dus niet vuren is goed. Drie kanttekeningen:
1. De probe rekent met een heel uur, terwijl er vaak maar een deel van het uur over is. Hij is dus strenger dan nodig, maar kan alleen naar 'vasthouden' doorslaan. De gemiste winst is hooguit ~0,02–0,03 €/kWh × e1, dus centen.
2. 'Repareer' dit niet door de klem rekening te laten houden met a0_fix/o0_min. Dan zakt het doel stil in het tegenfeit, lijkt ontladen goedkoop, en kan de tie-break de buffer leegtrekken.
3. None betekent nu drie verschillende dingen (zie R3-LP-7).

Is de buffer al vol en de probe wel oplosbaar, dan bevat per_kwh de kosten van het herladen. Voorbeeld: 02:57 per = 0,093, dus geen vuren. test_nachtbuffer dekt dat al.

**Schaduwprijs onder de eis.**
- Ongeklemd (02:16–06:00): waarde0 is precies gelijk aan de eindige differentie: 0,3097 / 0,3223 / 0,3255 / 0,3272. Dat zijn de marginale laadkosten van het duurste geplande laaduur, gedeeld door ηc en verdisconteerd voor standby. Controle: 0,302/0,922·0,995³ = 0,3226.
- Geklemd (06:15–06:56, doel onhaalbaar): de lb schuift mee met s0, en dan klopt het niet meer (R3-LP-4).

**Live nacht 15→16-12.**
- Slim actief vanaf 21:00 (zon 1,0–1,5 < 4 kWh).
- Geladen in de goedkoopste uren:

  | Uur | Prijs |
  |---|---|
  | 02:00 | 0,286 |
  | 03:00 | 0,270 |
  | 04:00 | 0,274 |
  | 05:00 | 0,281 |
  | 06:00 | 0,302 |

- buffer_kosten liep van 0,16 naar 0,01.
- Eindstand om 07:00: 97% (doel 99,5%). Oorzaak: R3-LP-1.

## Bevindingen

### R3-LP-1: MEDIUM (raakvlak ops; relevant geworden door de nachtbuffer). Een crash valt stil terug op Zelfverbruik

**Waar:** service.py:557 (cycle) / :598, en de volgorde van de stappen in build_plan (:376-397).

**Wat er misgaat:**
- Een exceptie in de uitlegtekst (:388, vóór de crashfix) blokkeerde ook de beslissing. tie_break (:396) en de POST komen pas daarna.
- Er komt alleen een fout-record; er gaat geen melding uit.
- HA valt na 5 minuten terug op Zelfverbruik, en dat betekent: niet van het net laden.

**Faalscenario 16-12:**
- 4 mislukte cycli om 03:xx en 46 om 04:xx; maar 15 cycli in dat uur slaagden.
- In het uur 04:00 ging de SoC maar van 37 naar 42%, in plaats van ≈ +28%. Ongeveer 1,6 kWh is niet geladen tegen €0,274.
- Dat werd ingehaald om 05/06 uur tegen 0,281/0,302, en toch eindigde de buffer op 97% in plaats van 100%.
- De exit na 30 opeenvolgende fouten (:598) greep niet in, omdat er tussendoor cycli slaagden.

**Voorgestelde fix:**
- Eerst beslissen (decide → tie_break), daarna pas de uitleg, en die in try/except met een attribuut `uitleg_fout`. Uitlegcode mag een beslissing nooit meer tegenhouden.
- Fouten tellen in een glijdend venster, bijvoorbeeld ≥ 5 in 15 min. Dan `persistent_notification` 'accu_planner_fout' met de laatste regel van de exceptie; opruimen na 30 min zonder fouten.
- Test: een planner_core die op bepaalde minuten een exceptie gooit. Verwacht: wel een plan, en wel een melding.
- Niet gecontroleerd: of HA zelf meldt bij een verouderd plan.

### R3-LP-2: LOW. Laadsnelheid in het model ~8% optimistisch

**Waar:** de bufferklem in planner_core.py:52 en `ub[0:m]` (:43).

**De getallen:**
- Model: ηc·cw = 0,922·2,3 = 2,12 kWh/u = 30,3 %SoC/u.
- Gemeten 16-12: 05:00–06:00 +28%/u, 06:00–06:56 27,9%/u.
- Ongeveer 2% van het verschil komt doordat decide afrondt op 50 W (:126): bij a0 = 2,293 kWh commandeert hij 2250 W in plaats van 2300 W. De rest zit in rendement of werkelijk vermogen.

**Gevolg:** legt het plan de laatste nodige lading in het laatste uur, dan mist het doel ~0,17 kWh per vol laaduur. Anders verschuift het tekort naar het volgende goedkoopste uur (centen).

**Fix:**
- `par.cw` gelijkzetten aan het commandeerbare vermogen (cw // 50 * 50).
- Een effectieve laadsnelheid gebruiken die gemeten is uit de SoC-helling of BATCH.
- Of het doel richten op het einde van het uur 05:00, met bijladen erna.

Dit is één nacht, met de crash als storende factor. Na een paar nachten opnieuw meten.

### R3-LP-3: LOW. De hysteresevlag veroudert niet

**Waar:** service.py:397.

**Wat er misgaat:** de vlag blijft waar zolang de stand 'zelfverbruik' is zonder toets. Dat kan uren of een hele dag zijn, zoals een dag lang 'Accu leeg'.

**Scenario (sim 12-01):** de tie-break vuurt tot 08:16, en de drempel staat daarna de hele dag op 0,03. Bij de eerste toets 's avonds geldt dus 0,03 in plaats van 0,02. Het effect is ≤ 1 ct/kWh drempelverschil; de hysterese kost ~1 ct per nacht (A/C).

**Fix:** `s['tb_t'] = now` bij vuren, en de vlag alleen vasthouden als `now - tb_t < 1800`.

### R3-LP-4: LOW. 'waarde_bewaren' te hoog als de buffer geklemd is

**Waar:** service.py:381 (en de tekst op :388).

**Wat er misgaat:** in het geklemde regime (06:15–06:56 op 16-12) toont de service 0,327 €/kWh, terwijl de echte afgeleide naar s0 0,262 is (+0,065). Onder een bindende buffer betekent 'bewaren' bovendien 'uitgespaarde laadkosten voor de buffer', niet 'toekomstige gebruikswaarde'.

**Fix:** als `lb < kwh`, toon de waarde uit het vrije plan of zet er '(nachtbuffer)' bij. Alleen weergave; decide en tie_break gebruiken waarde niet.

### R3-LP-5: LOW (bestond al). alt_laden onoplosbaar bij een volle accu

**Waar:** planner_core.py:100.

**Wat er misgaat:** `a0_min = a0_max = cw·f0` met o0=0 loopt over de capaciteit zodra `(1-σ·f0)·s0 + ηc·cw·f0 > cap_b`. Bij een vol uur is dat al bij SoC > ~68%. Dan wordt `kosten_alt_laden` None; gezien op 16-12 07:00–07:23.

**Fix:** `a0_min = min(a0_max, (cap_b - (1-σ·f0)·s0)/ηc)`.

### R3-LP-6: LOW. Wisselen op de uurgrens kost minuten laden

**Waar:** de wisselwerking tussen planner_core.decide en de 5-minuten-dwell.

**Scenario 16-12:**
- Om 02:57 was het deel voor uur 2 klaar, en uur 3 is goedkoper. Het plan zei dus a0=0: stand laden → vasthouden.
- Om 03:00 zei het plan 'laden 2300 W', maar de dwell hield 'vasthouden' vast tot 03:03.
- Daardoor is ~0,1 kWh niet geladen tegen 0,270; dat werd later tegen ≥ 0,281 ingehaald.

**Fix:** blijf in decide op 'laden' (300 W) als `in_laden`, `sol['a'][1] > 0` en er minder dan 5 minuten van het uur over is.

### R3-LP-7: LOW (observeerbaarheid). per_kwh None betekent drie dingen

**Waar:** planner_core.py:94-98 en de tb-trace (:150 e.v.).

**Wat er misgaat:** None kan betekenen:
- er is niets om te leveren (e1 ≤ 0,02);
- de probe is onoplosbaar (buffer of kalibratie);
- b1 is None.

Na de crashfix laat de uitleg de per-kWh-maat stil weg, zodat het logboek die gevallen niet meer uit elkaar houdt.

**Fix:** `sol['probe_status']` ∈ {ok, te_weinig, onhaalbaar_eis, solverfout} in solve_snapshot, en die meenemen in de tb-trace.

## Gevolgen van cycli 6000 → 10000 (wear €0,034 → €0,020 per opgeslagen kWh)

Geen bevinding verandert van ernst.

- **Nacht 14-12 opnieuw afgespeeld met 10000:** de LP had om 04:00–05:00 geladen (€0,318–0,320) voor 09:00 (€0,427). Break-even 0,318/0,85 + 0,022 + 0,01 = 0,406 < 0,427. Met 6000 was het nét niet rendabel na standbyverlies. De STATUS-waarneming 'niet geladen 14→15' geldt dus niet meer onder 10000.
- **Nacht 12-01:** blijft hetzelfde (break-even 0,285 > 0,263).
- **lam:** 0,156 → 0,163.
- **Tie-break:** de drempel 0,02 is nu ongeveer gelijk aan de wear per geleverde kWh (0,022). per_kwh is nauwelijks gevoelig voor wear, want wear wordt in beide takken betaald. Wel zijn er meer laad- en vasthoudmomenten, dus vaker een toets.
