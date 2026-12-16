# Accu-planner

Stuurt een thuisaccu (Anker SOLIX Solarbank Max AC) op de **uurprijzen** van een dynamisch energiecontract. Laden gebeurt in de goedkoopste uren of met eigen zon, ontladen in de duurste uren. Daarnaast kan de accu 's ochtends vol staan voor verwarmen met de airco (de "nachtbuffer").

Elke minuut rekent een lineair programma (LP) het goedkoopste plan uit voor alle bekende prijsuren. Alleen de eerste stap van dat plan wordt uitgevoerd. Een minuut later wordt opnieuw gerekend met verse metingen (*receding horizon*).

Home Assistant (HA) blijft de baas over het apparaat:

- de planner schrijft alleen een plan (`sensor.accu_plan`);
- een HA-automation voert dat plan uit;
- is het plan ouder dan 5 minuten, dan valt HA vanzelf terug op **zelfverbruik**. Een vastgelopen planner kan de accu dus nooit in een verkeerde stand laten hangen.

---

## Inhoud

1. [Hoe het werkt](#hoe-het-werkt)
2. [Wat je nodig hebt](#wat-je-nodig-hebt)
3. [Installatie](#installatie)
4. [Instellingen in Home Assistant](#instellingen-in-home-assistant)
5. [Dagelijks gebruik](#dagelijks-gebruik)
6. [Logboek, herspelen en what-if](#logboek-herspelen-en-what-if)
7. [Tests](#tests)
8. [Problemen oplossen](#problemen-oplossen)
9. [Bestanden](#bestanden)
10. [Een andere accu of andere sensoren](#een-andere-accu-of-andere-sensoren)

---

## Hoe het werkt

```
        Home Assistant                                     NAS / server
 ┌──────────────────────────────┐   elke minuut     ┌──────────────────────────────┐
 │ prijzen (Frank Energie)      │ ───────────────►  │ service.py                   │
 │ laadstand, vermogens (Anker) │   REST/WebSocket  │  ├ voorspelling verbruik     │
 │ zon (SolarEdge), P1-meter    │                   │  ├ voorspelling zon          │
 │ helpers (input_*)            │                   │  ├ LP: planner_core.solve()  │
 │                              │  ◄─────────────── │  └ beslisregel: decide()     │
 │ sensor.accu_plan             │  plan + uitleg    │                              │
 │ automation: uitvoeren        │                   │ kpi.py (elke 5 min)          │
 │   → Anker: third-party mode  │  ◄─────────────── │  └ sensor.accu_kpi (besparing)│
 └──────────────────────────────┘                   └──────────────────────────────┘
```

### De rekenkern (`planner_core.py`)

Per uur kiest de LP hoeveel er geladen wordt (`a`), ontladen (`o`) en wat de laadstand wordt (`s`). Het minimaliseert:

> kosten van het net − opbrengst van teruglevering + slijtage per ontladen kWh + (eindvoorraad × eindwaarde)

Daarbij houdt het rekening met:

- **rendement** heen en terug (√η per richting);
- **standby-verlies** per uur;
- maximaal **laad- en ontlaadvermogen**, capaciteit en ontlaadgrens;
- **slijtage**: aanschafprijs ÷ (cycli × capaciteit), in € per kWh;
- **eigen zon eerst**: zon die over is, gaat de accu in voordat er wordt teruggeleverd;
- **nachtbuffer**: een ondergrens op de laadstand om 07:00, geklemd op wat fysiek haalbaar is.

Na de LP vertaalt `decide()` de eerste stap naar één van drie standen:

| stand | betekenis | Anker-modus |
|---|---|---|
| `laden` | van het net laden met *N* W | third-party control, vermogen = N |
| `vasthouden` | niet ontladen, lading bewaren voor een duurder uur | third-party control, 0 W |
| `zelfverbruik` | accu dekt het huisverbruik, zon laadt bij | zelfverbruik |

Een **tie-break** (`tie_break()`) controleert daarna of wachten per kWh echt loont. Is de winst van vasthouden kleiner dan `wacht_marge_kwh`, dan levert de accu nu meteen. Zo blijft de accu niet uren stil staan voor een paar tienden van een cent.

### De service (`service.py`)

Elke minuut doet de service het volgende:

1. Leest prijzen, laadstand, vermogens en helpers uit HA.
2. Voorspelt het verbruik per uur. Basis is de mediaan van de laatste ~21 dagen (SQL-sensor), met aparte schaal voor werkdagen en weekend.
3. Voorspelt de zon. Open-Meteo geeft de instraling op een schuin vlak (GTI); dat wordt omgerekend naar kWh en gecorrigeerd met de verhouding gemeten/voorspeld van de laatste 14 dagen (en, snel uitdovend, die van vandaag).
4. Rekent het plan uit en kiest de stand.
5. Schrijft `sensor.accu_plan` naar HA, met daarin onder meer de stand, het vermogen, de reden in gewone taal en de laad- en ontlaaduren.
6. Bewaakt de uitvoering: doet het apparaat wat er gevraagd is? Bij afwijkingen maakt hij een HA-melding aan.
7. Schrijft een beslislogboek (`log/decisions-JJJJ-MM-DD.jsonl`). Elke beslissing is later exact na te rekenen.

### Nachtbuffer

Met de nachtbuffer staat de accu 's ochtends vol, zodat je overdag met goedkope nachtstroom kunt verwarmen (bijvoorbeeld met de airco). Het is een ondergrens op de laadstand om 07:00.

| modus | gedrag |
|---|---|
| **Uit** | de LP laadt 's nachts alleen als dat volgens de prijzen loont |
| **Slim** (standaard) | doel `accu_nachtbuffer_pct` om 07:00, behalve als de dag erna ≥ `accu_nachtbuffer_zon` kWh zon verwacht |
| **Vol** | eenmalig vol voor de komende ochtend, daarna automatisch terug naar Slim |

De meerkosten ten opzichte van het vrije plan staan in `sensor.accu_plan` → `nachtbuffer.kosten`.

### Besparing meten (`kpi.py`)

Elke 5 minuten rekent `kpi.py` uit de HA-recorder per uur uit wat de accu heeft opgeleverd. Hij houdt de voorraad bij met een gemiddelde kostprijs:

- **laden:** netstroom tegen de all-in prijs, eigen zon tegen de marktprijs (die zon was anders teruggeleverd);
- **ontladen:** vermeden import tegen de all-in prijs, min de kostprijs van wat eruit gaat en min de slijtage.

Het resultaat staat in `sensor.accu_kpi` per dag, gisteren, week, maand en totaal. Wat nog in de accu zit, telt nog niet als besparing.

---

## Wat je nodig hebt

**Server**
- Linux met systemd. Getest op Debian 13 met Python 3.13.
- Python ≥ 3.11 met `numpy` en `scipy`. Scipy levert de HiGHS-LP-solver.
- Netwerktoegang tot Home Assistant en `api.open-meteo.com`.

**Home Assistant (2024.10 of nieuwer)**

| wat | integratie | gebruikte entiteiten |
|---|---|---|
| Thuisaccu | [Anker SOLIX](https://github.com/thomluther/ha-anker-solix) (HACS) | `sensor.…_soc`, `…_battery_capacity`, `…_battery_charging_power`, `…_battery_discharging_power`, `number.…_power_control`, `…_charging_limit`, `…_discharge_limit`, `select.…_operating_mode…` |
| Uurprijzen (vooruit) | Frank Energie Insights (eigen integratie) | `sensor.frank_insights_electricity_price_now_all_in`, attribuut `prices: [{start, all_in, market}]` |
| Prijzen (historie, voor de KPI) | [Frank Energie](https://github.com/HiDiHlabs/ha-frank_energie) (HACS) | `sensor.frank_energie_prices_current_electricity_price_all_in_2`, `…_market_price_2` |
| Zonnepanelen | SolarEdge (Modbus of cloud) | `sensor.garage_solaredge_se5k_power`, `…_energy` |
| Slimme meter | DSMR / P1 | `sensor.electricity_meter_energy_consumption_tarif_1/2`, `…_production_tarif_1/2`, `…_power_consumption/production` |
| Live huisverbruik | `ha/huis_live.yaml` (template) | `sensor.huisverbruik_nu`, `sensor.huis_uit_zon/accu/net` |
| Verbruiksprofiel | SQL-integratie, `ha/huisverbruik_profiel.sql` | `sensor.huisverbruik_profiel` |
| Helpers en uitvoering | `ha/accu_sturing.yaml` (package) | zie [Instellingen](#instellingen-in-home-assistant) |

Heb je andere sensoren? Zie [Een andere accu of andere sensoren](#een-andere-accu-of-andere-sensoren).

---

## Installatie

Alles hieronder draait als gewone gebruiker met een systemd **user**-service. Root is niet nodig.

### 1. Code ophalen en afhankelijkheden

```bash
cd ~
git clone https://github.com/simkin/accu-planner.git     # privé repo: eerst `gh auth login`
cd accu-planner
sudo apt install python3-numpy python3-scipy      # of: pip install -r requirements.txt
```

### 2. Home Assistant voorbereiden

1. **Packages aanzetten.** Staat dit nog niet in `configuration.yaml`, voeg het toe:
   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```
2. **Package-bestanden kopiëren** naar `/config/packages/` op HA: `ha/accu_sturing.yaml` en `ha/huis_live.yaml`.
3. **SQL-sensor aanmaken:**
   1. Open Instellingen → Apparaten en diensten → Integratie toevoegen → **SQL**.
   2. Naam: `Huisverbruik profiel`.
   3. Kolom: `dagen`.
   4. Query: plak de inhoud van `ha/huisverbruik_profiel.sql`, zonder de commentaarregels.
4. **HA herstarten**, of: Ontwikkelaarshulpmiddelen → YAML → *Alle YAML-configuratie herladen*.
5. **Helpers op de juiste waarden zetten.** Zie de tabel hieronder. Na het eerste herladen staan ze op hun minimum, dus dit is verplicht.
6. **Token maken:** Profiel → Beveiliging → *Langlevend toegangstoken* → maak er een aan met de naam `accu-planner`.

### 3. Planner configureren

```bash
cp config.example.json config.json
nano config.json                  # "ha_url": "http://<ip-van-ha>:8123"
printf '%s' '<het token>' > .token
chmod 600 .token config.json
```

Je kunt ook omgevingsvariabelen gebruiken in plaats van de bestanden: `HA_URL` en `HA_TOKEN`.

Verbinding testen:

```bash
python3 ha_client.py              # verwacht: 200 2026.x.y
python3 service.py --dry-run      # één ronde: leest HA, rekent, schrijft NIETS
```

`--dry-run` print de stand, het vermogen en de reden. Krijg je een fout, kijk dan bij [Problemen oplossen](#problemen-oplossen).

### 4. Als service starten

```bash
mkdir -p ~/.config/systemd/user
cp systemd/*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now accu-planner accu-kpi
sudo loginctl enable-linger "$USER"      # blijft draaien zonder ingelogde sessie en start na een herstart
```

De unit-bestanden gaan uit van `~/accu-planner`. Staat de code ergens anders, pas dan `ExecStart`, `WorkingDirectory` en `ReadWritePaths` aan.

Controleren:

```bash
systemctl --user status accu-planner
journalctl --user -u accu-planner -f      # elke minuut: tijd, stand, vermogen, reden
```

In HA verschijnen nu `sensor.accu_plan`, `sensor.accu_plan_hartslag` en `binary_sensor.accu_planner_ok`. Zolang `input_boolean.accu_sturing` uit staat, voert HA niets uit. Zet hem aan als het plan er redelijk uitziet.

### 5. Updaten

```bash
cd ~/accu-planner && git pull
python3 -m unittest discover -s tests -q      # eerst de tests
systemctl --user restart accu-planner accu-kpi
```

Is `ha/accu_sturing.yaml` gewijzigd, kopieer die dan ook naar HA en herlaad de automations.

---

## Instellingen in Home Assistant

Alle instellingen zijn HA-helpers. De planner leest ze elke minuut opnieuw, dus een wijziging werkt binnen een minuut zonder herstart.

| helper | betekenis | waarde hier |
|---|---|---|
| `input_boolean.accu_sturing` | sturing op prijs aan/uit (uit = HA zet de accu op zelfverbruik) | aan |
| `input_select.accu_handmatig` | `auto`, of voor 3 uur `laden` / `vasthouden` / `zelfverbruik` forceren | auto |
| `input_select.accu_nachtbuffer` | Uit / Slim / Vol | Slim |
| `input_number.accu_nachtbuffer_pct` | doel om 07:00 (%) | 100 |
| `input_number.accu_nachtbuffer_zon` | Slim slaat de nacht over vanaf deze zonverwachting (kWh) | 4 |
| `input_number.accu_rendement` | rendement heen en terug (AC→AC) | 0,80 (gemeten ≈ 0,79–0,89) |
| `input_number.accu_aanschaf` | aanschafprijs (€) | 1340 |
| `input_number.accu_cycli` | verwachte levensduur in volledige cycli | 10000 |
| `input_number.accu_marge` | extra winst per kWh bovenop slijtage (€) | 0,01 |
| `input_number.accu_eindwaarde` | waarde van de eindvoorraad als fractie van de gemiddelde prijs | 0,5 |
| `input_number.accu_laadvermogen` | maximaal laden van het net (W) | 2300 |
| `input_number.accu_max_ontladen` | maximaal ontladen (kW) | 3,5 |
| `input_number.accu_terugleverkosten` | kosten per teruggeleverde kWh (negatief = vergoeding) | 0 |
| `input_number.accu_pv_schaal` | kWh zon per W/m² instraling (startwaarde; de planner corrigeert daarbovenop met de mediaan werkelijk/voorspeld van de laatste 14 dagen) | 0,00359 |

Slijtage per kWh = aanschaf ÷ (cycli × capaciteit). Met de waarden hierboven is dat ongeveer **€ 0,02 per kWh**. De accu ontlaadt alleen als het prijsverschil groter is dan slijtage + marge + rendementsverlies.

**Tuning** (`tuning.json`, optioneel, wordt elke minuut gelezen) is voor fijnregeling zonder HA:

```json
{"wacht_marge_kwh": 0.02, "wacht_hyst_kwh": 0.01, "standby": 0.005, "laad_factor": 1.0}
```

Onbekende of ongeldige waarden worden genegeerd en gemeld (`accu_tuning`). De standaardwaarden staan in `TUNING_SCHEMA` in `service.py`.

---

## Dagelijks gebruik

- **Wat doet hij nu en waarom?** Kijk in `sensor.accu_plan`: de state is de stand, het attribuut `reden` legt het uit in gewone taal. Het Vault13-dashboard (Energie → Accu) toont hetzelfde, met het plan per tijdsblok.
- **Even zelf sturen?** Zet `input_select.accu_handmatig` op `laden`, `vasthouden` of `zelfverbruik`. Na 3 uur gaat hij vanzelf terug naar `auto`.
- **Helemaal uit?** Zet `input_boolean.accu_sturing` uit. De accu werkt dan zoals af fabriek (zelfverbruik).
- **Meldingen** (HA → meldingen):

  | melding | wanneer |
  |---|---|
  | `accu_actuatie` | het apparaat volgt het commando niet |
  | `accu_laadt_ongevraagd` | de accu laadt van het net terwijl dat niet gevraagd is |
  | `accu_prijzen` | om 18:00 zijn de prijzen van morgen er nog niet |
  | `accu_crash` | ≥ 3 codefouten in 30 minuten |
  | `accu_tuning` | ongeldige `tuning.json` |
  | `accu_geforceerd` / `accu_modus` | handmatige stand of onverwachte apparaatmodus |

  HA meldt "Accu-planner weer actief" als de planner langer dan 15 minuten weg is geweest.

---

## Logboek, herspelen en what-if

Het logboek staat in `log/decisions-JJJJ-MM-DD.jsonl`:

- elke minuut een **compact** record: stand, reden, laadstand, tie-break-toets;
- bij elke wijziging van stand, plan of instellingen een **volledig** record, met de complete LP-invoer onder `volledig.snapshot`;
- bij een fout een **fout**-record, met snapshot.

Bestanden worden na 2 dagen gecomprimeerd (`.gz`) en na 60 dagen verwijderd.

```bash
python3 replay_log.py log/decisions-2026-12-16.jsonl --list            # overzicht van alle beslissingen
python3 replay_log.py log/decisions-2026-12-16.jsonl                   # elke volledige beslissing opnieuw uitrekenen en vergelijken
python3 replay_log.py log/decisions-2026-12-16.jsonl --set cycli=6000  # what-if: wat had hij gedaan met andere slijtage?
python3 replay_log.py log/decisions-2026-12-16.jsonl --set nachtbuffer=0
python3 replay_log.py log/… --alle-versies                             # ook records van een oudere codeversie
```

Elk record bevat `v`: de codeversie, de eerste 10 tekens van de sha1 van `planner_core.py` + `service.py`. `replay_log.py` waarschuwt als je een record van een andere versie herspeelt. Een afwijking geeft exitcode 1.

---

## Tests

```bash
python3 -m unittest discover -s tests -q
```

161 tests, ongeveer 20 seconden. Geen HA en geen netwerk nodig: `tests/svc_harness.py` laadt de echte `service.py` met een nep-HA en een nep-klok. De tests dekken:

- de LP, ook met eigenschapstests en randgevallen;
- de beslisregels en tie-break op elke tak;
- de nachtbuffer (selectie, LP, eenmalig Vol, kosten);
- de service-cyclus, meldingen, crashbewaking en logboek;
- echte snapshots uit productie (`tests/fixtures/`), waaronder de nacht van 16-12 en de uurgrens van 02:57.

De map `review/` bevat de review-rondes (LP, operations, QA, economie, Antigravity, Gemini) en `STATUS-ronde3.md` met wat er per punt is gedaan.

---

## Problemen oplossen

| symptoom | oorzaak / oplossing |
|---|---|
| `HA-token ongeldig of verlopen` | maak een nieuw langlevend token en zet het in `.token` (of `HA_TOKEN`) |
| `FileNotFoundError: .token` | `.token` ontbreekt naast `service.py` (stap 3) |
| `binary_sensor.accu_planner_ok` is uit | planner draait niet of bereikt HA niet: `journalctl --user -u accu-planner -n 50` |
| plan klopt maar accu doet niets | `input_boolean.accu_sturing` staat uit, of de automation `accu_sturing_uitvoeren` is uitgeschakeld |
| `accu_prijzen`-melding | prijzen van morgen ontbreken; de planner rekent met wat er is en de horizon wordt korter |
| `geen oplossing` in het logboek | LP onoplosbaar (bijvoorbeeld een ontbrekende helper); HA valt na 5 minuten terug op zelfverbruik; het record bevat de snapshot om na te rekenen |
| na een stroomstoring starten containers/HA later | de service probeert elke minuut opnieuw; netwerkfouten tellen niet als crash |
| besparing negatief | kan in de eerste weken: slijtage telt direct mee, en opgeslagen lading telt pas als hij geleverd wordt |

Een ronde draaien zonder iets te schrijven: `python3 service.py --dry-run`.

---

## Bestanden

| pad | wat |
|---|---|
| `planner_core.py` | LP (`solve`, `solve_snapshot`), beslisregel (`decide`), tie-break; geen netwerk |
| `service.py` | hoofdlus: HA lezen, voorspellen, plannen, schrijven, bewaken, loggen |
| `kpi.py` | besparing uit de recorder → `sensor.accu_kpi` |
| `ha_client.py` | minimale HA REST/WebSocket-client (alleen stdlib) |
| `replay_log.py` | logboek herspelen en what-if |
| `ha/accu_sturing.yaml` | HA-package: helpers, `binary_sensor.accu_planner_ok`, uitvoer- en meldingsautomations |
| `ha/huis_live.yaml` | HA-package: live huisverbruik en herkomst (zon/accu/net) |
| `ha/huisverbruik_profiel.sql` | query voor de SQL-sensor met het verbruiksprofiel |
| `systemd/` | user-units voor planner en KPI |
| `tests/` | unittests en productie-fixtures |
| `review/` | reviewrapporten en status per bevinding |
| `config.json`, `.token` | **lokaal, niet in git**: HA-adres en token |
| `state.json`, `kpi_state.json`, `crash.json`, `tuning.json`, `log/` | **lokaal, niet in git**: runtime-status en logboek |

---

## Een andere accu of andere sensoren

De entiteits-ID's staan bovenaan `service.py` (`PRICE`, `SOC`, `CAPE`, `LIME`, `CHGLIM`, `BATCH`, `PVP`, `HUIS`, `PVE`, `PRICE_HIST`, `MODE`) en `kpi.py` (`IMP`, `EXP`, `PVE`, `PALL`, `PMKT`). Pas ze daar aan, en ook in `ha/accu_sturing.yaml`.

- **Prijsbron:** de planner verwacht een attribuut `prices` met per uur `start` (ISO-tijd) en `all_in` (€/kWh incl. btw). `market` is optioneel en wordt anders afgeleid met `VAT`/`FIX`.
- **Ander apparaat:** de uitvoering zit volledig in de HA-automation `accu_sturing_uitvoeren`. Zolang die de drie standen kan vertalen naar jouw accu (laden met *N* W, stilstaan, zelfverbruik), hoeft de planner niet te veranderen. Zet capaciteit en vermogens in de helpers, en `CMAX` in `service.py`.
- **Zonnepanelen:** `TILT, AZ` in `service.py` (hellingshoek en azimut, waarbij −90 = oost) bepalen de instraling die bij Open-Meteo wordt opgevraagd. Daarbovenop corrigeert de planner met de verhouding gemeten/voorspeld van de laatste 14 dagen, dus `accu_pv_schaal` hoeft maar ruwweg te kloppen.
- **Tijdzone:** `TZ` in `service.py` en `kpi.py` (Europe/Amsterdam).
