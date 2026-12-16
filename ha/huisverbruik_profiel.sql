-- SQL-sensor 'Huisverbruik profiel' (sensor.huisverbruik_profiel)
-- Toevoegen via Instellingen > Apparaten > Integratie toevoegen > SQL. Kolom: dagen.
-- Attributen 'profiel' en 'dagtotalen' worden door de planner gelezen.
WITH d AS (
  SELECT s.start_ts ts, m.statistic_id id,
         s.sum - LAG(s.sum) OVER (PARTITION BY s.metadata_id ORDER BY s.start_ts) v
  FROM statistics s JOIN statistics_meta m ON m.id = s.metadata_id
  WHERE m.statistic_id IN ('sensor.electricity_meter_energy_consumption_tarif_1','sensor.electricity_meter_energy_consumption_tarif_2','sensor.electricity_meter_energy_production_tarif_1','sensor.electricity_meter_energy_production_tarif_2','sensor.garage_solaredge_se5k_energy','sensor.anker_solix_solarbank_max_ac_513_accu_ontladen_energie','sensor.anker_solix_solarbank_max_ac_513_accu_laden_energie')
    AND s.start_ts >= strftime('%s','now','-23 days') - 3600
), hh AS (
  SELECT ts,
         MAX(0, SUM(CASE WHEN id LIKE '%energy_consumption_tarif%' THEN v WHEN id LIKE '%energy_production_tarif%' THEN -v WHEN id = 'sensor.garage_solaredge_se5k_energy' THEN v WHEN id LIKE '%accu_ontladen%' THEN v WHEN id LIKE '%accu_laden%' THEN -v ELSE 0 END)) kwh,
         SUM(CASE WHEN id = 'sensor.garage_solaredge_se5k_energy' THEN 1 ELSE 0 END) haspv,
         SUM(CASE WHEN id LIKE '%energy_consumption_tarif%' THEN 1 ELSE 0 END) hasp1
  FROM d WHERE v IS NOT NULL GROUP BY ts HAVING haspv = 1 AND hasp1 = 2
), x AS (
  SELECT ts, kwh, CAST(strftime('%H', ts,'unixepoch','localtime') AS INTEGER) h, date(ts,'unixepoch','localtime') dag,
         CAST(strftime('%w', ts,'unixepoch','localtime') AS INTEGER) w
  FROM hh WHERE ts >= strftime('%s','now','-22 days')
), full AS (
  SELECT dag FROM x GROUP BY dag HAVING COUNT(*) >= 24
), r AS (
  SELECT h, kwh, ROW_NUMBER() OVER (PARTITION BY h ORDER BY kwh) rn, COUNT(*) OVER (PARTITION BY h) c
  FROM x WHERE dag IN (SELECT dag FROM full)
)
SELECT (SELECT COUNT(*) FROM full) AS dagen,
  (SELECT json_group_array(json_object('h', h, 'kwh', ROUND(m, 3))) FROM (SELECT h, AVG(kwh) m FROM r WHERE rn IN ((c+1)/2, (c+2)/2) GROUP BY h ORDER BY h)) AS profiel,
  (SELECT json_group_array(json_object('d', dag, 'w', w, 'kwh', ROUND(t, 2), 'avond', ROUND(a, 2))) FROM (SELECT dag, MIN(w) w, SUM(kwh) t, SUM(CASE WHEN h BETWEEN 17 AND 22 THEN kwh ELSE 0 END) a FROM x WHERE dag IN (SELECT dag FROM full) GROUP BY dag ORDER BY dag)) AS dagtotalen
