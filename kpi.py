#!/usr/bin/env python3
"""KPI-service: rekent elke 5 min de prestaties van de accu uit de HA-recorder (alleen lezen) en schrijft ze naar sensor.accu_kpi.

Boekhouding per uur, chronologisch vanaf het eerste accu-uur (voorraad met kostprijs):
  laden c (AC): deel uit het net gp = min(c, import), rest zon sol = c - gp (die zon was anders teruggeleverd tegen marktprijs m).
      Kostprijs van wat erin gaat = gp*p + sol*m (p = all-in prijs). Opgeslagen energie = c*ETA_S.
  ontladen o (AC): onttrekt o/ETA_S uit de voorraad tegen de gemiddelde kostprijs; levert o*p aan vermeden import.
  GEREALISEERDE BESPARING = som over uren van (o*p - kostprijs van de onttrokken voorraad). Telt exact op over perioden.
  Wat nog in de accu zit staat apart (kWh en kostprijs): dat is nog niet verzilverd.
Tegenfeitelijk 'zonder accu': import_zonder = import - gp + o, export_zonder = export + sol."""
import sys, os, json, time, datetime as dt, traceback
from zoneinfo import ZoneInfo
HERE = os.environ.get('ACCU_HOME', os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import ha_client as ha_api

TZ = ZoneInfo('Europe/Amsterdam')
STATE = os.path.join(HERE, 'kpi_state.json')
A = 'sensor.anker_solix_solarbank_max_ac_513_'
IMP = ['sensor.electricity_meter_energy_consumption_tarif_1', 'sensor.electricity_meter_energy_consumption_tarif_2']
EXP = ['sensor.electricity_meter_energy_production_tarif_1', 'sensor.electricity_meter_energy_production_tarif_2']
CH, DIS = A + 'accu_laden_energie', A + 'accu_ontladen_energie'
PVE = 'sensor.garage_solaredge_se5k_energy'
SPW = A + 'solar_power'      # PV-ingang van de accu zelf (W, uurgemiddelde = kWh per uur)
PALL = 'sensor.frank_energie_prices_current_electricity_price_all_in_2'
PMKT = 'sensor.frank_energie_prices_current_electricity_market_price_2'
WEAR = 0.0336         # EUR per ontladen kWh, overschreven met de planner-aanname
ETA_S = 0.92          # aanname per richting (sqrt(0,85)); beinvloedt alleen de verdeling kostprijs/voorraad, niet de totalen over volledige cycli
FIRST_FALLBACK = 1797026400000   # eerste accu-uur (2026-12-11 22:00 UTC)


def gs(eid):
    r = ha_api.rest('/api/states/' + eid)[1]
    return r if isinstance(r, dict) else {}


def num_state(eid, default):
    try:
        v = float(gs(eid).get('state'))
        return v if (v > 0 or default is None) else default
    except Exception:
        return default


def stats(ids, days, typ):
    w = ha_api.WS()
    start = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
    return w.call('recorder/statistics_during_period', start_time=start, statistic_ids=ids, period='hour', types=[typ])['result']


def series(r, ids, key):
    out = {}
    for i in ids:
        for x in r.get(i, []):
            v = x.get(key)
            if v is not None:
                out[x['start']] = out.get(x['start'], 0.0) + v
    return out


def hours(first_ms):
    days = int((time.time() * 1000 - first_ms) / 86400000) + 3          # altijd vanaf de installatie (geen rollend venster)
    ch = stats([*IMP, *EXP, CH, DIS, PVE], days, 'change')
    pr = stats([PALL, PMKT], days, 'state')
    try: spw = stats([SPW], days, 'mean')
    except Exception: spw = {}
    return {'soc': {}, 'imp': series(ch, IMP, 'change'), 'exp': series(ch, EXP, 'change'), 'ch': series(ch, [CH], 'change'),
            'dis': series(ch, [DIS], 'change'), 'pv': series(ch, [PVE], 'change'),
            'sp': {t: v / 1000.0 for t, v in series(spw, [SPW], 'mean').items()}, 'p': series(pr, [PALL], 'state'), 'm': series(pr, [PMKT], 'state')}


def ledger(d, cap=7.0, lim=5.0):
    """-> ({uur_ms: record}, gemist). Ontbrekende prijs: laatste bekende prijs. Ontbrekende meter: uur overslaan (geteld)."""
    out, stock, cost, gemist, lastp, gst = {}, 0.0, 0.0, 0, None, 0.0   # gst: deel van de voorraad dat uit netstroom komt (door de sturing verplaatst)
    for t in sorted(set(d['ch']) | set(d['dis'])):
        if t in d['p']: lastp = (d['p'][t], d['m'].get(t, (d['p'][t] - 0.129) / 1.21))
        if lastp is None:
            gemist += 1; continue
        p, m = lastp
        nometer = t not in d['imp'] or t not in d['exp']
        if nometer: gemist += 1
        i, e = d['imp'].get(t, 0.0), d['exp'].get(t, 0.0)
        c, o = max(d['ch'].get(t, 0.0), 0.0), max(d['dis'].get(t, 0.0), 0.0)
        if c > 2.5 or o > 3.6: gemist += 1; c, o = min(c, 2.5), min(o, 3.6)   # onmogelijk uurverbruik (teller-sprong na bronuitval): afkappen en melden
        pvh = d['pv'].get(t)
        sol = c - min(c, max(i, 0.0))
        if pvh is not None: sol = min(sol, max(pvh, 0.0))
        spk = d.get('sp', {}).get(t)
        if spk is not None: sol = min(c, max(spk, 0.0 if nometer else c - min(c, max(i, 0.0))))                 # gemeten zonaanvoer van de accu zelf (geen afleiding uit de meter)
        elif nometer: sol = 0.0                                        # geen bewijs van zon: laden geldt als netstroom
        gp = c - sol
        stock += c * ETA_S; gst += gp * ETA_S; cost += gp * p + sol * m                # laden
        short = o / ETA_S - stock
        if short > 1e-9 and o > 0:                                  # ontladen meer dan de boekhouding kent: er is ongemeten lading geweest
            legit = min(short, 0.15 * o / ETA_S) if stock > 0.05 else 0.0   # kleine afwijking (rendement boven aanname): tegen gemiddelde kostprijs
            if stock < 0.5 * (o / ETA_S): gemist += 1               # alleen een echt gat telt als gemist uur
            rate = cost / stock if stock > 0.05 else p
            stock += short; cost += legit * rate + (short - legit) * p   # de rest is ongemeten lading: tegen de uurprijs, dus geen schijnwinst
        take = min(o / ETA_S, stock); basis = cost / stock * take if stock > 1e-9 else 0.0
        gf = min(1.0, gst / stock) if stock > 1e-9 else 0.0     # aandeel netstroom in wat nu ontladen wordt
        gst -= take * gf; stock -= take; cost -= basis                                # ontladen
        lost = 0.0
        sc = d.get('soc', {}).get(t)
        if sc is not None:                                          # voorraad kan nooit meer zijn dan de laadstand toelaat
            usable = max(sc - lim, 0.0) / 100 * cap + 0.5
            if stock > usable and stock > 1e-9:
                lost = cost * (stock - usable) / stock; cost -= lost; gst *= usable / stock; stock = usable   # verlies (rendement lager dan aangenomen) komt ten laste van de besparing
        out[t] = dict(i=i, e=e, c=c, o=o, pv=pvh, p=p, m=m, gp=gp, sol=sol, nm=nometer,
                      real=o * p - basis - lost - o / ETA_S * WEAR, real_g=(o * p - basis - lost - o / ETA_S * WEAR) * gf, bruto=o * p - basis - lost, stock=stock, cost=cost)
    return out, gemist


def period(L, t0, t1):
    r = dict(i=0, e=0, c=0, o=0, pv=0, pvn=0, ex_pv=0, gp=0, sol=0, real=0, cost=0, cost_nb=0, imp_cost=0, imp_cost_nb=0, imp_nb=0,
             gp_cost=0, dis_val=0, uren=0, stock=None, scost=None, bruto=0, real_g=0)
    for t in sorted(L):
        if not (t0 <= t < t1):
            continue
        h = L[t]; p, m = h['p'], h['m']
        ib, eb = max(h['i'] - h['gp'] + h['o'], 0.0), h['e'] + h['sol']
        if h.get('nm'): ib, eb = h['i'], h['e']                    # meter ontbreekt: geen tegenfeit berekenen
        r['i'] += h['i']; r['e'] += h['e']; r['c'] += h['c']; r['o'] += h['o']
        if h['pv'] is not None: r['pv'] += h['pv']; r['pvn'] += 1; r['ex_pv'] += h['e']
        r['gp'] += h['gp']; r['sol'] += h['sol']; r['real'] += h['real']; r['bruto'] += h['bruto']; r['real_g'] += h.get('real_g', 0.0); r['uren'] += 1
        r['cost'] += h['i'] * p - h['e'] * m; r['cost_nb'] += ib * p - eb * m
        r['imp_cost'] += h['i'] * p; r['imp_cost_nb'] += ib * p; r['imp_nb'] += ib
        r['gp_cost'] += h['gp'] * p; r['dis_val'] += h['o'] * p
        r['stock'], r['scost'] = h['stock'], h['cost']
    R = lambda v, n=2: None if v is None else round(v, n)
    k = {'uren': r['uren'], 'besparing_eur': R(r['real']) + 0.0 if r['uren'] else 0.0, 'besparing_bruto_eur': R(r['bruto']) + 0.0, 'besparing_sturing_eur': R(r['real_g']) + 0.0,
         'kosten_eur': R(r['cost']), 'kosten_zonder_accu_eur': R(r['cost_nb']),
         'import_kwh': R(r['i']), 'export_kwh': R(r['e']), 'laden_kwh': R(r['c']), 'ontladen_kwh': R(r['o']),
         'zon_in_accu_kwh': R(r['sol']), 'net_geladen_kwh': R(r['gp']),
         'voorraad_kwh': R(r['stock']), 'voorraad_kosten_eur': R(r['scost']),
         'gem_prijs_import': R(r['imp_cost'] / r['i'], 4) if r['i'] > .05 else None,
         'gem_prijs_zonder_accu': R(r['imp_cost_nb'] / r['imp_nb'], 4) if r['imp_nb'] > .05 else None,
         'gem_laadprijs_net': R(r['gp_cost'] / r['gp'], 4) if r['gp'] > .3 else None,
         'gem_ontlaadprijs': R(r['dis_val'] / r['o'], 4) if r['o'] > .3 else None}
    k['spreiding'] = R(k['gem_ontlaadprijs'] - k['gem_laadprijs_net'], 4) if k['gem_ontlaadprijs'] is not None and k['gem_laadprijs_net'] is not None else None
    # zon-eigen alleen als elk uur een zonwaarde heeft
    k['zon_eigen_pct'] = R(min(max(100 * (1 - r['ex_pv'] / r['pv']), 0), 100), 1) if r['pv'] > .5 else None
    return k


def load_state():
    try:
        st = json.load(open(STATE))
        if not isinstance(st, dict): raise ValueError
    except Exception:
        st = {}
    st.setdefault('log', {}); return st


def save_state(st):
    tmp = STATE + '.tmp'
    json.dump(st, open(tmp, 'w')); os.replace(tmp, STATE)


def forecast_log(d, st):
    """Eerste cyclus van elke lokale dag (niet in de eerste 10 min: dan is het plan nog van gisteren): voorspelling vastleggen."""
    now = dt.datetime.now(TZ); today = now.date().isoformat()
    if today not in st['log'] and (now.hour > 0 or now.minute >= 10):
        a = gs('sensor.accu_plan').get('attributes', {})
        if a.get('zon_vandaag_kwh') is not None:
            st['log'][today] = {'zon': a.get('zon_vandaag_kwh'), 'verbruik': a.get('verbruik_vandaag')}
    rows = []
    for day, f in sorted(st['log'].items())[-14:]:
        if day == today:
            continue
        s = dt.datetime.fromisoformat(day).replace(tzinfo=TZ); e = s + dt.timedelta(days=1)
        t0, t1 = int(s.timestamp() * 1000), int(e.timestamp() * 1000)
        pv = sum(v for t, v in d['pv'].items() if t0 <= t < t1)
        load = sum(d['imp'].get(t, 0) - d['exp'].get(t, 0) + d['pv'].get(t, 0) - d['ch'].get(t, 0) + d['dis'].get(t, 0)
                   for t in d['imp'] if t0 <= t < t1)
        rows.append({'dag': day, 'zon_voorspeld': f['zon'], 'zon_werkelijk': round(pv, 1),
                     'verbruik_voorspeld': f['verbruik'], 'verbruik_werkelijk': round(load, 1)})
    return rows


def cycle():
    st = load_state()
    first = st.get('first') or FIRST_FALLBACK
    d = hours(first)
    if d['ch'] and not st.get('first'):
        st['first'] = first = min(d['ch'])
    cap0 = num_state(A + 'battery_capacity', 7.0)
    plan0 = gs('sensor.accu_plan').get('attributes', {})
    global WEAR
    try: WEAR = float(plan0.get('slijtage', WEAR))
    except Exception: pass
    global ETA_S
    try:
        r = float(plan0.get('rendement'))
        if 0.5 <= r <= 1.0: ETA_S = r ** 0.5                       # gemini-2: buiten bereik (of negatief -> complex) negeren
    except Exception: pass
    socv = num_state(A + 'soc', None)
    if socv is not None:                                            # laatste meting per uur = laadstand aan het einde van dat uur
        hk = int(time.time() // 3600 * 3600 * 1000)
        st.setdefault('soc', {})[str(hk)] = socv
        for kk in sorted(st['soc'])[:-1500]: st['soc'].pop(kk, None)
    d['soc'] = {int(a): b for a, b in st.get('soc', {}).items()}
    L, gemist = ledger(d, cap0)
    now = dt.datetime.now(TZ)
    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    ms = lambda x: int(x.timestamp() * 1000)
    end = ms(now) + 3600_000
    per = {'dag': period(L, ms(day0), end),
           'gisteren': period(L, ms(day0 - dt.timedelta(days=1)), ms(day0)),
           'week': period(L, ms(day0 - dt.timedelta(days=6)), end),
           'maand': period(L, ms(day0 - dt.timedelta(days=29)), end),
           'totaal': period(L, first, end)}
    rows = forecast_log(d, st)
    plan = gs('sensor.accu_plan').get('attributes', {})
    ok = gs('binary_sensor.accu_planner_ok').get('state')
    cap = cap0
    soc = gs(A + 'soc').get('state')
    tot = per['totaal']
    # gemeten rendement: (ontladen + verandering in voorraad) / geladen, pas na minstens 3 volle capaciteiten doorvoer
    eff = None
    try:
        if tot['laden_kwh'] and tot['laden_kwh'] >= 3 * cap:
            dE = (float(soc) - float(st.get('soc_start', 5.0))) / 100 * cap
            eff = round((tot['ontladen_kwh'] + dE) / tot['laden_kwh'], 3)
    except Exception:
        eff = None
    attrs = {'perioden': per, 'voorraad_kwh': tot['voorraad_kwh'], 'rendement_gemeten': eff, 'voorspelling': rows,
             'sinds': dt.datetime.fromtimestamp(first / 1000, TZ).isoformat(), 'uren_gemist': gemist,
             'cycli_totaal': round((tot['ontladen_kwh'] or 0) / cap, 2), 'capaciteit_kwh': cap, 'planner_ok': ok,
             'dagen_sinds_vol': plan.get('dagen_sinds_vol'), 'actuatie_fout': plan.get('actuatie_fout'),
             'bijgewerkt': now.isoformat(timespec='seconds'), 'unit_of_measurement': '€', 'friendly_name': 'Accu KPI'}
    save_state(st)
    print(ha_api.rest('/api/states/sensor.accu_kpi', 'POST', {'state': per['week']['besparing_eur'], 'attributes': attrs})[0], flush=True)


if __name__ == '__main__':
    once = '--once' in sys.argv
    while True:
        try:
            cycle()
        except Exception:
            traceback.print_exc()
        if once:
            break
        time.sleep(300)
