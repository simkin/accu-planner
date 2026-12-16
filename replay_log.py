#!/usr/bin/env python3
"""Beslislogboek herspelen / what-if.  Gebruik:
  python3 replay_log.py log/decisions-2026-12-13.jsonl            # herbereken elk volledig record, meld afwijkingen t.o.v. het log
  python3 replay_log.py FILE --set standby=0 --set eta=0.9       # what-if: andere parameters, toon waar het plan verandert
  python3 replay_log.py FILE --set nachtbuffer=0                 # what-if: zonder nachtbuffer-eis (min_at weg); nachtbuffer=X = X kWh om 07:00
  python3 replay_log.py FILE --list                              # tijdlijn: stand, prijs, waarde bewaren/inzetten, kosten alternatief
Records van een andere codeversie (v) dan de huidige worden overgeslagen bij de afwijkingscontrole (ander model = geen bug).
Exitcode 1 bij afwijkingen of onleesbare regels (r3-qa L6)."""
import sys, os, json, gzip, hashlib, argparse
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import numpy as np
from planner_core import solve_snapshot

ap = argparse.ArgumentParser(); ap.add_argument('file'); ap.add_argument('--set', action='append', default=[]); ap.add_argument('--list', action='store_true')
ap.add_argument('--alle-versies', action='store_true', help='ook records van andere codeversies vergelijken')
a = ap.parse_args()
op = gzip.open if a.file.endswith('.gz') else open
ov = {k: float(v.replace(',', '.')) for k, v in (x.split('=') for x in a.set)}
_geldig = {'cap_b', 'eta', 'aanschaf', 'cycli', 'cw', 'dw', 'marge', 'standby', 'nachtbuffer'}
_fout = [k for k in ov if k not in _geldig]
if _fout: sys.exit(f'onbekende parameter(s) {_fout}; geldig: {sorted(_geldig)}')
# huidige codeversie: zelfde hash als service._code_version() (service niet importeren: die heeft een token nodig)
try:
    import re
    src = open(os.path.join(HERE, 'service.py')).read(); m = re.search(r"for f in \(([^)]*)\)", src[src.index('def _code_version'):])
    h = hashlib.sha1()
    for f in [x.strip().strip("'\"") for x in m.group(1).split(',') if x.strip()]:
        with open(os.path.join(HERE, f), 'rb') as fh: h.update(fh.read())
    HUIDIG = h.hexdigest()[:10]
except Exception: HUIDIG = None
n = bad = chg = fouten = andere_v = kapot = 0
for i, l in enumerate(op(a.file, 'rt'), 1):
    try: r = json.loads(l)
    except Exception: kapot += 1; print(f'ONLEESBARE REGEL {i}'); continue
    if 'stand' not in r:                       # foutrecord (mislukte cyclus)
        fouten += 1
        if a.list:
            last = (r.get('fout') or '').strip().splitlines()
            print(r.get('t', '?')[5:19], 'FOUT        ', last[-1][:100] if last else '', '| met snapshot' if r.get('snapshot') else '')
        continue
    if a.list:
        print(r['t'][5:19], f"{r['stand']:<12}", f"soc {r['soc']}", f"prijs {r.get('prijs_nu')}", f"bewaren {r.get('bewaren')} inzetten {r.get('inzetten')} alt_ontl {r.get('alt_ontl')}", r['reden'][:60]); continue
    v = r.get('volledig')
    if not v or not v.get('uit'): continue
    if HUIDIG and r.get('v') != HUIDIG and not a.alle_versies and not ov: andere_v += 1; continue
    sn = v['snapshot']; n += 1
    base = solve_snapshot(sn)
    if base is None: bad += 1; print('AFWIJKING', r['t'], 'nu onoplosbaar'); continue
    d = max(float(np.abs(np.array(v['uit'][k]) - base[k]).max()) for k in ('a', 'o', 's'))
    if d > 2e-3 and not ov: bad += 1; print('AFWIJKING', r['t'], 'v', r.get('v'), 'max Δ(a,o,s)', round(d, 4))
    if ov:
        sn2 = json.loads(json.dumps(sn)); sn2['par'].update({k: x for k, x in ov.items() if k in sn2['par']})
        if 'nachtbuffer' in ov:
            sn2['min_at'] = None if ov['nachtbuffer'] <= 0 else ([sn['min_at'][0], ov['nachtbuffer']] if sn.get('min_at') else None)
        new = solve_snapshot(sn2); hh = lambda s: [int(j) for j, o in enumerate(s['o']) if o > 0.05]
        if new is None: chg += 1; print(r['t'][5:19], 'what-if onoplosbaar'); continue
        if hh(new) != hh(base) or abs(new['o'][0] - base['o'][0]) > 0.02 or abs(new['a'][0] - base['a'][0]) > 0.02:
            chg += 1; print(r['t'][5:19], 'ontlaaduren (index)', hh(base), '->', hh(new), '| nu laden', round(base['a'][0], 2), '->', round(new['a'][0], 2),
                            '| nu ontladen', round(base['o'][0], 2), '->', round(new['o'][0], 2))
if not a.list:
    print(f'{n} volledige records vergeleken (huidige versie {HUIDIG}); afwijkend: {bad}; what-if gewijzigd: {chg}; foutrecords: {fouten}; '
          f'andere codeversie overgeslagen: {andere_v}; onleesbaar: {kapot}')
sys.exit(1 if (bad or kapot) else 0)
