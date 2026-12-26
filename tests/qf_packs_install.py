"""Installable pack format smoke tests."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from hms.services.qf_packs import (
    PackManifest, load_manifest_file, discover_packs, resolve_dependencies,
    read_lockfile, write_lockfile, export_pack, import_pack, validate_pack,
    checksum_dir, install_pack, uninstall_pack, satisfies, parse_version,
)

# 1. Manifests for shipped packs
for rel in ('packs/core_platform', 'packs/healthcare', 'examples/warehouse_erp'):
    m = load_manifest_file(ROOT / rel)
    assert m.name in ('core_platform', 'healthcare', 'warehouse_erp'), m.name
    assert m.version
    print('OK manifest', m.name, m.version)

# 2. Dependency resolution
core = load_manifest_file(ROOT / 'packs/core_platform')
health = load_manifest_file(ROOT / 'packs/healthcare')
wh = load_manifest_file(ROOT / 'examples/warehouse_erp')
available = {m.name: m for m in (core, health, wh)}
order = resolve_dependencies(['healthcare', 'warehouse_erp'], available=available)
assert 'core_platform' in order
assert order.index('core_platform') < order.index('healthcare')
print('OK dependency resolution', order)

# 3. Conflict detection
try:
    resolve_dependencies(['healthcare'], available={'healthcare': health,
                        'core_platform': PackManifest(name='core_platform', version='0.0.1')})
    raise SystemExit('expected conflict not raised')
except Exception as exc:
    print('OK conflict detected:', type(exc).__name__)

# 4. Version constraints
assert satisfies('1.2.3', '>=1.0,<2.0')
assert satisfies('1.2.3', '^1.2.0')
assert not satisfies('2.0.0', '^1.2.0')
assert parse_version('v1.2.3') == (1, 2, 3)
print('OK version constraints')

# 5. Lockfile round-trip
with tempfile.TemporaryDirectory(dir='/tmp/opencode') as tmp:
    tmp = Path(tmp)
    lf = tmp / 'qf' / 'packs.lock.yaml'
    lf.parent.mkdir()
    write_lockfile(lf, [core, health])
    data = read_lockfile(lf)
    assert len(data['packs']) == 2
    assert data['packs'][0]['name'] == 'core_platform'
    print('OK lockfile round-trip')

# 6. Packaging round-trip
with tempfile.TemporaryDirectory(dir='/tmp/opencode') as tmp:
    tmp = Path(tmp)
    src = ROOT / 'packs' / 'core_platform'
    data = export_pack(src)
    assert isinstance(data, (bytes, bytearray)) and len(data) > 0
    imported = import_pack(data, target=tmp / 'imported', name='core_platform')
    assert (imported / 'pack.yaml').is_file() or (imported / 'qf' / 'pack.yaml').is_file()
    m2 = load_manifest_file(imported)
    assert m2.name == 'core_platform'
    print('OK pack export/import round-trip')

# 7. Install/uninstall
with tempfile.TemporaryDirectory(dir='/tmp/opencode') as tmp:
    tmp = Path(tmp)
    packs_dir = tmp / 'packs'
    packs_dir.mkdir()
    # copy healthcare source deps available
    import shutil
    shutil.copytree(ROOT / 'packs' / 'core_platform', packs_dir / 'core_platform')
    manifest = install_pack(ROOT / 'packs' / 'healthcare', target=tmp, packs_dir=packs_dir, force=True)
    assert manifest.name == 'healthcare'
    assert (packs_dir / 'healthcare' / 'pack.yaml').is_file() or (packs_dir / 'healthcare' / 'qf' / 'pack.yaml').is_file()
    # lockfile created
    lf = tmp / 'qf' / 'packs.lock.yaml'
    assert lf.is_file() or (tmp / 'packs.lock.yaml').is_file()
    # uninstall dependent should fail
    try:
        uninstall_pack('core_platform', target=tmp, packs_dir=packs_dir)
        raise SystemExit('expected uninstall failure not raised')
    except Exception as exc:
        print('OK uninstall blocked:', type(exc).__name__)
    uninstall_pack('healthcare', target=tmp, packs_dir=packs_dir)
    print('OK install/uninstall')

# 8. Validate
errs = validate_pack(ROOT / 'packs' / 'core_platform')
assert errs == [], errs
print('OK validate')

print('QF PACK INSTALL TESTS PASSED')
