# Reviewstatus accu-planner — invoer voor ronde 3 (bijgewerkt 2026-12-15 14:15)

> **URGENT (Antigravity review 2026-12-15 — zie `/root/accu-planner/review/ANTIGRAVITY-REVIEW-2026-12-15.md`):**
> - **LIVE CRASH-BUG (`service.py:387`):** op `837db69c95` (live sinds 07:55) crasht `cycle()` met `TypeError` zodra `alt_ontladen` gevuld is en `alt_ontladen_kwh` `None` is (gereproduceerd met `nacht_sim.py`: 6 crashes in één `Slim`/`Vol`-nacht, o.a. 03:11 en 05:12). Vannacht (15→16 dec) is de eerste echte `nachtbuffer`-lading!
> - **Vault13-UI ontbreekt:** `vault13-ui.js` (12 dec) heeft nog geen `Uit / Slim / Vol`-keuze of status/kosten voor `nachtbuffer` (live HA staat stilzwijgend op `Slim` 100%, extra kosten vannacht €0,161).
> - **Open uit ronde 3 QA (`test_r3_qa.py`):** 4 bevestigde defecten (kalibratie-taper valse actuatiefout `service.py:444`, `mismatch_notified` vóór `notify()` `service.py:458`, `tb_actief` overleeft lege accu `service.py:396`, 300 W zonoverschot-flapperen `planner_core.py:129`) + economische herberekening tegen LP-planner i.p.v. kale zelfverbruik + `kpi.py:110` slijtage (`o * WEAR` vs `o / ETA_S * WEAR`).
> - **Huidige stand:** live `CODE_VERSION 837db69c95`, `accu_cycli = 10000` (slijtage `€0,0202/kWh`), 111/111 `unittest`-tests groen.

Vorige baseline vóór nachtbuffer: CODE_VERSION 06270daa3e (2026-12-14 12:06), 95 tests.
Rapporten van ronde 1–2 stonden in /tmp en zijn verloren bij een powercycle; dit is de samenvatting.

## Opgelost na ronde 1 (LP/ops/QA/econ)
- Tie-break was absoluut €0.03 over rest-van-uur → ontlaadde 's nachts 13→14 dec (€0.18–0.20 verlies).
  Nu: per-kWh-maat met hysterese (`wacht_marge_kwh` 0.02, `wacht_hyst_kwh` 0.01), volledig-uur-probe (`o0_probe`),
  alleen bij reden REDEN_BEWAREN, a[0]≈0, niet tijdens kalibratie, soc > lim+1.
- Counterfactual `alt_ontladen` vast op zelfverbruik-actie (a0_fix=0), fysiek begrensd (o_eff); `alt_laden` met o0_fix=0.
- Standby geschaald met frac_t.
- tuning.json gevalideerd (schema, grenzen, NL-komma, onbekende sleutels → fout).
- state atomisch + fsync; klokstap terug niet als "jong"; NaN-veilige logs; foutrecord per mislukte cyclus;
  service importeerbaar zonder token; rijkere records (v, pid, tb-trace, guard, decide_ruw, ctx); REDEN_RESTJE;
  geforceerde-melding-tekst noemt echte modus.

## Opgelost na ronde 2
- `--dry-run` schreef naar HA (ops N1) → DRY-guards in notify/dismiss/rotate.
- Notificatie `accu_laadt_ongevraagd` (plan vasthouden maar accu laadt >300 W gedurende 5 min).
- QA M1–M5: 38 extra tests overgenomen (tie-break-lus, kalibratiepad, logfideliteit, economie, notificaties).

## Open / geaccepteerd risico (niet als nieuw rapporteren tenzij je het anders inschat)
- Standby gemeten ~19,8 W constant vs model 0,005/h proportioneel (impact €3–5/jr) — geaccepteerd.
- Push-meldingen naar telefoon: wacht op keuze gebruiker.
- Frank-terugleverprijs = 1.21·(m−0.0105) i.p.v. m: nog niet geïmplementeerd (econ moet adviseren).
- Slijtage-aanname 6000 cycli; FIX-tarieven per 2027-01-01 nog niet bijgewerkt.
- Modbus-uitvaldetectie; replay_log.py verbeteringen.

## Backtest-cijfers ronde 1 (econ, 337 dagen, oude code)
zelfverbruik +€232,5 · planner live (oude tie-break) +€271,8 · zonder tie-break +€275,2 ·
per-kWh-voorstel +€278,6 · perfecte voorspelling +€304.

## Live waarneming 14–15 dec
Accu sinds 14 dec 05:43 leeg (3–5%). Niet geladen 14→15 dec: goedkoopste uur €0,286, duurste daarna €0,369;
met eta 0,85, slijtage 1340/(6000·6,65)=€0,034/kWh en marge €0,01 is laden verlieslatend. Nieuwe tie-break heeft
dus nog nooit live gevuurd. Powercycle NAS 14 dec ~16:17; service herstartte zelf.

## Verwerkt 2026-12-16 09:06 (live d52c6a07d5, 117 tests)
- r3-ops M1 / r3-LP-1: crashmelding `accu_crash` bij ≥3 codefouten in 30 min (geen netwerkfouten), teller in crash.json naast state.json (overleeft systemd-herstart), bij herstel bijgewerkt i.p.v. gewist. HA-automation accu_planner_hersteld wist niet meer maar schrijft "stil van X tot Y" (rollback /root/homelab-api/ROLLBACK-accu_sturing.yaml-2026-12-16-hersteld).
- r3-ops M2: nachtbuffer() en uitlegblok in try/except → LAST['uitleg_fout']; beslissing gaat altijd door. Klem bewust NIET aangepast aan a0_fix/o0_min (r3-LP: anders kan tie-break de buffer leegtrekken).
- Open LOW: r3-LP-2..7, r3-ops L1..L5.
- 2026-12-16 ~09:30: r3-qa M1 (test_r3_qa.py overgenomen, 142 tests) + M2 (snapshot in foutrecord en bij 'geen oplossing'), L1 (vlag na succesvolle notify), L2 (tb_actief eindigt bij lege accu), L4 (+1e-6 afronding setpoint). Open LOW: r3-qa L3 (zonoverschot-hysterese), L5 (taper valse actuatiefout), L6 (replay_log), L7; r3-LP-2..7; r3-ops L1..L5.
- 2026-12-16 ~09:25: r3-econ MEDIUM-1 opgelost: Vol is eenmalig (vol_eenmalig(): na eerstvolgend 07:00 +5 min → Slim + melding). Buffer-kosten tonen excl. planningsmarge (`kosten_excl_marge`). 146 tests. Econ-adviezen overgenomen: Slim/4 kWh/100%, cycli 10000, tuning 0,02+0,01 houden, Frank-formule NIET in planner. Open econ-LOW: standby-meting (vasthouden ~90% en ~30%), volledig jaar via kwartier-entiteit.
- Ronde 3 conclusie: geen HIGH/MEDIUM meer open bij alle 4 reviewers (na deze fixes). Alleen LOW over.
- 2026-12-16 09:29 live bb1ca61bf4 (157 tests): LOW-ronde zelf opgelost: r3-LP-2 (tuning laad_factor 0,94), LP-4 (label bewaren onder buffer), LP-5 (alt_laden binnen vrije ruimte), LP-6 (doorladen op uurgrens), LP-7 (probe_status in log), qa-L3 (zon-hysterese 300/150 W), qa-L5 (taper geen valse actuatiefout), qa-L6 (replay_log: foutrecords, a/o/s, versiecheck, exitcode, what-if nachtbuffer=), qa-L7 (asserts), ops-L1 (helper onbekend bij HA-start), ops-L3 (melding prijzen 18:00), ops-L4 (meldingen elke 6 u opnieuw). Tests: tests/test_r3_low.py.
- BEWUST OPEN: ops-L5 (executor laatste plan laten volgen tot einde prijsuur; HA-automation, wijzigt veilige terugval), econ standby-meting (fysieke test), volledig jaar via kwartierprijzen.

## Gemini contra-expertise (review/gemini-review.md) verwerkt 2026-12-16 09:46 — live 4a6b55c276, 158 tests
- MEDIUM laad_factor knijpt commando-vermogen: default terug naar 1,0. Nagemeten 16-12 02–07 u: 7,635 kWh AC in, 0,272 kWh uit, SoC 4→97 % (6,5 kWh) → etac ≈ 0,89 (model 0,92). Verlies zit in rendement: input_number.accu_rendement 0,85 → **0,80** (Gemini ~0,81 actief; HA-sensor accu_rendement_meting incl. rust ~0,61).
- MEDIUM uurgrens-doorladen dode code (frac0 < 0,1 terwijl service op 0,1 klemt): nu <= 0,1; test op echte 02:57-snapshot.
- MEDIUM accu_planner_hersteld: melding alleen als storing > 15 min duurde (rollback ROLLBACK-accu_sturing.yaml-2026-12-16-hersteld2).
- LOW opgelost: accu_handmatig unavailable → auto; kpi.py slijtage o/ETA_S*WEAR en ETA_S uit plan-rendement.
- LOW open: r-0,01-klem + frac-klem knijpen vermogen 06:47–06:59; 6-uurs herhaling ontbreekt bij accu_prijzen/geforceerd/tuning/crash; actuatiebewaking harde 90/98 % i.p.v. charging_limit; kpi +0,5 kWh buffer zonder standby.
- Te beslissen met gebruiker: nachtbuffer-doel 100 % vs 60–75 % (Gemini: bij eta 0,80 kost Slim 100 % ~€15/jr, 60–75 % ~€4–6/jr).

## Gemini ronde 2 (16-12, live b50ff5d66e om 13:52)
- MEDIUM uurgrens-doorladen telde zonladen in uur 1 mee → decide() krijgt surplus1_fc_kwh; alleen netdeel (a[1]−zon) > 150 W laadt door. Tests: UurgrensZonInUur1 (3, incl. LP-reproductie).
- LOW executor: `accu_handmatig != 'auto'` → `in ['laden','vasthouden','zelfverbruik']` (unavailable telde als aan). Rollback: homelab-api/ROLLBACK-accu_sturing.yaml-2026-12-16-handmatig.
- LOW test_0257 leest nu vaste fixture tests/fixtures/2026-12-16-0257-uurgrens.json.
- LOW kpi.py: rendement alleen gebruikt als 0,5 ≤ r ≤ 1.
- Nachtbuffer blijft 100% (besluit gebruiker). Overige bekende LOW's ongewijzigd open.
- 161 tests groen.
