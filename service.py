#!/usr/bin/env python3
"""Accu-planner service: elke minuut een plan berekenen en als sensor.accu_plan naar Home Assistant schrijven.
HA voert uit (automation accu_sturing_uitvoeren). Is het plan ouder dan 5 minuten, dan valt HA terug op Zelfverbruik.
Alle tijden intern in UTC-uren (DST-veilig); lokale tijd alleen voor het verbruiksprofiel en dagindeling."""
import sys, os, re, json, time, math, hashlib, datetime as dt, urllib.request, traceback
from time import perf_counter as _perf      # monotone meetklok, los van de (in tests vervangbare) wandklok
from zoneinfo import ZoneInfo
ACCU_HOME = os.environ.get('ACCU_HOME', os.path.dirname(os.path.abspath(__file__)))
if ACCU_HOME not in sys.path: sys.path.insert(0, ACCU_HOME)
import numpy as np
from planner_core import Par, solve, decide, solve_snapshot, tie_break

ha_api = None                     # wordt pas in init_ha() gezet: importeren = geen netwerk, geen geheimen (tests geven een nep-ha_api)
def init_ha():
    """Enige plek met netwerk en token (ha_client: HA_URL/config.json + .token/HA_TOKEN); alleen vanuit __main__."""
    global ha_api
    import ha_client as h
    h.token()                     # faalt hier direct en duidelijk als er geen token is
    ha_api = h

def _code_version():
    h = hashlib.sha1()
    for f in ('planner_core.py', 'service.py'):
        with open(os.path.join(ACCU_HOME, f), 'rb') as fh: h.update(fh.read())
    return h.hexdigest()[:10]
CODE_VERSION = _code_version()    # bij import: de code die DIT proces draait (ook als het bestand later wijzigt)

TZ = ZoneInfo('Europe/Amsterdam'); UTC = dt.timezone.utc
CMAX = 2350.0   # apparaat meldt power_control max 2379 W (dynamisch): daaronder blijven met marge
ENT = 'sensor.accu_plan'
HEART = 'sensor.accu_plan_hartslag'
PRICE = 'sensor.frank_insights_electricity_price_now_all_in'
SOC = 'sensor.anker_solix_solarbank_max_ac_513_soc'
CAPE = 'sensor.anker_solix_solarbank_max_ac_513_battery_capacity'
LIME = 'number.anker_solix_solarbank_max_ac_513_discharge_limit'
CHGLIM = 'number.anker_solix_solarbank_max_ac_513_charging_limit'
BATCH = 'sensor.anker_solix_solarbank_max_ac_513_battery_charging_power'
PVP = 'sensor.garage_solaredge_se5k_power'
HUIS = 'sensor.huisverbruik_nu'
PVE = 'sensor.garage_solaredge_se5k_energy'
PRICE_HIST = 'sensor.frank_energie_prices_current_electricity_price_all_in_2'
STATE_FILE = os.path.join(ACCU_HOME, 'state.json')
K_DEFAULT = 0.00359
TILT, AZ = 30, -90
VAT, FIX = 1.21, 0.129            # all-in = markt*1.21 + vaste delen (energiebelasting + inkoopopslag)
GTI_MAX_AGE = 6 * 3600
FETCH_RETRY = 300      # na een mislukte externe call minstens zo lang wachten
FORCE = ('Sturing staat uit', 'Geen laadstand', 'Te weinig prijzen', 'Planner vond', 'Actuatiefout', 'Verbruiksprofiel', 'Geen accucap', 'Handmatig')
cache = {}
LAST = {}                       # laatste snapshot/oplossing van build_plan, voor het beslislogboek
TUNING_FILE = os.path.join(ACCU_HOME, 'tuning.json')
# sleutel: (default, min, max). standby: verlies/uur als fractie van de opgeslagen energie (gemeten 13-12: ~20 W bij 3,5 kWh);
# wacht_marge_kwh: EUR per kWh die wachten minimaal moet opleveren (0 = tie-break uit); wacht_hyst_kwh: extra marge om terug te schakelen (zie planner_core.tie_break)
TUNING_SCHEMA = {'laad_factor': (1.0, 0.5, 1.0),        # knijpt het commando-vermogen; NIET gebruiken voor rendement (gemini: apparaat volgt 97,7% van het commando, verlies zit in etac -> input_number.accu_rendement)
                 'standby': (0.005, 0.0, 0.05), 'wacht_marge_kwh': (0.02, 0.0, 0.2), 'wacht_hyst_kwh': (0.01, 0.0, 0.1)}
LOGDIR = os.path.join(ACCU_HOME, 'log')

def tuning():
    """tuning.json -> (effectieve waarden incl. defaults, fouten). Eén keer per cyclus lezen; fouten komen in het logboek, nooit stil."""
    vals = {k: v[0] for k, v in TUNING_SCHEMA.items()}; err = []
    try:
        with open(TUNING_FILE) as f: raw = json.load(f)
    except FileNotFoundError: raw = {}
    except Exception as e: raw = {}; err.append(f'tuning.json onleesbaar ({e}): defaults')
    if not isinstance(raw, dict): err.append(f'tuning.json moet een JSON-object zijn, niet {type(raw).__name__}: defaults'); raw = {}
    for k, x in raw.items():
        if k not in TUNING_SCHEMA: err.append(f'onbekende sleutel {k!r}'); continue
        try: x = float(str(x).replace(',', '.'))
        except ValueError: err.append(f'{k}={x!r} is geen getal'); continue
        lo, hi = TUNING_SCHEMA[k][1:]
        if not (lo <= x <= hi and math.isfinite(x)): err.append(f'{k}={x} buiten [{lo}, {hi}]'); continue
        vals[k] = x
    return vals, err

def mksnap(net, allin, pe, s0, par, lam, frac, full_at, hours, dbg, min_at=None):
    r = lambda v, n=5: [round(float(x), n) for x in v]
    return dict(par=par.args, net=r(net), prijs=r(allin), export=r(pe), s0=round(float(s0), 5), lam=round(float(lam), 5),
                frac=r(frac, 4), full_at=full_at, min_at=min_at, uren=[int(h) for h in hours], debug=dbg)

def retry(fn, *a, **k):
    for i in range(3):
        try: return fn(*a, **k)
        except Exception:
            if i == 2: raise
            time.sleep(1.5)

def st(e):
    s, d = retry(ha_api.rest, '/api/states/' + e)
    return d if s == 200 and isinstance(d, dict) else None

def num(e, default=None, max_age=None):
    d = st(e)
    try:
        v = float(d['state'])
        if max_age is not None:
            age = (dt.datetime.now(UTC) - dt.datetime.fromisoformat(d['last_updated'])).total_seconds()
            if age > max_age: return default
        return v if math.isfinite(v) else default
    except Exception: return default

def helper(e, default):
    v = num(e, None); return default if v is None else v

def cached(key, ttl, fn):
    now = time.time(); c = cache.get(key); bad = cache.get(key + '#fail')
    if c and now - c[0] < ttl: return c[1]
    if bad and now - bad < FETCH_RETRY:                      # net mislukt: niet elke minuut opnieuw proberen
        if c: return c[1]
        raise RuntimeError('recent mislukt: ' + key)
    try:
        v = fn(); cache[key] = (now, v); cache.pop(key + '#fail', None); return v
    except Exception:
        cache[key + '#fail'] = now
        if c: return c[1]
        raise

def age_of(key):
    c = cache.get(key); return None if not c else time.time() - c[0]

def local_dt(ts): return dt.datetime.fromtimestamp(ts, UTC).astimezone(TZ)

def read_state():
    try:
        with open(STATE_FILE) as f: return json.load(f)
    except Exception: return {}

def write_state(s):
    """Atomair: eerst volledig naar .tmp (fsync), dan pas vervangen; bij volle schijf blijft de oude state staan."""
    try:
        tmp = STATE_FILE + '.tmp'
        with open(tmp, 'w') as f: json.dump(s, f); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, STATE_FILE)
    except Exception: traceback.print_exc()

def _jong(now, t, sec=300):
    """Is t minder dan sec seconden geleden? Een klokstap terug (now < t) telt als NIET jong: geen bevroren dwell."""
    return 0 <= now - t < sec

def parse_prices(raw):
    """-> dict {UTC-uur-ts: (all_in, markt_exbtw)}; alleen plausibele numerieke waarden."""
    acc = {}
    for p in raw or []:
        try:
            a = float(p['all_in']); s = dt.datetime.fromisoformat(p['start'])
        except Exception: continue
        if not math.isfinite(a) or abs(a) > 2: continue
        try:
            m = float(p['market'])
            if not math.isfinite(m) or abs(m) > 2: raise ValueError
        except Exception: m = (a - FIX) / VAT
        h = int(s.timestamp() // 3600 * 3600)
        acc.setdefault(h, []).append((a, m))
    return {h: (sum(x[0] for x in v) / len(v), sum(x[1] for x in v) / len(v)) for h, v in acc.items()}

def coords():
    s, d = retry(ha_api.rest, '/api/config'); return d['latitude'], d['longitude']

def fetch_gti():
    lat, lon = cached('coords', 86400, coords)
    u = (f'https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&hourly=global_tilted_irradiance'
         f'&tilt={TILT}&azimuth={AZ}&past_days=14&forecast_days=3&timeformat=unixtime')
    j = json.load(urllib.request.urlopen(u, timeout=30))['hourly']
    g = {int(t): float(v) for t, v in zip(j['time'], j['global_tilted_irradiance']) if v is not None}
    if len(g) < 48: raise ValueError('te weinig forecastdata')
    return g

def stats(ids, days, typ):
    w = ha_api.WS()
    try:
        start = (dt.datetime.now(UTC) - dt.timedelta(days=days)).isoformat()
        return w.call('recorder/statistics_during_period', start_time=start, statistic_ids=ids, period='hour', types=[typ])['result']
    finally:
        try: w.s.close()
        except Exception: pass

def actual_pv():
    r = stats([PVE], 15, 'change').get(PVE, [])
    return {int(x['start'] // 1000): v for x in r if x.get('change') is not None and 0 <= (v := float(x['change'])) <= 5.0}

def last_full_ts():
    r = stats([SOC], 35, 'max').get(SOC, [])
    ts = [int(x['start'] // 1000) for x in r if x.get('max') is not None and float(x['max']) >= 99.5]
    return max(ts) if ts else None

def price_history():
    r = stats([PRICE_HIST], 9, 'state').get(PRICE_HIST, [])
    return [float(x['state']) for x in r if x.get('state') is not None and abs(float(x['state'])) <= 2]

def pv_model(now_ts, s):
    """-> (f(uur-ts)->kWh, bron, factor, vandaag_kwh, morgen_kwh)"""
    k = helper('input_number.accu_pv_schaal', K_DEFAULT)
    try: g = cached('gti', 1800, fetch_gti)
    except Exception: g = None
    ga = age_of('gti')
    if g is not None and ga is not None and ga > GTI_MAX_AGE: g = None
    try: act = cached('apv', 600, actual_pv)
    except Exception: act = {}
    if not g:   # terugval: gemiddelde werkelijke productie per uur van de dag
        by = {}
        for t, v in act.items(): by.setdefault(local_dt(t).hour, []).append(v)
        mean = {h: sum(v) / len(v) for h, v in by.items()}
        return (lambda ts: mean.get(local_dt(ts).hour, 0.0)), 'terugval', 1.0, None, None
    hnow = int(now_ts // 3600 * 3600)
    # per-dag verhouding werkelijk/voorspeld; mediaan over dagen negeert sensoruitval en uitschieters
    days = {}
    for t, a in act.items():
        if t < hnow and t in g:
            d = local_dt(t).date(); x = days.setdefault(d, [0.0, 0.0]); x[0] += a; x[1] += k * g[t]
    ratios = sorted(min(a / p, 2.0) for a, p in days.values() if p >= 1.0)
    if len(ratios) >= 3: r14 = min(max(ratios[len(ratios) // 2], 0.3), 1.6); s['pv_ratio'] = r14
    else: r14 = s.get('pv_ratio', 0.7)
    # vandaag tot nu: alleen voor de komende uren van vandaag, snel uitdovend
    rt = None
    d0 = local_dt(now_ts).replace(hour=0, minute=0, second=0, microsecond=0)
    ta = tp = 0.0
    live_ok = num(PVP, None) is not None
    for t, a in act.items():
        if t < hnow and t in g and local_dt(t).date() == d0.date(): ta += a; tp += k * g[t]
    if tp >= 0.5 and live_ok: rt = min(max(ta / tp, 0.2), 1.6)
    today = d0.date()
    def f(ts):
        h = int(ts // 3600 * 3600); r = r14
        if rt is not None and local_dt(h).date() == today and h >= hnow:
            r = r14 + (rt - r14) * 0.5 * (0.8 ** ((h - hnow) // 3600))
        return k * g.get(h, 0.0) * r
    d_ts = int(d0.timestamp()); d1 = int((d0 + dt.timedelta(days=1)).timestamp()); d2 = int((d0 + dt.timedelta(days=2)).timestamp())
    tot = lambda a, b: sum(f(t) for t in range(a, b, 3600))
    return f, 'voorspelling', r14, tot(d_ts, d1), tot(d1, d2)

def load_model():
    a = (st('sensor.huisverbruik_profiel') or {}).get('attributes', {})
    try:
        prof = a['profiel']; prof = json.loads(prof) if isinstance(prof, str) else prof
        dag = a['dagtotalen']; dag = json.loads(dag) if isinstance(dag, str) else dag
        pm = {int(x['h']): float(x['kwh']) for x in prof}
        tw = [float(x['kwh']) for x in dag if x['w'] not in (0, 6)]; te = [float(x['kwh']) for x in dag if x['w'] in (0, 6)]
        allv = tw + te; mall = sum(allv) / len(allv)
        sc = mall / max(sum(pm.get(h, 0) for h in range(24)), 1e-6)      # mediaan -> gemiddelde dag
        sh = lambda v: 1 + ((sum(v) / len(v)) / mall - 1) * len(v) / (len(v) + 6) if v else 1.0
        fwd, fwe = sh(tw), sh(te)
        av = sorted(float(x['avond']) for x in dag); avm = av[len(av) // 2]
        cv = sum(abs(x - avm) for x in av) / len(av) / avm if avm > 0 else 0.2
        fn = lambda ts: pm.get(local_dt(ts).hour, 0.6) * sc * (fwe if local_dt(ts).weekday() >= 5 else fwd)
        return fn, len(dag), cv
    except Exception:
        return (lambda ts: 0.6), 0, 0.2

NB_MODI = ('Uit', 'Slim', 'Vol')

def nachtbuffer(now_ts, hours, soc, lim, cap, cap_b, pv_td, pv_tm, modus=None, zon_drempel=None, pct=None):
    """Nachtbuffer: zorg dat de accu om 07:00 (lokaal) minstens pct% vol is, zodat handmatig verbruik overdag (airco) uit
    goedkope nachtstroom komt. 'Slim' slaat de nacht over als de zonverwachting voor die dag >= zon_drempel kWh is (dan vult de zon hem).
    -> (min_at [uurindex, kWh] of None, uitlegdict). Ontbrekende helper = 'Uit' (geen gedragswijziging)."""
    if modus is None: modus = (st('input_select.accu_nachtbuffer') or {}).get('state') or 'Uit'
    if zon_drempel is None: zon_drempel = helper('input_number.accu_nachtbuffer_zon', 4.0)
    if pct is None: pct = helper('input_number.accu_nachtbuffer_pct', 100.0)
    nb = dict(modus=modus, actief=False, reden='')
    if modus not in NB_MODI: nb['reden'] = f'onbekende modus {modus!r} → uit'; return None, nb
    if modus == 'Uit': nb['reden'] = 'uit'; return None, nb
    ln = local_dt(now_ts); doel = ln.replace(hour=7, minute=0, second=0, microsecond=0)
    if ln >= doel: doel = local_dt(int((doel + dt.timedelta(days=1)).timestamp()) + 7200).replace(hour=7, minute=0, second=0, microsecond=0)   # DST-veilig: via timestamp
    hk = int(doel.timestamp()) - 3600                       # SoC aan het EINDE van het uur 06:00-07:00
    zon = pv_td if doel.date() == ln.date() else pv_tm
    nb.update(doel=doel.strftime('%d-%m %H:%M'), zon_kwh=None if zon is None else round(zon, 1), zon_drempel=zon_drempel)
    if soc is None: nb['reden'] = 'geen laadstand'; return None, nb
    if hk not in hours: nb['reden'] = '07:00 valt nog buiten de bekende prijzen'; return None, nb
    if modus == 'Slim' and zon is not None and zon >= zon_drempel:
        nb['reden'] = f'zon verwacht {zon:.1f} kWh ≥ {zon_drempel:g}: zon vult de accu'; return None, nb
    pct = min(max(pct, lim), 100.0); kwh = min(max((pct - lim) / 100 * cap, 0.0), cap_b)
    nb.update(actief=True, doel_pct=round(pct), doel_kwh=round(kwh, 2), uur=hours.index(hk),
              reden='vol om 07:00' if modus == 'Vol' else f'zon verwacht {"?" if zon is None else f"{zon:.1f}"} kWh < {zon_drempel:g}')
    return [hours.index(hk), round(kwh, 4)], nb

def build_plan(s):
    now_ts = time.time()
    hnow = int(now_ts // 3600 * 3600)
    aan_st = (st('input_boolean.accu_sturing') or {}).get('state')
    if aan_st in ('on', 'off'): s['aan_laatst'] = aan_st == 'on'
    aan = aan_st == 'on' if aan_st in ('on', 'off') else bool(s.get('aan_laatst', False))   # r3-ops L1: HA start op -> laatste bekende stand
    ov = (st('input_select.accu_handmatig') or {}).get('state', 'auto')
    if ov not in ('auto', 'laden', 'vasthouden', 'zelfverbruik'): ov = 'auto'     # unavailable/unknown bij HA-start (gemini LOW)
    soc = num(SOC); cap = helper(CAPE, 7.0); lim = helper(LIME, 5.0); chg = helper(CHGLIM, 100.0)
    try: pmax = float(((st('number.anker_solix_solarbank_max_ac_513_power_control') or {}).get('attributes') or {}).get('max') or CMAX)
    except Exception: pmax = CMAX
    cw = min(helper('input_number.accu_laadvermogen', 2000.0), CMAX, max(pmax - 29, 0.0))
    eta = helper('input_number.accu_rendement', 0.85)
    aansch = helper('input_number.accu_aanschaf', 1340.0); cyc = helper('input_number.accu_cycli', 6000.0)
    fee = helper('input_number.accu_terugleverkosten', 0.0)
    marge = helper('input_number.accu_marge', 0.01); dw = helper('input_number.accu_max_ontladen', 2.4)
    ev = helper('input_number.accu_eindwaarde', 0.5)
    cap_b = cap * (min(chg, 100.0) - lim) / 100
    tun, tun_err = tuning(); LAST.update(tuning=tun, tuning_fout=tun_err)
    base = {'stand': 'zelfverbruik', 'vermogen_w': 0, 'reden': '', 'laaduren': [], 'ontlaaduren_lijst': []}
    attrs = {'rendement_bron': 'aanname', 'actuatie_fout': False}
    if cap_b < 0.5:
        base['reden'] = 'Geen accucapaciteit'; return base, attrs
    par = Par(cap_b=cap_b, eta=eta, aanschaf=aansch, cycli=cyc, cw=min(cw, CMAX) / 1000.0 * tun['laad_factor'], dw=dw, marge=marge, standby=tun['standby'])
    attrs.update(rendement=round(eta, 3), slijtage=round(par.wear, 4))
    if ov in ('laden', 'vasthouden', 'zelfverbruik') and not (ov == 'laden' and soc is not None and soc >= 99):
        base.update(stand=ov, reden='Handmatig', vermogen_w=int(cw // 50 * 50) if ov == 'laden' else 0)
    elif not aan: base['reden'] = 'Sturing staat uit'
    elif soc is None: base['reden'] = 'Geen laadstand'
    ph = parse_prices(((st(PRICE) or {}).get('attributes') or {}).get('prices'))
    hours = []; h = hnow
    while h in ph and len(hours) < 48: hours.append(h); h += 3600
    if len(hours) < 3 and not base['reden']: base['reden'] = 'Te weinig prijzen bekend'
    pvf, pvsrc, pvr, pv_td, pv_tm = pv_model(now_ts, s)
    lf, ndag, cv = load_model()
    if ndag < 7 and not base['reden']: base['reden'] = 'Verbruiksprofiel te kort'
    attrs.update(zon_bron=pvsrc, zon_factor=round(pvr, 2), zon_vandaag_kwh=None if pv_td is None else round(pv_td, 1),
                 zon_morgen_kwh=None if pv_tm is None else round(pv_tm, 1), profiel_dagen=ndag, voorspelfout=round(cv, 3),
                 speling=1.0, horizon_uren=len(hours))
    d0 = local_dt(now_ts).replace(hour=0, minute=0, second=0, microsecond=0); t0 = int(d0.timestamp())
    t1 = int((d0 + dt.timedelta(days=1)).timestamp()); t2 = int((d0 + dt.timedelta(days=2)).timestamp())
    attrs['verbruik_vandaag'] = round(sum(lf(t) for t in range(t0, t1, 3600)), 1)
    attrs['verbruik_morgen'] = round(sum(lf(t) for t in range(t1, t2, 3600)), 1)
    if len(hours) >= 3 and cap_b >= 0.5:
        allin = np.array([ph[t][0] for t in hours]); mkt = np.array([ph[t][1] for t in hours])
        attrs['spreiding'] = round(float(allin.max() - allin.min()), 3)
        pe = np.minimum(np.maximum(mkt - fee, -0.5), allin)
        net = np.array([lf(t) - pvf(t) for t in hours])
        try: hist = cached('phist', 3600, price_history)
        except Exception: hist = []
        ref = np.array(hist[-168:] if len(hist) > 24 else allin)
        lam = max(par.etad * float(np.quantile(ref, 0.75)) - par.wear, 0.0) * ev
        frac = np.ones(len(hours)); frac[0] = max((3600 - (now_ts - hnow)) / 3600, 0.1); frac_real = max((3600 - (now_ts - hnow)) / 3600, 0.03)
        s0 = 0.0 if soc is None else max((soc - lim) / 100 * cap, 0.0)
        # SoC-kalibratie: heeft de accu 25+ dagen niet 100% gehaald, plan dan zelf een volle lading in het goedkoopste haalbare uur
        if soc is not None and soc >= 99.5: s['last_full'] = now_ts
        if s.get('last_full') is None:
            try:
                lf_ = cached('lastfull', 3600, last_full_ts); s['last_full'] = lf_ if lf_ else s.setdefault('born', now_ts)     # onbekend: tel vanaf de eerste planner-run (installatie), niet vanaf een verzonnen datum
            except Exception: pass
        days_full = None if s.get('last_full') is None else (now_ts - s['last_full']) / 86400
        attrs['dagen_sinds_vol'] = None if days_full is None else round(days_full, 1)
        attrs['ooit_vol'] = s.get('last_full') is not None and s.get('last_full') != s.get('born')     # False: de teller telt vanaf de eerste run, de accu is nog nooit vol geweest
        sol = None; snap = None
        try: min_at, nb = nachtbuffer(now_ts, hours, soc, lim, cap, cap_b, pv_td, pv_tm)
        except Exception as e_:
            min_at, nb = None, dict(modus='?', actief=False, reden=f'fout in nachtbuffer: {type(e_).__name__}: {e_}'[:200])
            LAST['uitleg_fout'] = traceback.format_exc(limit=3)[-600:]
        attrs['nachtbuffer'] = nb
        dbg = dict(pv=[round(float(pvf(t)), 4) for t in hours], verbruik=[round(float(lf(t)), 4) for t in hours], soc=soc, cap=cap, lim=lim,
                   pv_bron=pvsrc, pv_factor=round(pvr, 3), voorspelfout=round(cv, 3), tuning=tun)
        if soc is not None:
            if days_full is not None and days_full >= 25 and chg >= 100 and now_ts - s.get('calib_end', 0) > 20 * 3600:
                for k in sorted(range(min(len(hours), 24)), key=lambda i: allin[i])[:6]:
                    fr_k = frac.copy(); fr_k[0] = frac_real if k == 0 else frac[0]
                    snap = mksnap(net, allin, pe, min(s0, cap_b), par, lam, fr_k, k, hours, dbg, min_at); LAST['snap'] = snap
                    x_ = _perf(); sol = solve_snapshot(snap); LAST['solver'] = dict(ms=round(1000 * (_perf() - x_), 1), ok=sol is not None, full_at=k)
                    if sol is not None:
                        attrs['kalibratie_uur'] = local_dt(hours[k]).hour
                        if k == 0 and not s.get('calib') and now_ts - s.get('calib_end', 0) > 20 * 3600: s['calib'] = now_ts
                        break
            if sol is None:
                snap = mksnap(net, allin, pe, min(s0, cap_b), par, lam, frac, None, hours, dbg, min_at); LAST['snap'] = snap
                x_ = _perf(); sol = solve_snapshot(snap); LAST['solver'] = dict(ms=round(1000 * (_perf() - x_), 1), ok=sol is not None)
        if sol is None:
            if not base['reden']: base['reden'] = 'Planner vond geen oplossing'
        else:
            surplus_kwh = np.maximum(-net, 0)
            pw = num(PVP, None); hw = num(HUIS, None)
            meas = None if pw is None or hw is None else max(pw - hw * 1000, 0.0)
            in_laden = s.get('stand') == 'laden'
            stand, vermogen, reden = decide(sol, frac[0], float(surplus_kwh[0]), meas, soc, lim, cw_w=cw, room_kwh=cap_b - min(s0, cap_b), in_laden=in_laden, surplus1_fc_kwh=float(surplus_kwh[1]) if len(surplus_kwh) > 1 else 0.0,
                                    in_zon=str(s.get('plan_reden_vorig', '')).startswith('Onverwacht zonoverschot'))
            s['plan_reden_vorig'] = reden
            # lopende kalibratie: doorladen tot 100% (max 4 uur), ongeacht uur- en restje-drempels
            if soc is not None and soc >= 99.5 and s.pop('calib', None): s['calib_end'] = now_ts
            if s.get('calib') and (now_ts - s['calib'] > 4 * 3600 or chg < 100 or (days_full is not None and days_full < 25)): s.pop('calib', None); s['calib_end'] = now_ts
            if s.get('calib') and soc is not None and soc >= 99:      # stall-uitgang: BMS stopt onder 99,5%
                if soc > s.get('calib_hi', 0): s['calib_hi'] = soc; s['calib_hi_t'] = now_ts
                elif now_ts - s.get('calib_hi_t', now_ts) > 900: s.pop('calib', None); s['calib_end'] = now_ts; s['last_full'] = now_ts     # BMS stopt hier: dit is voor het apparaat 'vol'
            if not s.get('calib'): s.pop('calib_hi', None); s.pop('calib_hi_t', None)
            if s.get('calib') and soc is not None and soc < 99.5:
                stand, vermogen, reden = 'laden', int(min(cw, CMAX) // 50 * 50), 'Kalibratie: accu volledig laden'
            grid_ch = np.maximum(sol['a'] - surplus_kwh * frac, 0)
            loc = [local_dt(t).hour for t in hours]
            attrs['laaduren'] = [x for x, g in zip(loc, grid_ch) if g > 0.05]
            attrs['ontlaaduren_lijst'] = [x for x, o in zip(loc, sol['o']) if o > 0.05]
            attrs['verwacht_kwh'] = round(float(sol['o'].sum()), 1)
            attrs['nodig_kwh'] = round(float(grid_ch.sum()), 1)
            last_ch = max([i for i, g in enumerate(grid_ch) if g > 0.05], default=None)
            attrs['doel_soc'] = round(lim + float(sol['s'][:last_ch + 1].max()) / cap * 100) if last_ch is not None else round(lim)
            attrs['zon_reserve_kwh'] = round(float(np.minimum(sol['a'], surplus_kwh * frac).sum()), 1)
            try:
                # uitleg: waarom deze stand? (alles per opgeslagen kWh, zodat de getallen direct vergelijkbaar zijn)
                p0 = float(allin[0]); v0 = float(sol['waarde'][0]); inzet = par.etad * (p0 - par.marge) - par.wear
                nxt = next(((local_dt(h).strftime('%d %H:00'), float(allin[i])) for i, (h, o) in enumerate(zip(hours, sol['o'])) if i > 0 and o > 0.05), None)
                attrs['waarde_bewaren'] = None if s0 < 0.05 else round(v0, 3); attrs['waarde_nu_inzetten'] = round(inzet, 3); attrs['prijs_nu'] = round(p0, 3)
                attrs['kosten_alt_ontladen'] = None if sol.get('alt_ontladen') is None else round(sol['alt_ontladen'], 3)
                attrs['kosten_alt_laden'] = None if sol.get('alt_laden') is None else round(sol['alt_laden'], 3)
                attrs['eerstvolgend_ontladen'] = None if nxt is None else f'{nxt[0]} @ {nxt[1]:.3f}'
                det = f'Een opgeslagen kWh: nu inzetten €{inzet:.2f}, bewaren ' + ('n.v.t. (accu leeg)' if s0 < 0.05 else f'€{v0:.2f}' + (' (incl. nachtbuffer-eis)' if nb.get('actief') else ''))
                if nxt: det += f'; eerstvolgend ontladen {nxt[0]} (€{nxt[1]:.2f})'
                if sol.get('alt_ontladen') is not None:
                    det += f'. Nu ontladen kost €{sol["alt_ontladen"]:.2f} extra over de planperiode' + ('' if sol.get('alt_ontladen_kwh') is None else f' (€{sol["alt_ontladen_kwh"]:.3f} per kWh)')
                attrs['wachtwinst_kwh'] = None if sol.get('alt_ontladen_kwh') is None else round(sol['alt_ontladen_kwh'], 4)
                if nb.get('actief'):
                    nb['kosten'] = None if sol.get('buffer_kosten') is None else round(sol['buffer_kosten'], 3)
                    nb['kosten_excl_marge'] = None if sol.get('buffer_kosten_excl_marge') is None else round(sol['buffer_kosten_excl_marge'], 3)
                    det += f". Nachtbuffer: {nb['doel_pct']}% om 07:00" + ('' if nb['kosten'] is None else f" (kost ~€{nb['kosten_excl_marge'] if nb.get('kosten_excl_marge') is not None else nb['kosten']:.2f} t.o.v. vrij plan)")
                attrs['reden_detail'] = det
            except Exception as e_:        # uitleg is bijzaak: nooit de stuurbeslissing laten vallen (review r3-ops M2)
                attrs['reden_detail'] = f'(uitleg mislukt: {type(e_).__name__})'; LAST['uitleg_fout'] = traceback.format_exc(limit=3)[-600:]
            # tie-break: wachten moet aantoonbaar loont zijn (voorspellingsfout, standby-schatting); bij een nagenoeg gelijke uitkomst nu inzetten
            decide_uit = (stand, vermogen, reden)
            stand, vermogen, reden, tb = tie_break(stand, vermogen, reden, sol, soc, lim, bool(s.get('calib')), tun['wacht_marge_kwh'], tun['wacht_hyst_kwh'], bool(s.get('tb_actief')))
            s['tb_actief'] = bool(tb['vuurt'] or (s.get('tb_actief') and not tb['toets'] and stand == 'zelfverbruik' and soc is not None and soc > lim + 1))   # lege accu = episode voorbij (r3-qa L2)
            LAST.update(snap=snap, sol=sol, decide_in=dict(frac0=float(frac[0]), surplus_fc_kwh=float(surplus_kwh[0]), surplus_meas_w=meas, soc=soc, lim=lim, room_kwh=float(cap_b - min(s0, cap_b)),
                                                         cw_w=float(cw), in_laden=in_laden, surplus1_fc_kwh=float(surplus_kwh[1]) if len(surplus_kwh) > 1 else 0.0), decide_ruw=decide_uit, tb=tb, calib=bool(s.get('calib')), plan=(stand, vermogen, reden))
            if not base['reden']:
                base.update(stand=stand, vermogen_w=vermogen, reden=reden)
    if not base['reden']: base['reden'] = 'Zelfverbruik'
    return base, attrs

MODE = 'select.anker_solix_solarbank_max_ac_513_operating_mode_device_runs_by_command_in_third_party_controlled'

def notify(nid, title, msg):
    """-> True als HA de melding aanvaardde (vlaggen pas zetten na succes); in --dry-run nooit schrijven."""
    if DRY: return False
    try:
        s_, _ = retry(ha_api.rest, '/api/services/persistent_notification/create', 'POST', {'title': title, 'message': msg, 'notification_id': nid})
        return s_ in (200, 201)
    except Exception: pass

def dismiss(nid):
    if DRY: return
    try: retry(ha_api.rest, '/api/services/persistent_notification/dismiss', 'POST', {'notification_id': nid})
    except Exception: pass

def apply_guards(base, attrs, s):
    """Actuatiecontrole, modus-controle, dwell en melding bij langdurig geforceerde stand. Muteert s."""
    now = time.time()
    soc = num(SOC)
    s['guard_ts'] = now
    last0, t0_ = s.get('stand'), s.get('t', 0)                          # FIX: wat wordt er na de dwell echt gecommandeerd?
    held = bool(last0 and base['stand'] != last0 and not any(base['reden'].startswith(x) for x in FORCE) and _jong(now, t0_))
    eff_stand = last0 if held else base['stand']
    # 1. actuatiecontrole: laadt de accu echt als wij 'laden' vragen? (constante sensoren verversen hun tijdstempel niet: geen max_age)
    if s.get('fault_until', 0) > now:
        eff_stand = 'zelfverbruik'
        base.update(stand='zelfverbruik', vermogen_w=0, reden='Actuatiefout: accu volgt het commando niet'); attrs['actuatie_fout'] = True
    elif eff_stand == 'laden':
        w_now = s.get('vermogen_w', base['vermogen_w']) if held else base['vermogen_w']
        # meetvenster opnieuw starten zodra het commando wezenlijk verandert (>30%): we toetsen alleen tegen een constant commando
        if s.get('laden_since') is None or abs(w_now - s.get('laden_w', w_now)) > 0.3 * max(w_now, s.get('laden_w', w_now), 1):
            s['laden_since'] = now; s['laden_soc'] = soc; s['laden_w'] = w_now
        bp = num(BATCH, None)
        # alleen toetsen als het apparaat al >4 min in third_party_control staat (een HA-herstart zet hem tijdelijk op self_consumption)
        mst = st(MODE) or {}
        try: m_age = now - dt.datetime.fromisoformat(mst.get('last_changed')).timestamp()
        except Exception: m_age = 0
        if mst.get('state') != 'third_party_control' or m_age < 240: s['laden_since'] = now; s['laden_soc'] = soc
        waited = now - s['laden_since']; w_ref = s.get('laden_w', w_now)
        no_power = waited > 240 and bp is not None and (soc is None or soc < 90) and bp < 0.5 * w_ref     # boven ~90% mag de accu afbouwen (taper)
        no_soc = waited > 420 and soc is not None and s.get('laden_soc') is not None and soc < 98 and soc < s['laden_soc'] + 0.5 and w_ref >= 800 and (s['laden_soc'] < 90 or bp is None or bp >= 0.5 * w_ref)   # r3-qa L5: boven 90% met afbouwend vermogen = BMS-taper, geen fout
        if no_power or no_soc:
            s['fault_until'] = now + 900; s['laden_since'] = None; eff_stand = 'zelfverbruik'
            base.update(stand='zelfverbruik', vermogen_w=0, reden='Actuatiefout: accu volgt het commando niet'); attrs['actuatie_fout'] = True
            notify('accu_actuatie', 'Accu-planner', 'De accu laadt niet zoals gevraagd (laadvermogen of laadstand beweegt niet na 4-7 min). Terug naar Zelfverbruik voor 15 minuten.')
    else:
        s['laden_since'] = None
    if s.get('fault_until') and s['fault_until'] <= now and s.pop('fault_until', None): dismiss('accu_actuatie')
    # 2. modus-controle: staat het apparaat in de modus die bij het plan hoort? (de executor corrigeert, wij melden als dat blijft mislukken)
    mode = (st(MODE) or {}).get('state')
    want = 'third_party_control' if eff_stand in ('laden', 'vasthouden') else 'self_consumption'
    if mode in ('self_consumption', 'third_party_control', 'custom_mode', 'dynamic_pricing') and mode != want:
        s.setdefault('mismatch_since', now)
        if now - s['mismatch_since'] > 300 and now - float(s.get('mismatch_notified') or 0) > 6 * 3600:      # r3-ops L4: elke 6 u opnieuw
            s['mismatch_notified'] = now if notify('accu_modus', 'Accu-planner', f'Het plan wil {want}, maar de accu staat al 5 minuten op {mode}. Controleer de Anker-integratie.') else s.get('mismatch_notified')
    else:
        s.pop('mismatch_since', None)
        if s.pop('mismatch_notified', None): dismiss('accu_modus')
    # 2b. tuning.json-fouten nooit stil: melding zolang ze bestaan
    if LAST.get('tuning_fout'):
        msg_ = 'tuning.json: ' + '; '.join(LAST['tuning_fout']) + ' (defaults gelden voor die sleutels)'
        if s.get('tuning_msg') != msg_ and notify('accu_tuning', 'Accu-planner', msg_): s['tuning_notified'] = True; s['tuning_msg'] = msg_
    elif s.pop('tuning_notified', None): dismiss('accu_tuning'); s.pop('tuning_msg', None)
    # 2c. laadt de accu terwijl het plan 'vasthouden' wil (device houdt een oud setpoint vast)? meld na 5 min >300 W
    bp2 = num(BATCH, None)
    if eff_stand == 'vasthouden' and bp2 is not None and bp2 > 300:
        s.setdefault('laad_ongevraagd_since', now)
        if now - s['laad_ongevraagd_since'] > 300 and now - float(s.get('laad_ongevraagd_notified') or 0) > 6 * 3600:
            if notify('accu_laadt_ongevraagd', 'Accu-planner', f'Het plan zegt vasthouden maar de accu laadt al 5 minuten met {bp2:.0f} W (modus {mode}). Controleer setpoint/Anker-integratie.'): s['laad_ongevraagd_notified'] = now
    else:
        s.pop('laad_ongevraagd_since', None)
        if s.pop('laad_ongevraagd_notified', None): dismiss('accu_laadt_ongevraagd')
    # 2d. prijzen voor morgen om 18:00 nog niet binnen -> geen nachtplanning mogelijk (r3-ops L3)
    ln_ = local_dt(now); morgen_eind = int((ln_.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=2)).timestamp())
    horizon_eind = now + 3600 * (attrs.get('horizon_uren') or 0)
    if ln_.hour >= 18 and attrs.get('horizon_uren') is not None and horizon_eind < morgen_eind - 3 * 3600:
        if not s.get('prijzen_notified') and notify('accu_prijzen', 'Accu-planner', 'De stroomprijzen voor morgen zijn om 18:00 nog niet binnen (Frank). Zonder prijzen plant de accu vannacht niets; hij blijft op Zelfverbruik.'):
            s['prijzen_notified'] = True
    elif s.pop('prijzen_notified', None): dismiss('accu_prijzen')
    # 3. dwell: minimaal 5 minuten tussen standwissels, behalve bij veiligheids- of uitreden
    last, t = s.get('stand'), s.get('t', 0)
    new = base['stand']
    forced = any(base['reden'].startswith(x) for x in FORCE)
    attrs['_guard'] = dict(vorige=last, sinds_s=None if not last else round(now - t), forced=forced, fout=bool(attrs.get('actuatie_fout')),
                           modus=mode, aangehouden=bool(last and new != last and not forced and _jong(now, t)))
    if last and new != last and not forced and _jong(now, t):
        base['stand'] = last; base['reden'] += ' (even aanhouden)'
        if last != 'laden': base['vermogen_w'] = 0
        elif s.get('vermogen_w'): base['vermogen_w'] = s['vermogen_w']
    elif new != last:
        s['stand'] = new; s['t'] = now
    s['vermogen_w'] = base['vermogen_w']
    # 4. melding als een geforceerde (niet-plannende) reden meer dan een uur duurt, behalve bewust uit/handmatig
    quiet = ('Sturing staat uit', 'Handmatig')
    if forced and not base['reden'].startswith(quiet):
        s.setdefault('forced_since', now)
        if now - s['forced_since'] > 3600 and not s.get('forced_notified'):
            if notify('accu_geforceerd', 'Accu-planner', f"De planner kan al een uur niet plannen: {base['reden']}. Modus van de accu nu: {mode or 'onbekend'}. "
                   f"(Bij 'unavailable'/'onbekend' houdt het apparaat zijn laatste setpoint vast; controleer de Anker-integratie.)"): s['forced_notified'] = True
    else:
        s.pop('forced_since', None)
        if s.pop('forced_notified', None): dismiss('accu_geforceerd')
    return base

def log_decision(plan_base, final, attrs, s):
    """Beslislogboek (JSONL per dag). Volledige regel (alle invoer + plan, genoeg om te herberekenen) bij wijziging of elke 15 min;
    anders een compacte regel. Bewaard 60 dagen, ouder dan 2 dagen gecomprimeerd."""
    try:
        os.makedirs(LOGDIR, exist_ok=True)
        now = time.time(); sn = LAST.get('snap'); sol = LAST.get('sol'); di = LAST.get('decide_in') or {}
        rec = dict(t=local_dt(now).isoformat(timespec='seconds'), v=CODE_VERSION, pid=os.getpid(), stand=final['stand'], w=final['vermogen_w'], reden=final['reden'],
                   plan_stand=plan_base['stand'], plan_reden=plan_base['reden'], soc=di['soc'] if 'soc' in di else num(SOC),
                   frac0=None if 'frac0' not in di else round(di['frac0'], 4), tb=LAST.get('tb'), guard=attrs.get('_guard'),
                   prijs_nu=attrs.get('prijs_nu'), bewaren=attrs.get('waarde_bewaren'), inzetten=attrs.get('waarde_nu_inzetten'),
                   alt_ontl=attrs.get('kosten_alt_ontladen'), alt_laden=attrs.get('kosten_alt_laden'), detail=attrs.get('reden_detail'))
        if LAST.get('tuning_fout'): rec['tuning_fout'] = LAST['tuning_fout']
        # sig zonder getallen (afronding in de redentekst is geen beslissing); plus altijd een volledig record in de eerste cyclus van elk uur
        sig = json.dumps([final['stand'], attrs.get('laaduren'), attrs.get('ontlaaduren_lijst'), re.sub(r'[0-9.,]+', '#', final['reden']), LAST.get('tuning')])   # tuning-wijziging = direct volledig record
        nieuw_uur = int(now // 3600) != int(s.get('log_full_t', 0) // 3600)
        if sn is not None and sol is None:      # geen oplossing: juist dit wil je kunnen herspelen (r3-qa M2)
            rec['volledig'] = dict(snapshot=sn, uit=None, solver=LAST.get('solver'), ctx=dict(calib=LAST.get('calib'), tuning=LAST.get('tuning')))
        elif sn is not None and sol is not None and (sig != s.get('log_sig') or nieuw_uur or now - s.get('log_full_t', 0) > 900):
            s['log_sig'] = sig; s['log_full_t'] = now
            rec['volledig'] = dict(snapshot=sn, uit=dict(a=[round(float(x), 4) for x in sol['a']], o=[round(float(x), 4) for x in sol['o']],
                                   s=[round(float(x), 4) for x in sol['s']], g=[round(float(x), 4) for x in sol['g']], waarde=[round(float(x), 4) for x in sol['waarde']],
                                   obj=round(float(sol['obj']), 4), alt_ontladen=sol.get('alt_ontladen'), alt_laden=sol.get('alt_laden'),
                                   alt_ontladen_kwh=sol.get('alt_ontladen_kwh'), probe_status=sol.get('probe_status'), o0_eff=sol.get('o0_eff'), o0_max=sol.get('o0_max'), a0_max=sol.get('a0_max')),
                                   decide_in=LAST.get('decide_in'), decide_ruw=LAST.get('decide_ruw'), decide_uit=LAST.get('plan'),
                                   ctx=dict(calib=LAST.get('calib'), tuning=LAST.get('tuning')), solver=LAST.get('solver'), attrs={k: attrs.get(k) for k in
                                   ('nachtbuffer', 'zon_vandaag_kwh', 'zon_morgen_kwh', 'verbruik_vandaag', 'verbruik_morgen', 'spreiding', 'dagen_sinds_vol', 'laaduren', 'ontlaaduren_lijst', 'doel_soc')})
        write_record(rec, now)
        if now - s.get('log_rot_t', 0) > 6 * 3600:
            s['log_rot_t'] = now
            if not DRY: rotate_logs(LOGDIR, now)
    except Exception: traceback.print_exc()

DRY = False                        # --dry-run: lezen uit HA en beslissen, maar niets naar HA, state.json of het logboek schrijven
def _clean(x):
    """NaN/inf zijn geen geldige JSON: vervang door None (recursief)."""
    if isinstance(x, float): return x if math.isfinite(x) else None
    if isinstance(x, dict): return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)): return [_clean(v) for v in x]
    return x

def write_record(rec, now=None):
    rec = _clean(rec)
    if DRY: print(json.dumps(rec, ensure_ascii=False)); return
    now = time.time() if now is None else now; os.makedirs(LOGDIR, exist_ok=True)
    with open(f'{LOGDIR}/decisions-{local_dt(now).strftime("%Y-%m-%d")}.jsonl', 'a') as f: f.write(json.dumps(rec, separators=(',', ':'), allow_nan=False) + '\n')

def rotate_logs(logdir, now, gz_na_dagen=2, weg_na_dagen=60):
    """Pure bestandsfunctie (direct testbaar): .jsonl ouder dan gz_na_dagen -> .gz; .gz ouder dan weg_na_dagen -> weg."""
    import gzip, shutil
    for n in os.listdir(logdir):
        pth = os.path.join(logdir, n); age = (now - os.path.getmtime(pth)) / 86400
        if n.endswith('.jsonl') and age > gz_na_dagen:
            with open(pth, 'rb') as a, gzip.open(pth + '.gz', 'wb') as b: shutil.copyfileobj(a, b)
            os.remove(pth)
        elif n.endswith('.gz') and age > weg_na_dagen: os.remove(pth)

def _crash_pad(): return os.path.join(os.path.dirname(STATE_FILE), 'crash.json')     # naast state.json (tests leiden STATE_FILE om)
NETFOUT = (OSError, TimeoutError, ConnectionError)          # HA/netwerk onbereikbaar: dan meldt HA's eigen watchdog, wij kunnen toch niet posten

def _crash_lees():
    try:
        with open(_crash_pad()) as f: c = json.load(f)
        return c if isinstance(c, dict) else {}
    except Exception: return {}

def _crash_schrijf(c):
    if DRY: return
    try:
        tmp = _crash_pad() + '.tmp'
        with open(tmp, 'w') as f: json.dump(c, f)
        os.replace(tmp, _crash_pad())
    except Exception: pass

def _waar(e):
    fr = traceback.extract_tb(e.__traceback__)
    return f'{fr[-1].filename.rsplit("/", 1)[-1]}:{fr[-1].lineno}' if fr else '?'

def cycle():
    """Eén cyclus; mislukt hij (HA weg, POST-fout, kapotte invoer), dan staat er tóch een record met de fout in het logboek.
    Codefouten (geen netwerkfout) >= 3x binnen 30 min -> HA-melding 'accu_crash'; bij herstel wordt die bijgewerkt, niet gewist (review r3-ops M1).
    De teller staat in crash.json, zodat een herstart door systemd hem niet wist."""
    now = time.time()
    try: b = _cycle()
    except Exception as e:
        tb_ = traceback.format_exc(limit=4)
        try: write_record(_clean(dict(t=local_dt(now).isoformat(timespec='seconds'), v=CODE_VERSION, pid=os.getpid(), fout=tb_[-800:],
                                      snapshot=LAST.get('snap'), decide_in=LAST.get('decide_in'))))
        except Exception: pass
        if not isinstance(e, NETFOUT):
            c = _crash_lees(); ts_ = [t for t in c.get('ts', []) if now - t < 1800] + [now]
            c.update(ts=ts_[-50:], eerste=c.get('eerste') or now, laatste=now, fout=f'{type(e).__name__}: {e}'[:200],
                     waar=_waar(e))
            if len(ts_) >= 3 and not c.get('gemeld'):
                c['gemeld'] = notify('accu_crash', 'Accu-planner: fout in de code',
                                     f"De planner faalt sinds {local_dt(c['eerste']).strftime('%d-%m %H:%M')} ({len(ts_)}x in 30 min): {c['fout']} ({c['waar']}). "
                                     'De accu valt na 5 minuten terug op Zelfverbruik.')
            _crash_schrijf(c)
        raise
    c = _crash_lees()
    if c:
        if c.get('gemeld'):
            notify('accu_crash', 'Accu-planner: fout verholpen',
                   f"De planner faalde van {local_dt(c['eerste']).strftime('%d-%m %H:%M')} tot {local_dt(c['laatste']).strftime('%H:%M')} "
                   f"({c['fout']}, {c['waar']}); werkt weer sinds {local_dt(now).strftime('%H:%M')}. Deze melding mag je wegklikken.")
        if not DRY:
            try: os.remove(_crash_pad())
            except Exception: pass
    return b

def vol_eenmalig(s, now):
    """Nachtbuffer 'Vol' is eenmalig (review r3-econ MEDIUM-1: vergeten kost tot ~€260/jr): onthoud het eerste 07:00-doel na het kiezen
    van Vol; is dat moment voorbij, zet de keuze terug op Slim en meld het."""
    try: modus = (st('input_select.accu_nachtbuffer') or {}).get('state')
    except Exception: return
    if modus != 'Vol': s.pop('vol_tot', None); return
    if 'vol_tot' not in s:
        ln = local_dt(now); d = ln.replace(hour=7, minute=0, second=0, microsecond=0)
        if ln >= d: d = local_dt(int((d + dt.timedelta(days=1)).timestamp()) + 7200).replace(hour=7, minute=0, second=0, microsecond=0)
        s['vol_tot'] = int(d.timestamp()); return
    if now >= s['vol_tot'] + 300 and not DRY:
        try: ok, _ = retry(ha_api.rest, '/api/services/input_select/select_option', 'POST', {'entity_id': 'input_select.accu_nachtbuffer', 'option': 'Slim'})
        except Exception: return
        if ok in (200, 201):
            s.pop('vol_tot', None)
            notify('accu_nachtbuffer', 'Accu nachtbuffer', 'Vol was eenmalig en staat weer op Slim (vol laden in de zomer kost ~€1,25 per dag).')

def _cycle():
    LAST.clear()
    s = read_state()
    dg_ = time.time() - s.get('guard_ts', time.time())
    if dg_ > 150 or dg_ < 0:       # uitval of klokstap terug: verouderde timers/vlaggen weg vóór build_plan ze leest
        for k_ in ('laden_since', 'mismatch_since', 'forced_since', 'calib_hi', 'calib_hi_t', 'laad_ongevraagd_since', 'tb_actief'): s.pop(k_, None)
    vol_eenmalig(s, time.time())
    base, attrs = build_plan(s)
    plan_base = dict(base)
    base = apply_guards(base, attrs, s)
    log_decision(plan_base, base, attrs, s)
    attrs.pop('_guard', None)
    if DRY: return base
    write_state(s)
    keep = {k: attrs[k] for k in ('laaduren', 'ontlaaduren_lijst') if attrs.get(k)}      # base mag de berekende uren niet met lege lijsten overschrijven
    attrs.update(base); attrs.update(keep); attrs.update(friendly_name='Accu plan', icon='mdi:calendar-clock')
    st_, _ = retry(ha_api.rest, '/api/states/' + ENT, 'POST', {'state': base['stand'], 'attributes': attrs})
    if st_ not in (200, 201): raise RuntimeError(f'POST sensor.accu_plan gaf {st_}')
    # hartslag: state verandert elke minuut, zodat HA aan last_updated ziet dat het plan vers is
    h_, _ = retry(ha_api.rest, '/api/states/' + HEART, 'POST', {'state': str(int(time.time())), 'attributes': {'friendly_name': 'Accu plan hartslag', 'icon': 'mdi:heart-pulse', 'unit_of_measurement': 's'}})
    if h_ not in (200, 201): raise RuntimeError(f'POST hartslag gaf {h_}')
    return base

if __name__ == '__main__':
    init_ha(); DRY = '--dry-run' in sys.argv
    once = '--once' in sys.argv or DRY
    fails = 0
    while True:
        t0 = time.time()
        try:
            b = cycle(); fails = 0
            print(dt.datetime.now(TZ).strftime('%H:%M:%S'), b['stand'], b['vermogen_w'], b['reden'], flush=True)
        except Exception:
            fails += 1; traceback.print_exc(); sys.stderr.flush()
            if fails >= 30: sys.exit(1)       # systemd start ons schoon opnieuw
        if once: break
        time.sleep(max(5, 60 - (time.time() - t0)))
