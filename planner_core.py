"""Accu-planner kern: receding-horizon LP. Alles in kWh per uur (= kW). Geen I/O.

Model per uur t:  net = last - zon.  Accu-AC-ingang a (<= cw), AC-uitgang o (<= min(dw, max(net,0)), nooit export),
netuitwisseling g = net + a - o  (>0 import tegen pa, <0 export tegen pe), opgeslagen energie s (0..cap).
s_t = (1 - standby*frac_t)*s_(t-1) + etac*a - o/etad  (standby: verlies in rust, fractie per uur). Kosten = import*pa - export*pe + wear * (o/etad).  Eindwaarde lam per opgeslagen kWh.
"""
import numpy as np, scipy.sparse as sp
from scipy.optimize import linprog


class Par:
    def __init__(self, cap_b=6.65, eta=0.85, aanschaf=1340.0, cycli=6000.0, cw=2.4, dw=2.4, marge=0.0, standby=0.0):
        self.cap_b = cap_b
        self.etac = self.etad = float(np.sqrt(eta))
        self.eta = eta
        self.wear = aanschaf / (cycli * cap_b)
        self.marge = marge
        self.cw = cw
        self.dw = dw
        self.standby = standby          # verlies in rust, fractie van de opgeslagen energie per uur (gemeten ~0,005)
        self.args = dict(cap_b=cap_b, eta=eta, aanschaf=aanschaf, cycli=cycli, cw=cw, dw=dw, marge=marge, standby=standby)


def solve(net, pa, pe, s0, par, lam, frac=None, full_at=None, min_at=None, o0_min=None, a0_min=None, a0_fix=None, o0_fix=None):
    """net/pa/pe: arrays per uur (uur 0 = lopend uur). frac[0] = resterende fractie van het lopende uur.
    Retourneert dict a,o,s (kWh per uur, voor uur 0 in kWh over de resterende fractie)."""
    net = np.asarray(net, float); pa = np.asarray(pa, float); pe = np.asarray(pe, float)
    m = len(net)
    frac = np.ones(m) if frac is None else np.asarray(frac, float)
    netf = net * frac                      # energie in het (deel)uur
    nv = 5 * m                             # a, o, gi, ge, s
    c = np.zeros(nv)
    c[2 * m:3 * m] = pa; c[3 * m:4 * m] = -pe; c[m:2 * m] = par.wear / par.etad + par.marge
    c[5 * m - 1] -= lam
    I = sp.identity(m, format='csr'); Z = sp.csr_matrix((m, m))
    A1 = sp.hstack([-I, I, I, -I, Z])
    D = sp.identity(m, format='csr') - (sp.diags(1.0 - par.standby * frac[1:], -1, shape=(m, m), format='csr') if m > 1 else 0)
    A2 = sp.hstack([-par.etac * I, (1 / par.etad) * I, Z, Z, D])
    A = sp.vstack([A1, A2]).tocsr()
    s0 = min(max(float(s0), 0.0), par.cap_b)
    b = np.concatenate([netf, np.zeros(m)]); b[m] += (1.0 - par.standby * frac[0]) * s0
    ub = np.full(nv, np.inf)
    ub[0:m] = par.cw * frac
    ub[m:2 * m] = np.minimum(par.dw * frac, np.maximum(netf, 0))
    ub[4 * m:5 * m] = par.cap_b
    lb = np.zeros(nv)
    if full_at is not None and 0 <= full_at < m:
        lb[4 * m + full_at] = par.cap_b * 0.995        # SoC-kalibratie: op dit uur vol (100%)
    if min_at is not None and 0 <= int(min_at[0]) < m:
        # nachtbuffer: op het einde van uur k minstens kwh opgeslagen; begrensd op wat fysiek nog haalbaar is (nooit onoplosbaar)
        k = int(min_at[0]); r = s0
        for t in range(k + 1): r = min((1.0 - par.standby * frac[t]) * r + par.etac * par.cw * frac[t], par.cap_b)
        lb[4 * m + k] = max(lb[4 * m + k], min(float(min_at[1]), r - 0.01, par.cap_b * 0.995), 0.0)
    if o0_min is not None: lb[m] = min(o0_min, ub[m])       # tegenfeitelijk: wat kost het om nu te ontladen?
    if a0_min is not None: lb[0] = min(a0_min, ub[0])       # tegenfeitelijk: wat kost het om nu te laden?
    if a0_fix is not None: lb[0] = ub[0] = min(max(a0_fix, 0.0), ub[0])   # tegenfeit: geen gelijktijdig laden/ontladen (zelfverbruik doet dat nooit)
    if o0_fix is not None: lb[m] = ub[m] = min(max(o0_fix, 0.0), ub[m])
    bounds = np.column_stack([lb, ub])
    res = linprog(c, A_eq=A, b_eq=b, bounds=bounds, method='highs', options={'time_limit': 10})
    if res.status != 0:
        return None
    x = res.x
    # schaduwprijs: wat is 1 extra opgeslagen kWh aan het begin van uur t waard (EUR/kWh)? = -d(kosten)/d(b) van de opslagbalans
    try: waarde = -np.asarray(res.eqlin.marginals)[m:2 * m]
    except Exception: waarde = np.zeros(m)
    return dict(a=x[0:m], o=x[m:2 * m], s=x[4 * m:5 * m], g=x[2 * m:3 * m] - x[3 * m:4 * m], obj=res.fun, waarde=waarde,
                o0_max=float(ub[m]), a0_max=float(ub[0]))


def solve_snapshot(sn):
    """Eén codepad voor live, replay en tests: snapshot (JSON-vriendelijk dict) -> oplossing + tegenfeiten."""
    par = Par(**sn['par'])
    f = lambda k: np.asarray(sn[k], float)
    args = (f('net'), f('prijs'), f('export'), sn['s0'], par, sn['lam'], f('frac'))
    kw = dict(full_at=sn.get('full_at'), min_at=sn.get('min_at'))
    sol = solve(*args, **kw)
    if sol is None: return None
    sol['buffer_kosten'] = None; sol['buffer_kosten_excl_marge'] = None
    if sn.get('min_at') is not None:     # wat kost de nachtbuffer t.o.v. het vrije plan (EUR, incl. eindwaarde)?
        vrij = solve(*args, full_at=sn.get('full_at'))
        if vrij is not None:
            sol['buffer_kosten'] = max(float(sol['obj'] - vrij['obj']), 0.0)
            sol['buffer_kosten_excl_marge'] = max(sol['buffer_kosten'] - par.marge * float(sol['o'].sum() - vrij['o'].sum()), 0.0)   # marge is planningsveiligheid, geen echte kost
    sol['alt_ontladen'] = None; sol['alt_laden'] = None; sol['alt_ontladen_kwh'] = None; sol['o0_eff'] = None
    f0 = float(f('frac')[0]); s0 = min(max(float(sn['s0']), 0.0), par.cap_b)
    # Nu ontladen = wat 'zelfverbruik' doet: leveren wat de meter vraagt, nooit tegelijk van het net bijladen; en alleen wat er fysiek is.
    o_eff = min(sol['o0_max'], par.etad * (1.0 - par.standby * f0) * s0)
    sol['o0_eff'] = o_eff
    if o_eff > 0.02:
        z = solve(*args, **kw, o0_min=o_eff, a0_fix=0.0)
        if z is not None:
            sol['alt_ontladen'] = max(z['obj'] - sol['obj'], 0.0)                    # EUR extra kosten t.o.v. plan, over de hele planperiode
    # Maat voor de tie-break: vaste probe van een HEEL uur (frac[0]=1), zodat de uitkomst niet afhangt van de minuut in het uur (review r2: 0,026 -> 0,018 binnen één uur)
    fr1 = f('frac').copy(); fr1[0] = 1.0; a1 = args[:6] + (fr1,)
    b1 = solve(*a1, **kw)
    e1 = 0.0 if b1 is None else min(b1['o0_max'], par.etad * (1.0 - par.standby) * s0)
    sol['o0_probe'] = e1
    sol['probe_status'] = 'basis_onoplosbaar' if b1 is None else 'geen_lading'      # r3-LP-7: waarom is alt_ontladen_kwh None?
    if e1 > 0.02:
        z1 = solve(*a1, **kw, o0_min=e1, a0_fix=0.0)
        sol['probe_status'] = 'onoplosbaar' if z1 is None else 'ok'                  # onoplosbaar = nu ontladen schendt een harde eis (nachtbuffer/kalibratie)
        if z1 is not None: sol['alt_ontladen_kwh'] = max(z1['obj'] - b1['obj'], 0.0) / e1     # EUR per kWh, schaalvrij in frac en lading
    if sol['a0_max'] > 0.02:
        ruimte = max((par.cap_b - (1.0 - par.standby * f0) * s0) / par.etac, 0.0)      # r3-LP-5: nooit meer laden dan er past
        z = solve(*args, **kw, a0_min=min(sol['a0_max'], ruimte), o0_fix=0.0)
        if z is not None: sol['alt_laden'] = max(z['obj'] - sol['obj'], 0.0)
    return sol


REDEN_BEWAREN = 'Lading bewaren voor een beter uur'
REDEN_RESTJE = 'Klein laadrestje: niet starten'


def decide(sol, frac0, surplus_fc_kwh, surplus_meas_w, soc_pct, lim_pct, cw_w=2000, eps_w=100, room_kwh=None, in_laden=False, in_zon=False, surplus1_fc_kwh=0.0):
    """Eerste stap van het plan -> (stand, vermogen_w, reden).
    surplus_fc_kwh: door het plan verwachte zon-overschot in het lopende uur (kWh = kW).
    surplus_meas_w: gemeten zon minus huis (W) of None als de meting ontbreekt.
    Netladen alleen voor het deel van de laadstap dat NIET uit verwachte zon komt, en niet voor een klein restje
    (voorkomt geflapper bij 99-100%)."""
    f = max(frac0, 0.05)
    a0 = sol['a'][0] / f * 1000.0
    o0 = sol['o'][0] / f * 1000.0
    sf = max(surplus_fc_kwh, 0.0) * 1000.0
    m = sf if surplus_meas_w is None else max(surplus_meas_w, 0.0)
    g0 = max(a0 - sf, 0.0)                           # deel dat uit het net moet komen
    if soc_pct is not None and soc_pct >= 99.5:
        return 'zelfverbruik', 0, 'Accu vol'
    min_room = 0.05 if in_laden else 0.2             # hysterese: doorgaan tot bijna vol, niet opnieuw beginnen voor een restje
    room_ok = room_kwh is None or room_kwh >= min_room
    if g0 > (80 if in_laden else 150) and room_ok:
        w = int((min(max(g0 + m, 300.0), cw_w) + 1e-6) // 50 * 50)     # +1e-6: 2299,999.. mag niet naar 2250 (r3-qa L4)
        return 'laden', w, 'Goedkoop uur: laden van het net'
    # r3-LP-6: laatste minuten van een laaduur en het volgende uur laadt ook (van het net) -> doorladen i.p.v. 0 W en dwell op de uurgrens
    # gemini-2: alleen het NETdeel van uur 1 telt; laden uit verwachte zon in uur 1 is geen reden om nu van het net te laden
    g1 = (sol['a'][1] - max(surplus1_fc_kwh, 0.0)) * 1000.0 if len(sol['a']) > 1 else 0.0
    if in_laden and frac0 <= 0.1 + 1e-9 and g1 > 150 and room_ok and sf < 100:
        return 'laden', int((min(g1, cw_w) + 1e-6) // 50 * 50), 'Goedkoop uur: laden van het net'
    if a0 > eps_w:
        # plan rekent op zon; blijft die uit, dan zou zelfverbruik de accu juist leegtrekken in een goedkoop uur
        if sf > 200 and m < 0.3 * sf and (soc_pct is None or soc_pct > lim_pct + 1):
            return 'vasthouden', 0, 'Verwachte zon blijft uit: accu bewaren'
        if sf >= 0.5 * a0 or m > 100:
            return 'zelfverbruik', 0, 'Zon laadt de accu'
        return 'vasthouden', 0, REDEN_RESTJE   # klein netrestje dat we niet starten: niet leegtrekken (eigen reden: de tie-break mag hier niet ingrijpen)
    if o0 > eps_w:
        return 'zelfverbruik', 0, 'Duur uur: accu levert'
    if soc_pct is not None and soc_pct <= lim_pct + 1:
        return 'zelfverbruik', 0, 'Accu leeg'
    if m >= sf + (150 if in_zon else 300) and (soc_pct is None or soc_pct < 95):     # r3-qa L3: hysterese 300 aan / 150 uit
        return 'zelfverbruik', 0, 'Onverwacht zonoverschot laadt de accu'
    return 'vasthouden', 0, REDEN_BEWAREN


def tie_break(stand, w, reden, sol, soc_pct, lim_pct, calib, wacht_marge_kwh, hyst_kwh=0.01, actief=False):
    """Wachten moet per kWh aantoonbaar lonen; anders nu inzetten. -> (stand, w, reden, trace).
    Maat = tegenfeit-meerkosten gedeeld door de kWh die nu geleverd zou worden (EUR/kWh): schaalvrij, dus niet afhankelijk van de minuut
    in het uur of de hoeveelheid lading (v15 mat een absoluut bedrag dat meekromp: accu ging 's nachts leeg tegen het plan in).
    Hysterese: is de tie-break actief, dan blijft hij gelden tot de winst boven marge+hyst uitkomt (geen zaagtand).
    Alleen als het plan zelf niets van het net laadt in dit uur. De trace legt de toets vast, ook als hij niet vuurt."""
    per = sol.get('alt_ontladen_kwh'); alt = sol.get('alt_ontladen'); o_eff = sol.get('o0_eff')
    drempel = wacht_marge_kwh + (hyst_kwh if actief else 0.0)
    tr = dict(wm=wacht_marge_kwh, hyst=hyst_kwh, actief=bool(actief), drempel=round(drempel, 5), alt=None if alt is None else round(float(alt), 5),
              o0_eff=None if o_eff is None else round(float(o_eff), 4), per_kwh=None if per is None else round(float(per), 5), toets=False, vuurt=False)
    a0 = float(sol['a'][0]) if len(sol.get('a', [])) else 0.0
    if (wacht_marge_kwh > 0 and stand == 'vasthouden' and reden == REDEN_BEWAREN and per is not None and soc_pct is not None
            and soc_pct > lim_pct + 1 and not calib and a0 <= 1e-3):
        tr['toets'] = True
        if per < drempel:
            tr['vuurt'] = True
            return 'zelfverbruik', 0, f'Wachten levert maar €{per:.3f}/kWh op (< €{drempel:.3f}): accu levert nu', tr
    return stand, w, reden, tr
