"""Regenerate crud/rules permission registries from the table YAML.

    .venv/bin/python projects/oncoengine/scripts/gen_permissions.py
"""
import yaml
from pathlib import Path

base = Path(__file__).resolve().parents[1] / 'qf' / 'db'
tables = {}
for name in ('tables/core.yaml', 'tables/oncology.yaml'):
    data = yaml.safe_load((base / name).read_text())
    for table in (data.get('tables') or {}):
        tables[table] = name

names = sorted(tables)
IMMUTABLE = {'audit_logs', 'stock_movements', 'payments', 'workflow_events'}

READ_ROLES = ['Admin', 'User', 'Oncologist', 'Pharmacist', 'Nurse']
UPDATE_ROLES = ['Admin', 'Oncologist', 'Pharmacist', 'Nurse']
CREATE_ROLES = ['Admin', 'Oncologist', 'Pharmacist']

lines = ['version: 1', 'tables:']
for name in names:
    create_roles = READ_ROLES if name == 'patient_events' else CREATE_ROLES
    update_roles = READ_ROLES if name == 'patient_events' else UPDATE_ROLES
    lines += [f'  {name}:', '    create:'] + [f'    - {r}' for r in create_roles]
    if name in IMMUTABLE:
        lines += ['    delete: []']
    else:
        lines += ['    delete:', '    - Admin']
    lines += ['    read:'] + [f'    - {r}' for r in READ_ROLES]
    lines += ['    update:'] + [f'    - {r}' for r in update_roles]
(base / 'permissions/crud.yaml').write_text('\n'.join(lines) + '\n')

CAP = ("actor.has('manage_data') or actor.has('manage_chemo') or "
       "actor.has('verify_dose') or actor.has('prepare_dose') or "
       "actor.has('dispense_dose') or actor.has('administer_dose')")
lines = ['version: 1', 'rules:']
for name in names:
    delete = ("actor.has('manage_data')" if name in IMMUTABLE
              else "actor.role == 'Admin'")
    if name == 'patient_events':
        cap = "actor.has('view_dashboard')"
    else:
        cap = CAP
    lines += [f'  {name}:', f'    create: {cap}', f'    delete: {delete}',
              "    read: actor.has('view_dashboard')", f'    update: {cap}']
(base / 'permissions/rules.yaml').write_text('\n'.join(lines) + '\n')
print(f'{len(names)} tables covered (roles: {", ".join(READ_ROLES)})')
