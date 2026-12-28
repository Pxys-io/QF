"""Installable pack/module manager proof."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hms.services import qf_packs as QP  # noqa: E402

OP = Path('/tmp/opencode')
OP.mkdir(parents=True, exist_ok=True)


def fresh_dir(name):
    d = OP / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


# --- discovery returns all packs, not just one -------------------------------
packs = QP.discover_packs(ROOT / 'packs')
assert packs == ['core_platform', 'healthcare'], packs
print('OK discover_packs returns all packs:', packs)

# --- load_manifest_file works on dir and file -------------------------------
m = QP.load_manifest_file(ROOT / 'packs' / 'healthcare')
assert m['name'] == 'healthcare' and m['version'] == '1.0.0'
m2 = QP.load_manifest_file(ROOT / 'packs' / 'healthcare' / 'pack.yaml')
assert m2['name'] == 'healthcare'
print('OK load_manifest_file')

# --- path traversal rejected -----------------------------------------------
for bad in ['.', '..', '../x', 'a/b']:
    try:
        QP.validate_pack_name(bad)
        raise AssertionError(f'accepted bad name {bad!r}')
    except QP.PackError:
        pass
print('OK pack name validation')

# --- dependency resolution --------------------------------------------------
manifests = {
    'core_platform': QP.load_manifest_file(ROOT / 'packs' / 'core_platform'),
    'healthcare': QP.load_manifest_file(ROOT / 'packs' / 'healthcare'),
}
order = QP.resolve_dependencies(manifests)
assert order.index('core_platform') < order.index('healthcare'), order
print('OK dependency ordering:', order)

# incompatible dependency fails
bad = {'name': 'bad', 'version': '1.0.0', 'dependencies': ['core_platform>=9.0.0']}
try:
    QP.resolve_dependencies({'bad': bad, 'core_platform': manifests['core_platform']},
                            available={'core_platform': '1.0.0', 'bad': '1.0.0'})
    raise AssertionError('incompatible dependency not detected')
except QP.PackError as e:
    assert 'requires' in str(e)
    print('OK incompatible dependency fails:', e)

# missing dependency fails
bad2 = {'name': 'bad2', 'version': '1.0.0', 'dependencies': ['nope>=1.0.0']}
try:
    QP.resolve_dependencies({'bad2': bad2}, available={'bad2': '1.0.0'})
    raise AssertionError('missing dependency not detected')
except QP.PackError:
    pass
print('OK missing dependency fails')

# cyclic dependency fails
cyc_a = {'name': 'a', 'version': '1.0.0', 'dependencies': ['b']}
cyc_b = {'name': 'b', 'version': '1.0.0', 'dependencies': ['a']}
try:
    QP.resolve_dependencies({'a': cyc_a, 'b': cyc_b}, available={'a': '1.0.0', 'b': '1.0.0'})
    raise AssertionError('cycle not detected')
except QP.PackError:
    pass
print('OK cyclic dependency fails')

# --- install / lock / validate / uninstall ---------------------------------
d = fresh_dir('proj1')
src = ROOT / 'packs' / 'core_platform'
res = QP.install_pack(d, src)
assert res['name'] == 'core_platform'
assert (d / 'packs' / 'core_platform' / 'pack.yaml').is_file()
lock = QP.read_lockfile(d)
assert 'core_platform' in lock['packs']
assert lock['packs']['core_platform'].get('checksum')
print('OK install + lockfile')

# validate
v = QP.validate_installation(d)
assert v['ok'], v['errors']
print('OK validate_installation')

# uninstall dependent protection
d2 = fresh_dir('proj2')
QP.install_pack(d2, ROOT / 'packs' / 'core_platform')
QP.install_pack(d2, ROOT / 'packs' / 'healthcare')
try:
    QP.uninstall_pack(d2, 'core_platform')
    raise AssertionError('uninstall required pack allowed')
except QP.PackError as e:
    assert 'required by' in str(e)
print('OK uninstall dependent protection')

# uninstall works when no dependents
QP.uninstall_pack(d2, 'healthcare')
assert not (d2 / 'packs' / 'healthcare').exists()
lock2 = QP.read_lockfile(d2)
assert 'healthcare' not in lock2['packs']
print('OK uninstall removes dir + lock entry')

# --- export / import round trip --------------------------------------------
out_zip = OP / 'cp.zip'
QP.export_pack(ROOT / 'packs' / 'core_platform', out_zip)
assert out_zip.is_file()
d3 = fresh_dir('proj3')
QP.import_pack(d3, out_zip)
assert (d3 / 'packs' / 'core_platform' / 'pack.yaml').is_file()
v3 = QP.validate_installation(d3)
assert v3['ok'], v3['errors']
print('OK export/import round trip')

# checksums match
assert QP.compute_checksum(ROOT / 'packs' / 'core_platform') == QP.compute_checksum(d3 / 'packs' / 'core_platform')
print('OK checksum stable')

# --- safe archive extraction (zip slip) -------------------------------------
slip = OP / 'slip.zip'
with zipfile.ZipFile(slip, 'w') as zf:
    zf.writestr('../evil.txt', 'x')
try:
    QP._safe_extract(slip, OP / 'slipout')
    raise AssertionError('zip slip not blocked')
except QP.PackError:
    pass
print('OK zip slip blocked')

# --- CLI smoke ---------------------------------------------------------------
subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'pack-list', '--root', str(ROOT)],
               check=True, capture_output=True, text=True)
subprocess.run([sys.executable, str(ROOT / 'manage.py'), 'pack-lock', '--root', str(ROOT)],
               check=True, capture_output=True, text=True)
print('OK CLI smoke')

print('QF PACKS INSTALL PASSED')
