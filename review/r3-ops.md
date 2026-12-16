# Review ronde 3: ops/veiligheid (accu-planner)

Datum: 2026-12-16. Strikt read-only. Experimenten op kopieën in `/tmp/claude-0/s/147429818656/scratchpad/r3-ops/`.
Beoordeelde versies:
- 06270daa3e: draaide tijdens de powercycle.
- 837db69c95: nachtbuffer, live gezet 15-12 07:56.
- 9247fb1525: live sinds 16-12 08:52.

Op een kopie van 9247fb1525 zijn alle 113 tests groen.
Regelnummers verwijzen naar 9247fb1525 en naar het live HA-package `packages/accu_sturing.yaml` met de nachtbuffer-helpers.

**Uitkomst: 2× MEDIUM, 5× LOW, geen HIGH.** De twee MEDIUMs komen allebei uit de crash van 16-12. Het is dus nog niet "geen HIGH/MEDIUM meer".

---

## 1. Powercycle 14-12: goed doorstaan, geen bevinding

Wat er gebeurde, gemeten in de journal, het beslislogboek, de HA-logbook en de HA-history:
- **Uitschakelen.** Om 15:59:31 kreeg de aan/uit-knop een korte druk (logind: "Power key pressed short"). Dat gaf een schone shutdown. De service kreeg SIGTERM direct na de cyclus van 15:59:17. Dat laatste record is heel, en state.json is consistent: atomaire replace, `guard_ts` 15:59:17.
- **HA lag er ook uit.** In de logbook staat `homeassistant started` om 16:20:48. De accu stond al sinds 14-12 05:43 op `self_consumption` met SOC 4 %. Er was dus geen laad-setpoint om vast te houden. Modus en SOC waren na de herstart ongewijzigd: `power_control` en `grid_flow` bleven `unavailable`, wat klopt omdat die alleen bestaan in third_party_control.
- **Opstartvolgorde.** user@0 startte om 16:17:18, de netwerkkaart had verbinding om 16:17:21 en NTP synchroniseerde om 16:18:48. Het verschil tussen RTC en NTP was klein.
- **De eerste cycli.**
  - 16:17:21 `Network is unreachable` en 16:18:56 `Connection refused`. Beide kregen een foutrecord, er gingen geen valse meldingen uit en er volgde geen herstart.
  - 16:19:20 `Sturing staat uit`: de HA-API antwoordde al voordat `input_boolean.accu_sturing` was hersteld (zie L1).
  - Vanaf 16:20:22 weer normaal (`Accu leeg`).
- **Timers.** Na de uitval van 1203 s (`dg_ > 150`) zijn de timers gewist (service.py:569), zoals bedoeld.
- **Executor bij HA-start.** `sensor.accu_plan` en de hartslag bestaan dan nog niet, dus `vers=false` en de executor kiest zelfverbruik. Dat is fail-safe.
- **KPI-service.** Eén fout om 16:17:18, vijf minuten later weer 201/200.

## 2. Crash 16-12 03:14–04:59: feiten

Bronnen: het beslislogboek, de journal en de HA-logbook.

| Lokale tijd | Gebeurtenis |
|---|---|
| 03:14–03:17 | 4 mislukte cycli: `TypeError: unsupported format string passed to NoneType.__format__`. De drempel van de executor (300 s) werd niet gehaald, dus de accu bleef laden. Dat is correct. |
| 04:15–04:59 | 46 mislukte cycli. |
| 04:17 | `binary_sensor.accu_planner_ok` gaat naar off. |
| 04:19 | Executor zet de accu op `self_consumption`. |
| 04:32 | `accu_planner_storing` maakt een persistent notification. |
| 04:44 | Na 30 fouten volgt `sys.exit(1)` en herstart systemd de service (pid 2212679 → 939848). Dat helpt niet: de fout is deterministisch. |
| 05:00:11 | Vanzelf hersteld door het nieuwe prijsuur. De fix 9247fb1525 kwam pas om 08:52. |
| 05:01 | `accu_planner_hersteld` **wist de melding automatisch**. |

**Effect volgens het logboek:**
- SOC 14 % om 03:13, 44 % om 04:14, 42 % om 05:00.
- 41 minuten niet geladen: ongeveer 1,5 kWh bij 2,25 kW.
- Ongeveer 0,14 kWh ontladen voor huisverbruik in een goedkoop uur.
- Vanaf 05:00 weer geladen met 2250–2300 W.

**Oorzaak, aangetoond op de kopie.** De nachtbuffer legt via `min_at` een ondergrens op de opslag. De haalbaarheidsgrens daarvan (planner_core.py:49-53) gaat uit van vol laden vanaf uur 0. De tegenfeit-solves zetten juist `a0_fix=0` en forceren `o0_min`, en worden daardoor kort voor 07:00 onoplosbaar.
- Snapshot van 04:00:01 met `min_at=[2, 6.65]`: `alt_ontladen` en `alt_ontladen_kwh` zijn allebei `None`. Zonder `min_at` geeft dezelfde snapshot `alt_ontladen_kwh` 0,0594.
- Als alleen de volle-uur-probe onoplosbaar was, ging de oude f-string op `None` onderuit (837db69c95:387).

---

## MEDIUM

### M1: Planner-uitval blijft voor de gebruiker onzichtbaar
- **Waar:**
  - `accu_sturing.yaml:219-228` (`accu_planner_hersteld` doet `persistent_notification.dismiss`)
  - `accu_sturing.yaml:203-218` (drempel 15 min)
  - `service.py:597-598`: de crashteller staat alleen in het geheugen en in de journal, en wordt gereset bij de exit na 30 fouten.
- **Faalscenario (gemeten op 16-12):**
  - Er stond 29 minuten midden in de nacht een melding, die bij herstel automatisch werd gewist. 's Ochtends was er geen spoor meer van.
  - Een crash van minder dan 15 minuten (03:14–03:17), of een afwisseling van goede en foute cycli, haalt de HA-drempel nooit.
  - De service meldt zelf niets.
  - Gevolg: een bug in de nieuwe nachtbuffer kan nachtenlang lading kosten zonder dat iemand het merkt.
- **Fix, antwoord op "moet ≥3 cycli een melding geven": ja.**
  1. **HA:** laat `accu_planner_hersteld` de melding niet wissen maar overschrijven met een samenvatting. Dan blijft hij staan tot de gebruiker hem zelf wegklikt:
     ```yaml
     - id: accu_planner_hersteld
       triggers: [{trigger: state, entity_id: binary_sensor.accu_planner_ok, from: "off", to: "on"}]
       conditions: ["{{ (now() - trigger.from_state.last_changed).total_seconds() > 900 }}"]
       actions:
         - action: persistent_notification.create
           data:
             notification_id: accu_planner_storing
             title: Accu-planner was stil
             message: >-
               Geen plan van {{ as_timestamp(trigger.from_state.last_changed) | timestamp_custom('%H:%M') }}
               tot {{ now().strftime('%H:%M') }}; de accu draaide toen op Zelfverbruik.
     ```
  2. **Service:**
     - Bij ≥3 mislukte cycli binnen 30 minuten (een glijdend venster, dus ook bij intermitterende fouten) volgt `notify('accu_crash', …)` met het fouttype, de laatste traceback-regel met `service.py:regel`, en "sinds HH:MM".
     - Sla dit over als de exception een `OSError` is (URLError, verbinding, timeout). Dan is HA zelf weg en neemt de HA-watchdog het over.
     - Sla `crash_since` en `crash_n` op in state.json, zodat de exit na 30 fouten de teller niet wist.
     - Wis bij herstel niets, maar werk de melding bij naar "hersteld om HH:MM na N fouten".
     - `notify()` respecteert DRY al.
  3. **Push naar de telefoon** blijft een geaccepteerd risico (keuze van de gebruiker). Zonder push werkt de persistent notification alleen als hij niet automatisch verdwijnt.

### M2: Uitleg- en tegenfeitcode kan de stuurcyclus laten vallen, en de nachtbuffer maakt tegenfeiten onoplosbaar
- **Waar:**
  - `service.py:379-393`: `reden_detail` en de nachtbuffer-tekst staan in hetzelfde pad als de beslissing. Elke exception vóór de POST op `service.py:580` betekent geen plan en geen hartslag.
  - `planner_core.py:49-53`: de haalbaarheidsgrens houdt geen rekening met `a0_fix`/`o0_min`.
- **Faalscenario:**
  - Een `None` in een puur cosmetische f-string kostte 50 cycli en 41 minuten laden (zie §2).
  - 9247fb1525 repareert alleen deze ene plek. De klasse blijft bestaan: andere optionele velden (`buffer_kosten`, `alt_laden`, `o0_eff`, de `nb`-sleutels) en elke toekomstige uitleg-regel kunnen hetzelfde doen.
  - Met `min_at` zijn `alt_ontladen`, `alt_ontladen_kwh` en `alt_laden` in de laatste uren vóór 07:00 structureel `None`. Daarmee zijn die velden in het dashboard en het log nietszeggend, en precies dát activeert zulke paden.
- **Fix:**
  1. Scheid beslissen van uitleggen. Zet het uitleg- en attributenblok (379-393) en de aanroep van `nachtbuffer()` in een `try/except` die `attrs['uitleg_fout'] = repr(e)` zet (en die in het record laat landen) en daarna doorgaat met de beslissing.
  2. Laat in `solve()` de haalbaarheidsgrens van `min_at` voor t=0 rekenen met `a0_fix` (indien gegeven) en `o0_min/etad`. Dan blijven de tegenfeiten oplosbaar en vergelijkbaar.
  3. Voeg een test toe die `build_plan`/`cycle` draait met `min_at` actief en met elke optionele sol-sleutel geforceerd op `None`. De cyclus mag niet falen.

### Antwoord: is terugvallen op zelfverbruik midden in een laadnacht de juiste veilige stand?

**Ja als eindtoestand, maar niet meteen na 5 minuten.**
- Zelfverbruik is de enige stand die zonder toezicht veilig is. Het apparaat houdt het laatste setpoint vast en heeft geen watchdog.
  - Een setpoint "laden" vasthouden is begrensd (de accu wordt vol).
  - "Vasthouden" vasthouden blokkeert bij lange uitval (NAS of HA dood) dagenlang de dekking van de avondpiek en de opslag van zon.
  - Een bug in het beslispad mag niet door de fallback worden voortgezet.
- De kosten van de huidige keuze zijn per incident klein, van centen tot ongeveer €0,30. De receding horizon haalt een deel in: op 16-12 werd vanaf 05:00 weer vol geladen, en de nachtbuffer forceert de rest vóór 07:00.
- Verbetering: zie L5. Een overbrugging die begrensd is tot het huidige prijsuur had 16-12 tussen 04:19 en 05:00 volledig opgevangen. Doe die pas ná M1 en M2, anders verbergt hij bugs.

---

## LOW

**L1: Opstart van HA wordt gelezen als "Sturing staat uit"** (service.py:277)
- **Faalscenario:**
  - Gezien op 14-12 om 16:19:20: `st()` geeft `None` bij een 404 (entity nog niet geladen), dus `aan=False`.
  - Dat is een FORCE-reden, dus de stand wordt direct zelfverbruik.
  - De volgende cyclus kiest weer `laden`, maar de dwell houdt dat 5 minuten tegen.
  - In een laadnacht kost dat ongeveer 6 minuten laden plus een modus-flip.
- **Fix:** als `input_boolean.accu_sturing` ontbreekt of `unknown`/`unavailable` is, gooi een exception: geen POST, en de hartslag-logica van de executor neemt het over. Alleen een expliciete `off` betekent uit.

**L2: Nachtbuffer valt stil uit bij een onbekende helperwaarde** (service.py:258)
- **Getest:**
  - Een ontbrekende helper geeft 'Uit'.
  - `unknown`/`unavailable` geeft "onbekende modus → uit".
  - De getallen vallen terug op 4,0 kWh en 100 %.
  - Na een HA-herstart is dit goed: de helpers hebben geen `initial` en worden hersteld ('Slim' blijft 'Slim'). Tijdens de opstart lopen hooguit 1–2 cycli zonder buffer, en dat is onschuldig.
- **Faalscenario:** een hernoemde of verdwenen helper (bijvoorbeeld door een packagefout) zet de winterstrategie dagenlang stil uit. Alleen `attrs.nachtbuffer.reden` laat het zien.
- **Fix:** als de modus langer dan 1 uur niet in `NB_MODI` staat, `notify('accu_nachtbuffer', …)`, en wissen zodra het weer klopt. Dat is hetzelfde patroon als `accu_tuning`.

**L3: Geen prijzen voor morgen betekent geen nachtlading; de melding komt pas om 23:00** (service.py:266, 302-303)
- Dit is fail-safe:
  - De nachtbuffer meldt "07:00 valt nog buiten de bekende prijzen".
  - Vanaf 22:00 zijn er minder dan 3 uren bekend, dus 'Te weinig prijzen bekend' (FORCE), en de stand wordt zelfverbruik.
  - Om 23:00 volgt de melding `accu_geforceerd`.
  - Na middernacht met verouderde prijzen gebeurt hetzelfde.
- Het probleem is dat de gebruiker op dat moment niet kan ingrijpen, en die nacht zonder buffer blijft.
- **Fix:**
  - Meld rond 18:00 als `tomorrow_available` (een attribuut van de Frank-sensor) nog false is.
  - Optioneel: alleen voor 'Vol' een buffer plannen met geschatte prijzen (de mediaan per uur van de laatste 7 dagen).

**L4: Meldingsvlaggen overleven een HA-herstart, de meldingen zelf (vermoedelijk) niet** (service.py:459, 467, 474, 495)
- **Faalscenario:**
  - `*_notified` en `tuning_msg` blijven in state.json staan.
  - Persistent notifications worden na een herstart niet teruggezet.
  - Als de toestand blijft bestaan, wordt er dus niet opnieuw gemeld.
- **Fix:** herhaal de melding elke 6 uur zolang de toestand bestaat. Het is dezelfde `notification_id`, dus dat geeft geen spam.

**L5 (optioneel): Overbrugging begrensd tot het prijsuur in de executor** (accu_sturing.yaml, variabele `vers` rond regel 157)
- **Fix:**
  - De planner publiceert `geldig_tot`: het einde van het lopende prijsuur, als UTC-ISO.
  - Is de hartslag ouder dan 300 s maar `now < geldig_tot` en staat `accu_sturing` aan, dan volgt de executor het laatste plan nog, maximaal 60 minuten.
  - Daarna valt hij terug op zelfverbruik.

---

## Geverifieerd zonder bevinding

- **`--dry-run` / DRY-guards:**
  - `notify` (409) en `dismiss` (416) schrijven niets.
  - `write_record` (543) print alleen.
  - Rotatie wordt overgeslagen.
  - `_cycle` stopt vóór `write_state` en de POST (576).
  - Bij een 401 wordt `login` vervangen door `_nologin`, dus er wordt geen tokenbestand geschreven.
  - De test is groen.
  - Kanttekening: start het als `python3 -B`, anders kan er een `.pyc` in `/root/accu-planner/__pycache__` belanden.
- **`accu_laadt_ongevraagd` (470-477):**
  - Toetst de effectieve stand ná de dwell: >300 W gedurende 5 minuten.
  - De vlag wordt pas gezet na een geslaagde notify.
  - Reset bij een onderbreking, en wordt opgeruimd na uitval.
  - Open vraag, niet als bevinding: de DC-ingang `solar_power` van de accu (gemeten tot 680 W) zit niet in deze toets. Op 13-12 was `solar_power` tijdens 6 uur vasthouden overdag 0, dus er is geen vals alarm waargenomen.
- **Atomaire state (127-133):**
  - Schrijft eerst naar `.tmp`, dan fsync, dan `os.replace` (ext4).
  - De powercycle liet een consistente state achter.
  - De directory wordt niet gefsynct, maar dat is verwaarloosbaar.
- **Klokstap:**
  - `_jong` (135) en de reset bij `dg_<0` (569) zijn correct.
  - Rest: `fault_until`, `calib` en `cached()` rekenen met absolute tijden. Dat speelt alleen bij een RTC die vóórloopt en daarna terugstapt, en is verwaarloosbaar.
- **Logrotatie (547-556):**
  - Getest op de kopie:
    - een bestand van 1 dag blijft staan;
    - een bestand van 3 dagen wordt `.gz`;
    - een `.gz` van 59 dagen blijft;
    - een `.gz` van 61 dagen wordt verwijderd.
  - Live is `decisions-2026-12-13.jsonl.gz` ontstaan.
  - Een `.gz` krijgt een nieuwe mtime, dus in de praktijk is de bewaartermijn ongeveer 62 dagen.
  - Volume: ongeveer 1,2 MB per dag vóór compressie.
- **Tuning-validatie (58-73):**
  - Een ontbrekend bestand, kapotte JSON, iets anders dan een JSON-object, een onbekende sleutel, geen getal, NaN/inf, een waarde buiten de grenzen en een Nederlandse komma geven allemaal defaults per sleutel plus de melding `accu_tuning`.
  - Tip: schrijf `tuning.json` atomair (tmp + mv). Een half weggeschreven bestand geeft één cyclus defaults.
- **Nachtbuffer en DST:**
  - Getest op 27/28-03-2027 en 30/31-10-2027, ook 01:30 vóór de sprong en het dubbele uur.
  - Het doeluur is altijd 06:00–07:00 lokale tijd, met de juiste index: 6/4/3/0, en 8/5/0 over het dubbele uur heen.
  - 07:00 valt nooit in het DST-gat.
- **Nachtbuffer als de accu 's nachts niet laadt:**
  - Een klein laadrestje (netdeel <150 W, `REDEN_RESTJE`) geeft vasthouden. De receding horizon trekt de ondergrens elke cyclus strakker aan, dus de LP concentreert de lading en laadt alsnog.
  - Bij een actuatiefout volgt 15 minuten zelfverbruik plus de melding `accu_actuatie`. De ondergrens past zich via de fysieke haalbaarheid aan.
  - Bewust restrisico: tussen 06:00 en 07:00 wordt de rest geforceerd tegen het tarief van dat uur, hooguit 2,35 kWh. De kosten staan in `nachtbuffer.kosten`.
- **Uitval van externe bronnen:**
  - **HA:** elke `st()` duurt maximaal 3×30 s, daarna faalt de cyclus en volgt een foutrecord. De accu houdt het laatste setpoint vast (geaccepteerd).
  - **Modbus:** SOC `None` geeft 'Geen laadstand', dus zelfverbruik, met een melding na 1 uur. De executor-conditie blokkeert bij `unavailable` (Modbus-detectie is geaccepteerd).
  - **Open-Meteo en de statistiek-WS:** cache plus terugval.
