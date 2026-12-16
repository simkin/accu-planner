# Antigravity Second-Opinion Review — Accu-planner & Vault13 UI (2026-12-15)

**Live state checked on 2026-12-15 ~14:10 CET:**
- `accu-planner.service`: active (`CODE_VERSION 837db69c95`, deployed 2026-12-15 07:55, with `nachtbuffer`).
- `accu-kpi.service`: active (up since 2026-12-14 16:17).
- Live tests (`python3 -m unittest discover -s /root/accu-planner/tests`): 111/111 pass.
- HA `input_select.accu_nachtbuffer` = `Slim` (`zon` = `4.0`, `pct` = `100.0`), `input_number.accu_cycli` = `10000.0` (`slijtage` = `0.0202 €/kWh`).
- `vault13-ui.js` deployed on HA (`/config/www/community/vault13-ui/vault13-ui.js`): built `2026-12-12 15:47` (predates `nachtbuffer`).

## Findings (Do NOT consider Round 3 / deployment complete yet)

### 1. HIGH — Live `service.py` (`837db69c95`) crashes with `TypeError` during `nachtbuffer` nights
- **Where:** `/root/accu-planner/service.py:387` (`f'... (€{sol["alt_ontladen_kwh"]:.3f} per kWh)'`) + `/root/accu-planner/planner_core.py:88-96`.
- **Why:** `alt_ontladen` is solved on the remaining hour fraction (`frac[0]`), while `alt_ontladen_kwh` probes a full hour (`frac[0] = 1.0`). With `min_at` (`nachtbuffer`) or `full_at`, the full-hour counterfactual `z1` (or `b1`) can become infeasible (`None`) while `z` succeeds, leaving `alt_ontladen` as a float and `alt_ontladen_kwh` as `None`. Formatting `None` with `:.3f` raises `TypeError`.
- **Verified reproduction:** Running `/tmp/claude-0/s/147429818656/scratchpad/r3-qa/nacht_sim.py /root/accu-planner Slim 02:00 10 360` (and `Vol`) reproduces **6 crashed cycles** (`03:11–03:12`, `04:13–04:14`, `05:11–05:12`). It has not fired in production yet only because SoC has stayed at 3–5% since 2026-12-14 05:43; tonight (`2026-12-16 02:00–06:00`) will be the first live `nachtbuffer` charge.
- **Fix:** Guard `sol.get('alt_ontladen_kwh') is not None` in `service.py:387` (and check whether `b1`/`z1` should relax/handle `min_at` or skip `alt_ontladen_kwh` cleanly when infeasible). Add `nacht_sim` regression test to `/root/accu-planner/tests/`.

### 2. HIGH/MEDIUM — Vault13 Dashboard has no UI or controls for `nachtbuffer`
- **Where:** `/root/vault13-ui/src/10-model.js`, `20-screens.js` (`screenAccuMonitor`), `23-viz.js` (`screenAccu2`), deployed at `/config/www/community/vault13-ui/vault13-ui.js` (last built `2026-12-12 15:47`).
- **Gap:** `packages/accu_sturing.yaml` and `sensor.accu_plan` already expose `input_select.accu_nachtbuffer` (`Uit`/`Slim`/`Vol`), `input_number.accu_nachtbuffer_zon`, `input_number.accu_nachtbuffer_pct`, and `attributes.nachtbuffer`, and `Slim` (`100%` target) is active right now — yet Vault13's `Thuisaccu` page has no switch/status/cost indicator for it (leaving the user blind and unable to toggle `Uit / Slim / Vol` from the dashboard).
- **Fix:** Add `nachtbuffer` controls (`Uit / Slim / Vol` + active status/target/extra cost `kosten`) to `screenAccu2` (and `accu-monitor` / `30-app.js` demo), update canvas if applicable, rebuild, deploy, and bump resource version.

### 3. MEDIUM — `nachtbuffer` cost framing & baseline mismatch (`buffer_sim.py` vs live LP)
- **Observation:** `buffer_sim.py` compared `nachtbuffer` against naive `zelfverbruik` (no night charging at all, perfect solar hindsight, no standby loss), yielding `-€5/yr` (`+€8` winter). Compared against the actual LP planner (`Uit`), live `sensor.accu_plan` on 2026-12-15 14:08 shows `Slim` (`100%`) forcing `7.3 kWh` grid charging tonight at **`buffer_kosten = €0.161` extra for one night** (9.9 ct spread is below break-even after 85% round-trip + wear + standby).
- **Action for econ:** Finish the `r3-econ` comparison against the **LP planner** (not naive `zelfverbruik`) with standby loss, realistic forecasts, and both `pct=100` vs lower buffer targets (`50%`/`75%`) so the user sees the true delta of `Slim`.

### 4. MEDIUM — Four Round-3 QA defects already reproduced in `r3-qa` are not yet fixed in production
From `/tmp/claude-0/s/147429818656/scratchpad/r3-qa/ap/tests/test_r3_qa.py` (4 `@expectedFailure` tests):
1. **Calibration CV-taper false actuation fault (`service.py:444`):** Above 90% SoC at ~400 W taper, +1% integer SoC takes ~10.5 min (> 420 s `no_soc` window), causing false `Actuatiefout` if the measurement window starts >90% (after HA restart / >150 s gap / retry).
2. **`mismatch_notified` set before `notify()` succeeds (`service.py:458`):** Unlike lines 466, 473, and 495, line 458 sets the flag even if HA rejects the notification.
3. **`tb_actief` persists across empty-battery episodes (`service.py:396`):** Remains `True` through `Accu leeg` / `Duur uur` / `Zon laadt` until the next `vasthouden` probe, even days later.
4. **Unexpected solar surplus chattering at 300 W (`planner_core.py:129`):** `m >= sf + 300` has no hysteresis, flipping every 5-minute dwell on fluctuating cloud cover.
- Also incorporate the passing mutation-gap tests from `test_r3_qa.py` into `/root/accu-planner/tests/`.

### 5. LOW — Minor docs & KPI accounting drift
- `/root/accu-planner/review/STATUS-ronde3.md` is stale: still describes `06270daa3e` and `6000` cycles (`€0.034/kWh`), while live is `837db69c95` and `10000` cycles (`€0.0202/kWh`).
- `/root/accu-planner/kpi.py:110` computes wear as `o * WEAR` (per AC discharged kWh) instead of `(o / ETA_S) * WEAR` (per stored kWh, as `planner_core.py:33` models `wear / etad`), undercounting wear in `sensor.accu_kpi` by ~8%.
