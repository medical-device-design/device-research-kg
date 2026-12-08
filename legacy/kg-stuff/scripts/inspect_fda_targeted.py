"""Targeted read-only follow-up to inspect_fda_release.py: complete example records and namespace statistics needed to map the
bmedesign.org FDA schema, plus the exact Jena/Fuseki locations. Prints to stdout only; writes, starts and stops nothing.

Paths default to the VM layout (override with OUT09, OUT11, BIG6, DQ, TOOLS). Run with the script on stdin, e.g.
  ssh host '/path/python -' < scripts/inspect_fda_targeted.py > fda-release-inspection-targeted.txt
"""
import os
import re
import subprocess
import time
from collections import Counter
from pathlib import Path

E = os.environ
OUT09 = Path(E.get('OUT09', '/srv/medical-device-kg/work/out-2026-10-09'))
OUT11 = Path(E.get('OUT11', '/srv/medical-device-kg/work/out-2026-10-11'))
BIG6 = Path(E.get('BIG6', '/srv/medical-device-kg/work/bigtest6'))
DQ = Path(E.get('DQ', '/srv/medical-device-kg/work/dq-fixes'))
TOOLS = Path(E.get('TOOLS', '/srv/medical-device-kg/tools'))
ID = 'https://bmedesign.org/medical-device-kg/id/'
MAX_LINES = 90


def hdr(t):
    print(f'\n{"=" * 100}\n== {t}\n{"=" * 100}', flush=True)


def blocks(path):
    """Turtle written as blank-line separated subject blocks (as run.sh's awk RS= assumes)."""
    buf = []
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            if line.strip():
                buf.append(line.rstrip('\n'))
            elif buf:
                yield buf
                buf = []
    if buf:
        yield buf


def show(path, wanted, stats=False):
    """wanted: list of (label, regex on the block's first line or whole block, max). Prints matching blocks in full (capped)."""
    if not path.exists():
        print(f'\n-- MISSING {path}')
        return
    t0, hits = time.time(), Counter()
    preds, obj_ns, classes, n = Counter(), Counter(), Counter(), 0
    print(f'\n-- {path} ({path.stat().st_size / 2**20:.1f} MiB)')
    for b in blocks(path):
        if b[0].startswith('@prefix'):
            continue
        n += 1
        text = '\n'.join(b)
        if stats:
            for line in b[1:]:
                m = re.match(r'\s*(\S+)\s+(.*?)\s*[;.]?\s*$', line)
                if m:
                    p = m.group(1)
                    preds[p] += 1
                    if p == 'a':
                        classes[m.group(2)] += 1
                    for o in re.findall(r'<([^>]+)>', m.group(2)):
                        obj_ns[(p, re.sub(r'(/id/[^/]+/).*', r'\1', o) if '/id/' in o else re.sub(r'[^/#]+$', '', o))] += 1
        for label, rx, mx in wanted:
            if hits[label] < mx and re.search(rx, text, re.M):
                hits[label] += 1
                print(f'   [{label}]')
                for line in b[:MAX_LINES]:
                    print('     ' + line[:400])
                if len(b) > MAX_LINES:
                    print(f'     ... {len(b) - MAX_LINES} more lines')
        if not stats and all(hits[l] >= mx for l, _, mx in wanted):
            break
    print(f'   blocks read {n}, hits {dict(hits)} ({time.time() - t0:.0f}s)')
    if stats:
        print('   classes:', classes.most_common(15))
        print('   predicates:', preds.most_common(70))
        print('   object IRI namespaces by predicate:', obj_ns.most_common(40))


hdr('A. regulatory records (complete blocks)')
show(OUT11 / 'k510.ttl', [('K192764', rf'^<{ID}k510/k192764>', 1), ('De Novo number', r'kNumber "DEN\d+"', 2),
                          ('typed DeNovoRecord', r'ex:DeNovoRecord', 2), ('has product-code link', r'hasProductCode', 1)], stats=True)
show(OUT11 / 'pma.ttl', [('P020050 base', rf'^<{ID}pma/p020050>', 1), ('P020050/S012', rf'^<{ID}pma/p020050/supplement/s012>', 1),
                         ('P020050/S043', rf'^<{ID}pma/p020050/supplement/s043>', 1), ('any base record', rf'^<{ID}pma/[pn]\d+>$', 2),
                         ('PMAChangeMemo', r'ex:PMAChangeMemo', 1)], stats=True)
show(OUT11 / 'hde.ttl', [('H980008 base', rf'^<{ID}hde/h980008>', 1), ('H980008 supplement', rf'^<{ID}hde/h980008/supplement/', 1),
                         ('any supplement', r'/supplement/', 1)], stats=True)
show(OUT09 / 'devices_fda.ttl', [('K192764 document', r'K192764', 1), ('PMA supplement document', r'P020050', 2), ('De Novo document', r'DEN\d{6}', 1)])

hdr('B. product codes (hub node, classification record, TPLC)')
show(OUT11 / 'classification.ttl', [('product-code/lzs', rf'^<{ID}product-code/lzs>', 1), ('classification/lzs', rf'^<{ID}classification/lzs>', 1),
                                    ('product-code/niq', rf'^<{ID}product-code/niq>', 1)], stats=True)
show(OUT11 / 'tplc.ttl', [('tplc LZS', r'(?i)/tplc/lzs>', 1), ('product-code/lzs in tplc', rf'^<{ID}product-code/lzs>', 1)])

hdr('C. IVD / CLIA')
show(OUT09 / 'ivd_home_use.ttl', [('IVD with relatedK510Record', r'relatedK510Record', 2), ('IVD with PMA/De Novo number', r'documentNumber "(P|DEN|BP)\d+', 2)], stats=True)
show(OUT11 / 'clia.ttl', [('CliaAnalyte', r'a ex:CliaAnalyte', 1), ('CliaWaivedAnalyte', r'CliaWaivedAnalyte', 1),
                          ('categorization with document', r'documentNumber', 1)])

hdr('D. MAUDE sample (bigtest6/event_parts = DSP/BTR reports only, patched v0.0.6) - NOT the full MAUDE data')
for p in sorted((BIG6 / 'event_parts').glob('*.ttl')):
    show(p, [('MAUDEReport', r'a ex:MAUDEReport', 3), ('report with UDI DI', r'udiDI', 1), ('report with brandName', r'brandName', 1),
             ('report linking a premarket record', rf'<{ID}(k510|pma|hde)/', 2), ('DeviceProblem node', r'a ex:DeviceProblem', 1),
             ('PatientOutcome node', r'a ex:PatientOutcome', 1), ('MedicalDevice node', r'ex:MedicalDevice', 1)], stats=True)
show(BIG6 / 'event_raw.ttl', [('pre-patch MAUDEReport', r'a ex:MAUDEReport', 2)])
print('\n-- full MAUDE / narrative / UDI files present on disk (names and sizes only; not read)')
print(subprocess.run(f"ls -la {OUT09}/event*.ttl {OUT09}/udi*.ttl {OUT11}/event*.ttl {OUT11}/udi*.ttl 2>/dev/null", shell=True, capture_output=True, text=True).stdout)

hdr('E. UDI sample (bigtest6/udi_sample.ttl = DSP/BTR/FRN devices only) - NOT the full UDI data')
show(BIG6 / 'udi_sample.ttl', [('UDIDeviceRecord', r'a ex:UDIDeviceRecord', 2), ('UDI with relatedK510Record', r'relatedK510Record', 1),
                               ('UDI with relatedPMARecord', r'relatedPMARecord', 1), ('UDIIdentifier', r'a ex:UDIIdentifier', 2)], stats=True)

hdr('F. release documentation and patcher (evidence only)')


def head(p, n):
    if p.exists():
        print(f'\n## {p} ({p.stat().st_size} bytes)')
        with open(p, encoding='utf-8', errors='replace') as f:
            for i, line in enumerate(f):
                if i >= n:
                    print('   ...')
                    break
                print('   ' + line.rstrip()[:300])
    else:
        print(f'\n## MISSING {p}')


head(DQ / 'ontology' / 'void.ttl', 400)
head(DQ / 'README.md', 150)
head(DQ / 'scripts' / 'patch_event_ttl.py', 160)
for d in ('docs', 'competency', 'ontology/shapes', 'scripts', 'pipeline'):
    print(f'\n## listing {DQ / d}')
    print(subprocess.run(f'ls -la {DQ / d} 2>/dev/null | head -40', shell=True, capture_output=True, text=True).stdout)
print(subprocess.run(f"cd {DQ} && git log --oneline -8 2>/dev/null", shell=True, capture_output=True, text=True).stdout)

hdr('G. Jena / Fuseki (read-only)')
J = TOOLS / 'apache-jena-5.2.0' / 'bin'
for cmd in (f'ls -la {TOOLS}', f'ls {J} | head -80', f'ls -la {TOOLS}/fuseki | head -40',
            f'{J}/tdb2.tdbloader --version 2>&1 | head -3', f'{J}/riot --version 2>&1 | head -3',
            f"unzip -p {TOOLS}/fuseki/fuseki-server.jar META-INF/MANIFEST.MF 2>/dev/null | grep -iE 'version|title' | head -5",
            "ps -eo pid,user,etime,args | grep -i fuseki | grep -v grep",
            "ls -la /srv/medical-device-kg/work | grep -iE 'tdb|fuseki' ; ls -d /srv/medical-device-kg/*tdb* /srv/medical-device-kg/*fuseki* 2>/dev/null"):
    print(f'\n$ {cmd}')
    print(subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60).stdout.rstrip())
print('\n== done')
