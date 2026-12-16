# Opdracht: onafhankelijke contra-expertise review thuisaccu-planner

Je bent een **onafhankelijke tweede reviewer**. Er zijn al 3 reviewrondes gedaan door Claude-agents. Jouw taak is dat werk
**niet over te nemen maar te toetsen**: zoek wat zij gemist hebben, en spreek ze tegen waar ze ongelijk hebben.

## Regels (hard)
1. **Alleen lezen in productie.** Wijzig niets in `/root/accu-planner/` behalve je eigen rapport (zie onderaan).
   Herstart geen services. Schrijf niets naar Home Assistant (geen POST/service calls).
2. **Experimenten alleen op een kopie**: `cp -r /root/accu-planner /tmp/gemini-accu` en werk daar.
3. **Geen aannames zonder label.** Elke bewering: of gemeten/berekend (met commando of getal), of expliciet "AANNAME".
4. Schrijf in het **Nederlands**.

## Wat het systeem doet (1 alinea)
Een Anker Solix Max AC thuisaccu (~7 kWh, 6,65 kWh bruikbaar, laden ≤ 2,35 kW, ontladen ≤ 2,4 kW) wordt elke minuut
aangestuurd op basis van dynamische uurprijzen (Frank Energie). Een lineair programma (scipy HiGHS) plant 24–48 uur vooruit
(laden / vasthouden / zelfverbruik), een Home Assistant-automation voert de eerste stap uit. Sinds 15-12 is er een
**nachtbuffer** (Uit/Slim/Vol): de accu moet om 07:00 vol zijn, zodat handmatig stoken met de airco overdag uit goedkope
nachtstroom komt; "Slim" slaat nachten over als er ≥ 4 kWh zon verwacht wordt.

## Waar staat wat

| Wat | Pad |
|---|---|
| Rekenkern (LP, beslisregels, tie-break) | `/root/accu-planner/planner_core.py` (169 regels) |
| Service (HA lezen, plan bouwen, nachtbuffer, bewaking, meldingen, logboek) | `/root/accu-planner/service.py` (~700 regels) |
| KPI-berekening (besparing) | `/root/accu-planner/kpi.py` |
| Tuning (leeg = defaults uit `TUNING_SCHEMA` in service.py) | `/root/accu-planner/tuning.json` |
| Beslislogboek per dag (JSONL; volledige records bevatten de complete LP-invoer onder `volledig.snapshot`) | `/root/accu-planner/log/decisions-JJJJ-MM-DD.jsonl` (ouder: `.jsonl.gz`) |
| Logboek herspelen / what-if | `python3 /root/accu-planner/replay_log.py <logbestand> [--list] [--set cycli=6000] [--set nachtbuffer=0]` |
| Tests (157, ~18 s) | `cd /tmp/gemini-accu && python3 -m unittest discover -s tests` |
| Home Assistant-package (helpers + uitvoer-automation `accu_sturing_uitvoeren`), **kopie** | `/root/accu-planner/review/ha-package-accu_sturing.yaml.kopie` |
| systemd-unit | `~/.config/systemd/user/accu-planner.service` (user root) |
| Historische prijzen/energie voor backtests | `/root/accu-planner/history.json` (uurprijzen vanaf 29-12-2025) |

## Eerdere reviews (lees eerst, dan pas de code)
| Bestand | Inhoud |
|---|---|
| `review/STATUS-ronde3.md` | **Begin hier**: samenvatting van alles wat gevonden, opgelost en bewust open gelaten is |
| `review/r3-lp.md` | LP-wiskunde |
| `review/r3-ops.md` | Veiligheid / faalgedrag |
| `review/r3-qa.md` | Tests, mutatietesten, herleidbaarheid van logs |
| `review/r3-econ.md` | Backtest 337 dagen, nachtbuffer-kosten, slijtage, terugleverprijs |
| `review/ANTIGRAVITY-REVIEW-2026-12-15.md` | Eerdere externe review (vond de crash van 16-12) |

Live versie bij het schrijven: `CODE_VERSION bb1ca61bf4` (staat als `"v"` in elk logrecord).

## Waar ik jouw oordeel op wil (prioriteit)
1. **Economie**: klopt de conclusie "planner ≈ +€75/jr t.o.v. zelfverbruik, nachtbuffer Slim kost ~€10/jr"?
   Reken onafhankelijk na met `history.json` — gebruik níet de scripts van de vorige reviewers. Is de slijtage-aanname
   (€1340 / (10000 cycli × 6,65 kWh) = €0,020/kWh) verdedigbaar? Rendement 0,85?
2. **Nachtbuffer**: is "om 07:00 vol" de juiste vorm voor het doel (airco overdag uit goedkope stroom)? Is de zondrempel
   4 kWh verstandig? Bekijk de eerste echte buffernacht in `log/decisions-2026-12-16.jsonl` (02:00–07:00).
3. **Faalgedrag**: wat gebeurt er bij uitval van HA, prijsfeed, Modbus, NAS-herstart, zomer-/wintertijd? Kan de accu in
   een slechte stand blijven hangen (het apparaat houdt het laatste setpoint vast, er is geen watchdog op het apparaat)?
4. **Model vs werkelijkheid**: vergelijk wat het plan verwachtte met wat de accu deed (SOC per minuut staat in het logboek).
   Laadsnelheid, standby-verlies (model 0,5%/uur; gemeten ~20 W constant?), rendement.
5. **Waar de vorige reviewers het mis kunnen hebben** — expliciet benoemen.

Bewust open gelaten (mag je wel beoordelen of dat terecht is): executor laat bij planner-uitval na 5 min vallen naar
Zelfverbruik i.p.v. het laatste plan tot het einde van het uur te volgen (ops-L5); standby-meting; volledig jaar backtest.

## Opleveren
Eén bestand: **`/root/accu-planner/review/gemini-review.md`** met:
- bovenaan een oordeel in 3 zinnen;
- per bevinding: ernst (HIGH / MEDIUM / LOW), `bestand:regel`, concreet faalscenario met getallen, voorgestelde fix,
  en "nieuw" of "eerder gevonden door …";
- een aparte sectie "Waar ik het oneens ben met eerdere reviews";
- de commando's waarmee je je getallen hebt berekend.
