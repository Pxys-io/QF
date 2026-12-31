"""Seed the OncoEngine project with demo data through QF commands only.

    .venv/bin/python projects/oncoengine/scripts/seed_demo.py

Idempotent guard: refuses to run when patients already exist.
"""
import os
import random
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PROJECT = ROOT / 'projects' / 'oncoengine'
os.environ.update({
    'QF_APP_DIR': str(PROJECT / 'qf'),
    'QF_DB_DIR': str(PROJECT / 'qf' / 'db'),
    'QF_DB_MANIFEST': str(PROJECT / 'qf' / 'db' / 'manifest.yaml'),
    'QF_PAGES_DIR': str(PROJECT / 'pages'),
    'QF_PACKS': 'core_platform',
    'QF_SEED_PROFILE': 'oncology',
    'DATABASE_URL': f'sqlite:///{PROJECT / "oncoengine.db"}',
    'QF_AUTO_MIGRATE': '0',
})
sys.path.insert(0, str(ROOT))

from app import app  # noqa: E402
from hms.services.qf_models import get_model  # noqa: E402
from hms.extensions import db  # noqa: E402

NEW_CAPS = ['manage_chemo', 'verify_dose', 'prepare_dose', 'dispense_dose', 'administer_dose']
ROLE_CAPS = {
    'Oncologist': ['view_dashboard', 'manage_chemo'],
    'Pharmacist': ['view_dashboard', 'verify_dose', 'prepare_dose', 'dispense_dose'],
    'Nurse': ['view_dashboard', 'administer_dose'],
    'User': ['view_dashboard'],
}

with app.app_context():
    from hms.models import Role, User
    from werkzeug.security import generate_password_hash
    for name, caps in ROLE_CAPS.items():
        role = Role.query.filter_by(name=name).first()
        if role is None:
            role = Role(name=name, is_system_role=False,
                        table_permissions={}, module_permissions={})
            db.session.add(role)
        perms = dict(role.permissions or {})
        perms.update({cap: True for cap in caps})
        role.permissions = perms
    admin = Role.query.filter_by(name='Admin').first()
    if admin is not None:
        perms = dict(admin.permissions or {})
        perms.update({cap: True for cap in NEW_CAPS})
        admin.permissions = perms
    db.session.commit()

    for username, password, role_name, first, last in [
            ('doctor', 'doctor123', 'Oncologist', 'Hana', 'Fathy'),
            ('pharmacist', 'pharm123', 'Pharmacist', 'Omar', 'Saleh'),
            ('nurse', 'nurse123', 'Nurse', 'Dina', 'Mansour')]:
        role = Role.query.filter_by(name=role_name).first()
        user = User.query.filter_by(username=username).first()
        if user is None:
            user = User(username=username, email=f'{username}@oncoengine.local',
                        first_name=first, last_name=last, role_id=role.id,
                        active=True)
            db.session.add(user)
        user.password_hash = generate_password_hash(password)
        user.role_id = role.id
        user.active = True
    db.session.commit()
print('roles: Oncologist, Pharmacist, Nurse (+ users doctor/pharmacist/nurse)')


random.seed(7)
app.config['WTF_CSRF_ENABLED'] = False
client = app.test_client()
client.post('/auth/login', data={'username': 'admin', 'password': 'admin123'})

count = 0


def post(url, data):
    global count
    response = client.post(url, data=data, follow_redirects=False)
    assert response.status_code == 302, (url, response.status_code)
    count += 1


def first(model, **kwargs):
    with app.app_context():
        return get_model(model).query.filter_by(**kwargs).one().id


def rows(model, **kwargs):
    with app.app_context():
        return get_model(model).query.filter_by(**kwargs).all()


Patients = get_model('Patients')
if rows('Patients'):
    raise SystemExit('Database already has patients; reset first (run.sh reset-db).')

TODAY = date.today()


def day(offset):
    return (TODAY + timedelta(days=offset)).isoformat()


# ------------------------------------------------------------------ masters
for code, name, specialty in [('MEDONC', 'Medical Oncology', 'Medical oncology'),
                              ('HEMONC', 'Hematology', 'Haematology')]:
    post('/q/oncology.masters/action/onco.clinic.create',
         {'code': code, 'name': name, 'specialty': specialty, 'is_active': '1'})

for code, first_name, last_name, clinic in [
        ('DR-FATHY', 'Hana', 'Fathy', 'MEDONC'),
        ('DR-MANSOUR', 'Dina', 'Mansour', 'HEMONC')]:
    post('/q/oncology.masters/action/onco.doctor.create', {
        'code': code, 'first_name': first_name, 'last_name': last_name,
        'specialty': 'Oncology', 'clinic_id': str(first('Clinics', code=clinic)),
        'is_active': '1'})

post('/q/oncology.masters/action/onco.payer.create',
     {'code': 'NHI', 'name': 'National Health Insurance', 'is_active': '1'})
post('/q/oncology.masters/action/onco.payer.create',
     {'code': 'AXA', 'name': 'AXA Egypt', 'is_active': '1'})
post('/q/oncology.masters/action/onco.plan.create', {
    'payer_id': str(first('InsurancePayers', code='NHI')),
    'code': 'NHI-GOLD', 'name': 'NHI Gold', 'is_active': '1'})

for code, name, discount in [('CASH', 'Cash price list', '0'), ('NHI', 'NHI tariff', '10')]:
    post('/q/oncology.masters/action/onco.price_list.create',
         {'code': code, 'name': name, 'discount_pct': discount, 'is_active': '1'})

services = [
    ('CONS', 'Oncology consultation', 'Consultation', 500),
    ('CHEMO', 'Chemotherapy session', 'Treatment', 3500),
    ('CBC', 'Complete blood count', 'Laboratory', 250),
    ('CT', 'CT staging scan', 'Imaging', 2500),
]
for code, name, category, price in services:
    post('/q/oncology.billing/action/onco.service.create', {
        'code': code, 'name': name, 'category': category,
        'price': str(price), 'is_active': '1'})

for price_list, factor, discount in [('CASH', 1.0, 0), ('NHI', 0.9, 10)]:
    list_id = first('PriceLists', code=price_list)
    for code, _name, _category, price in services:
        post('/q/oncology.masters/action/onco.price_list_item.create', {
            'price_list_id': str(list_id),
            'service_id': str(first('Services', code=code)),
            'price': str(round(price * factor, 2)),
            'discount_pct': str(discount), 'is_active': '1'})

# ------------------------------------------------------------------ steps
for code, name, kind, value, order in [
        ('D1', 'Day 1', 'day', 1, 1), ('D8', 'Day 8', 'day', 8, 2),
        ('D15', 'Day 15', 'day', 15, 3),
        ('DL100', 'Dose level 100%', 'dose_level', 100, 1),
        ('DL75', 'Dose level 75%', 'dose_level', 75, 2),
        ('DL50', 'Dose level 50%', 'dose_level', 50, 3),
        ('CONS', 'Consultant', 'degree', 0, 1),
        ('SPEC', 'Specialist', 'degree', 0, 2),
        ('REG', 'Registrar', 'degree', 0, 3)]:
    post('/q/oncology.chemo/action/onco.step.create', {
        'code': code, 'name': name, 'kind': kind, 'value': str(value),
        'sort_order': str(order), 'is_active': '1'})

# ------------------------------------------------------------------ drugs
for code, name, strength, category, chemo in [
        ('DOXO50', 'Doxorubicin', '50 mg', 'Anthracycline', '1'),
        ('CYCLO1G', 'Cyclophosphamide', '1 g', 'Alkylating', '1'),
        ('PACLI100', 'Paclitaxel', '100 mg', 'Taxane', '1'),
        ('CARBO450', 'Carboplatin', '450 mg', 'Platinum', '1'),
        ('ONDAN8', 'Ondansetron', '8 mg', 'Antiemetic', '')]:
    post('/q/oncology.inventory/action/onco.drug.create', {
        'code': code, 'name': name, 'form': 'vial', 'strength': strength,
        'unit': 'mg', 'category': category, 'is_chemo': chemo,
        'unit_cost': '100', 'sale_price': '150', 'reorder_level': '10',
        'is_active': '1'})
    post('/q/oncology.inventory/action/onco.stock.adjust', {
        'drug_id': str(first('Drugs', code=code)), 'location': 'main',
        'quantity': '60', 'movement_type': 'receipt', 'reference': 'GRN-' + code})

# ------------------------------------------------------------------ protocols + regimens
protocols = [
    # code, name, cancer, intent, cycles, [(drug, basis, mg/m2, mg/kg, fixed, max, unit, route, days, freq)]
    ('AC', 'AC — Doxorubicin + Cyclophosphamide', 'Breast', 'adjuvant', 4, [
        ('Doxorubicin', 'BSA', 60, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Cyclophosphamide', 'BSA', 600, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('AC-T', 'AC-T — AC then Paclitaxel', 'Breast', 'adjuvant', 8, [
        ('Doxorubicin', 'BSA', 60, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Cyclophosphamide', 'BSA', 600, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Paclitaxel', 'BSA', 175, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('TAC', 'TAC — Docetaxel + Doxorubicin + Cyclophosphamide', 'Breast', 'adjuvant', 6, [
        ('Docetaxel', 'BSA', 75, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Doxorubicin', 'BSA', 50, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Cyclophosphamide', 'BSA', 500, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('TC', 'TC — Docetaxel + Cyclophosphamide', 'Breast', 'adjuvant', 4, [
        ('Docetaxel', 'BSA', 75, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Cyclophosphamide', 'BSA', 600, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('FEC', 'FEC — 5-FU + Epirubicin + Cyclophosphamide', 'Breast', 'adjuvant', 6, [
        ('5-Fluorouracil', 'BSA', 500, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Epirubicin', 'BSA', 100, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Cyclophosphamide', 'BSA', 500, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('FOLFOX', 'FOLFOX — Oxaliplatin + Leucovorin + 5-FU', 'Colorectal', 'adjuvant', 12, [
        ('Oxaliplatin', 'BSA', 85, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('Leucovorin', 'BSA', 400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('5-Fluorouracil', 'BSA', 400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('5-Fluorouracil', 'BSA', 2400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d (46h)')]),
    ('FOLFIRI', 'FOLFIRI — Irinotecan + Leucovorin + 5-FU', 'Colorectal', 'palliative', 12, [
        ('Irinotecan', 'BSA', 180, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('Leucovorin', 'BSA', 400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('5-Fluorouracil', 'BSA', 400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('5-Fluorouracil', 'BSA', 2400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d (46h)')]),
    ('FOLFOXIRI', 'FOLFOXIRI — Oxaliplatin + Irinotecan + 5-FU', 'Colorectal', 'palliative', 12, [
        ('Oxaliplatin', 'BSA', 85, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('Irinotecan', 'BSA', 165, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('Leucovorin', 'BSA', 400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('5-Fluorouracil', 'BSA', 2400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d (46h)')]),
    ('CAPOX', 'CAPOX / XELOX — Oxaliplatin + Capecitabine', 'Colorectal', 'adjuvant', 8, [
        ('Oxaliplatin', 'BSA', 130, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Capecitabine', 'FLAT', 0, 0, 1000, 0, 'mg', 'oral', 'D1-D14', 'BID')]),
    ('CARBO-PAC', 'Carboplatin (AUC 5) + Paclitaxel', 'Lung', 'palliative', 6, [
        ('Carboplatin', 'AUC', 0, 0, 5, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Paclitaxel', 'BSA', 175, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('CIS-PEM', 'Cisplatin + Pemetrexed', 'Lung', 'palliative', 6, [
        ('Cisplatin', 'BSA', 75, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Pemetrexed', 'BSA', 500, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('EP', 'EP — Etoposide + Cisplatin', 'Lung', 'palliative', 6, [
        ('Etoposide', 'BSA', 100, 0, 0, 0, 'mg', 'IV', 'D1-D3', 'q21d'),
        ('Cisplatin', 'BSA', 75, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('CE', 'CE — Carboplatin (AUC 5) + Etoposide', 'Lung', 'palliative', 6, [
        ('Carboplatin', 'AUC', 0, 0, 5, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Etoposide', 'BSA', 100, 0, 0, 0, 'mg', 'IV', 'D1-D3', 'q21d')]),
    ('GEM-CIS', 'Gemcitabine + Cisplatin', 'Lung', 'palliative', 6, [
        ('Gemcitabine', 'BSA', 1250, 0, 0, 0, 'mg', 'IV', 'D1,D8', 'q21d'),
        ('Cisplatin', 'BSA', 75, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('CHOP', 'CHOP — Cyclophosphamide + Doxorubicin + Vincristine + Prednisone', 'Lymphoma', 'curative', 6, [
        ('Cyclophosphamide', 'BSA', 750, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Doxorubicin', 'BSA', 50, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Vincristine', 'BSA', 1.4, 0, 0, 2, 'mg', 'IV', 'D1', 'q21d'),
        ('Prednisone', 'FLAT', 0, 0, 100, 0, 'mg', 'oral', 'D1-D5', 'daily')]),
    ('R-CHOP', 'R-CHOP — Rituximab + CHOP', 'Lymphoma', 'curative', 6, [
        ('Rituximab', 'BSA', 375, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Cyclophosphamide', 'BSA', 750, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Doxorubicin', 'BSA', 50, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Vincristine', 'BSA', 1.4, 0, 0, 2, 'mg', 'IV', 'D1', 'q21d'),
        ('Prednisone', 'FLAT', 0, 0, 100, 0, 'mg', 'oral', 'D1-D5', 'daily')]),
    ('ABVD', 'ABVD — Doxorubicin + Bleomycin + Vinblastine + Dacarbazine', 'Hodgkin', 'curative', 6, [
        ('Doxorubicin', 'BSA', 25, 0, 0, 0, 'mg', 'IV', 'D1,D15', 'q28d'),
        ('Bleomycin', 'BSA', 10, 0, 0, 30, 'U', 'IV', 'D1,D15', 'q28d'),
        ('Vinblastine', 'BSA', 6, 0, 0, 10, 'mg', 'IV', 'D1,D15', 'q28d'),
        ('Dacarbazine', 'BSA', 375, 0, 0, 0, 'mg', 'IV', 'D1,D15', 'q28d')]),
    ('BEP', 'BEP — Bleomycin + Etoposide + Cisplatin', 'Testicular', 'curative', 4, [
        ('Bleomycin', 'FLAT', 0, 0, 30, 0, 'U', 'IV', 'D1,D8,D15', 'weekly'),
        ('Etoposide', 'BSA', 100, 0, 0, 0, 'mg', 'IV', 'D1-D5', 'q21d'),
        ('Cisplatin', 'BSA', 20, 0, 0, 0, 'mg', 'IV', 'D1-D5', 'q21d')]),
    ('TPF', 'TPF — Docetaxel + Cisplatin + 5-FU', 'Head & Neck', 'curative', 3, [
        ('Docetaxel', 'BSA', 75, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Cisplatin', 'BSA', 75, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('5-Fluorouracil', 'BSA', 750, 0, 0, 0, 'mg', 'IV', 'D1-D5', 'continuous')]),
    ('CIS-RT', 'Cisplatin with radiotherapy', 'Head & Neck', 'curative', 3, [
        ('Cisplatin', 'BSA', 100, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('CARBO-TAX-W', 'Weekly Carboplatin (AUC 6) + Paclitaxel', 'Ovarian', 'adjuvant', 6, [
        ('Carboplatin', 'AUC', 0, 0, 6, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Paclitaxel', 'BSA', 80, 0, 0, 0, 'mg', 'IV', 'D1,D8,D15', 'weekly')]),
    ('FLOT', 'FLOT — Docetaxel + Oxaliplatin + Leucovorin + 5-FU', 'Gastric', 'perioperative', 8, [
        ('Docetaxel', 'BSA', 50, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('Oxaliplatin', 'BSA', 85, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('Leucovorin', 'BSA', 200, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('5-Fluorouracil', 'BSA', 2600, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d (24h)')]),
    ('ECF', 'ECF — Epirubicin + Cisplatin + 5-FU', 'Gastric', 'palliative', 6, [
        ('Epirubicin', 'BSA', 50, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('Cisplatin', 'BSA', 60, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d'),
        ('5-Fluorouracil', 'BSA', 200, 0, 0, 0, 'mg', 'IV', 'D1-D21', 'continuous')]),
    ('FOLFIRINOX', 'FOLFIRINOX — Oxaliplatin + Irinotecan + 5-FU', 'Pancreatic', 'palliative', 12, [
        ('Oxaliplatin', 'BSA', 85, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('Irinotecan', 'BSA', 180, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('Leucovorin', 'BSA', 400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('5-Fluorouracil', 'BSA', 400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('5-Fluorouracil', 'BSA', 2400, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d (46h)')]),
    ('DOCE', 'Docetaxel monotherapy', 'Prostate', 'palliative', 10, [
        ('Docetaxel', 'BSA', 75, 0, 0, 0, 'mg', 'IV', 'D1', 'q21d')]),
    ('MVAC', 'MVAC — Methotrexate + Vinblastine + Doxorubicin + Cisplatin', 'Bladder', 'curative', 4, [
        ('Methotrexate', 'BSA', 30, 0, 0, 0, 'mg', 'IV', 'D1', 'q14d'),
        ('Vinblastine', 'BSA', 3, 0, 0, 0, 'mg', 'IV', 'D2', 'q14d'),
        ('Doxorubicin', 'BSA', 30, 0, 0, 0, 'mg', 'IV', 'D2', 'q14d'),
        ('Cisplatin', 'BSA', 70, 0, 0, 0, 'mg', 'IV', 'D2', 'q14d')]),
    ('VRd', 'VRd — Bortezomib + Lenalidomide + Dexamethasone', 'Myeloma', 'induction', 8, [
        ('Bortezomib', 'BSA', 1.3, 0, 0, 0, 'mg', 'SC', 'D1,D8,D15', 'q28d'),
        ('Lenalidomide', 'FLAT', 0, 0, 25, 0, 'mg', 'oral', 'D1-D21', 'daily'),
        ('Dexamethasone', 'FLAT', 0, 0, 40, 0, 'mg', 'oral', 'D1,D8,D15,D22', 'weekly')]),
    ('IMATINIB', 'Imatinib — CML', 'CML', 'targeted', 12, [
        ('Imatinib', 'FLAT', 0, 0, 400, 0, 'mg', 'oral', 'D1-D28', 'daily')]),
    ('OSIMERTINIB', 'Osimertinib — EGFR NSCLC', 'Lung', 'targeted', 12, [
        ('Osimertinib', 'FLAT', 0, 0, 80, 0, 'mg', 'oral', 'D1-D28', 'daily')]),
]
for code, name, cancer, intent, cycles, lines in protocols:
    post('/q/oncology.chemo/action/onco.protocol.create', {
        'code': code, 'name': name, 'cancer_type': cancer, 'intent': intent,
        'cycles_planned': str(cycles), 'is_active': '1'})
    protocol_id = first('ChemoProtocols', code=code)
    for drug_name, basis, per_m2, per_kg, fixed, max_dose, unit, route, schedule, frequency in lines:
        post('/q/oncology.chemo/action/onco.protocol_drug.create', {
            'protocol_id': str(protocol_id), 'drug_name': drug_name,
            'dose_type': basis, 'dose_mg_m2': str(per_m2),
            'dose_mg_kg': str(per_kg), 'fixed_dose': str(fixed),
            'max_dose': str(max_dose), 'dose_unit': unit, 'route': route,
            'day_schedule': schedule, 'frequency': frequency})

# ------------------------------------------------------------------ lab catalogue
lab_catalog = [
    ('HGB', 'Hemoglobin', 'Hematology', 'blood', 'g/dL', '12.0 - 16.0'),
    ('WBC', 'White cell count', 'Hematology', 'blood', '10^9/L', '4.0 - 11.0'),
    ('PLT', 'Platelets', 'Hematology', 'blood', '10^9/L', '150 - 400'),
    ('CREA', 'Creatinine', 'Renal', 'serum', 'mg/dL', '0.6 - 1.2'),
    ('ALT', 'Alanine transaminase', 'Liver', 'serum', 'U/L', '7 - 56'),
    ('CEA', 'Carcinoembryonic antigen', 'Tumor markers', 'serum', 'ng/mL', '0 - 5'),
]
for code, name, panel, specimen, unit, ref in lab_catalog:
    post('/q/oncology.labs/action/onco.lab_catalog.create', {
        'code': code, 'name': name, 'panel': panel, 'specimen': specimen,
        'unit': unit, 'reference_range': ref, 'is_active': '1'})
catalog = [(first('LabCatalog', code=code), unit)
           for code, _n, _p, _s, unit, _r in lab_catalog]

# ------------------------------------------------------------------ patients + records
FIRST_F = ['Amina', 'Nour', 'Salma', 'Hoda', 'Mariam', 'Yasmin']
FIRST_M = ['Youssef', 'Ahmed', 'Omar', 'Khaled', 'Mostafa', 'Karim']
LASTS = ['Hassan', 'Kamal', 'Abdelrahman', 'Fahmy', 'Mansour', 'Rashad']
CITIES = ['Cairo', 'Giza', 'Alexandria', 'Mansoura', 'Tanta']
CANCERS = [('Breast', 'C50.9', 'AC'), ('Lung', 'C34.9', 'CARBO-PAC'),
           ('Lymphoma', 'C85.9', 'R-CHOP'), ('Hodgkin', 'C81.9', 'ABVD'),
           ('Colorectal', 'C18.9', 'FOLFOX'), ('Lung', 'C34.9', 'EP')]

for index in range(12):
    sex = 'female' if index % 2 == 0 else 'male'
    first_name = (FIRST_F if sex == 'female' else FIRST_M)[index % 6]
    last_name = LASTS[index % len(LASTS)]
    number = f'ONC-{3001 + index}'
    post('/q/oncology.patients/action/onco.patient.create', {
        'patient_number': number, 'first_name': first_name, 'last_name': last_name,
        'gender': sex, 'date_of_birth': (date(1950, 1, 1) + timedelta(days=random.randint(0, 16000))).isoformat(),
        'phone_mobile': '01' + str(random.randint(10**8, 10**9 - 1)),
        'city': random.choice(CITIES), 'country': 'Egypt',
        'marital_status': 'married', 'occupation': 'Teacher',
        'is_active': '1'})
    patient_id = first('Patients', patient_number=number)
    cancer, icd, protocol_code = CANCERS[index % len(CANCERS)]
    doctor = first('Doctors', code='DR-FATHY' if index % 2 == 0 else 'DR-MANSOUR')
    clinic = first('Clinics', code='MEDONC' if index % 2 == 0 else 'HEMONC')
    height = random.choice([158, 165, 170, 175, 180])

    post('/q/oncology.encounters/action/onco.encounter.create', {
        'patient_id': str(patient_id), 'doctor_id': str(doctor), 'clinic_id': str(clinic),
        'encounter_date': f'{day(-index)}T10:00', 'encounter_type': 'outpatient',
        'chief_complaint': f'{cancer} follow-up',
        'introduction_case': f'Known {cancer.lower()} carcinoma on treatment.',
        'present_history': 'Tolerating treatment with manageable toxicity.',
        'past_history': 'No prior malignancy.', 'family_history': 'No family history.',
        'examination_general': 'ECOG 1, no pallor.', 'examination_local': 'No palpable mass.',
        'smoking': 'never', 'alcohol': 'never', 'diet': 'regular', 'caffeine': '2 cups/day',
        'menopausal_status': 'postmenopausal',
        'assessment': f'{cancer} carcinoma', 'plan': 'Continue protocol; repeat CBC before next cycle.',
        'status': 'signed'})
    encounter_id = first('Encounters', patient_id=patient_id)

    post('/q/oncology.patient/action/onco.diagnosis.create', {
        'encounter_id': str(encounter_id), 'patient_id': str(patient_id),
        'code': icd, 'name': f'{cancer} carcinoma', 'stage': 'IIIA', 'grade': 'G2',
        'status': 'active'})
    post('/q/oncology.patient/action/onco.vitals.create', {
        'patient_id': str(patient_id), 'encounter_id': str(encounter_id),
        'height_cm': str(height), 'weight_kg': str(random.randint(55, 90)),
        'temperature': '36.8', 'pulse': '82', 'systolic': '120', 'diastolic': '78',
        'spo2': '98', 'pain_score': '2'})
    if index % 4 == 0:
        post('/q/oncology.patient/action/onco.profile.create', {
            'patient_id': str(patient_id), 'category': 'allergy',
            'name': 'Penicillin', 'severity': 'severe',
            'notes': 'Rash and swelling.'})
    elif index % 4 == 1:
        post('/q/oncology.patient/action/onco.profile.create', {
            'patient_id': str(patient_id), 'category': 'allergy',
            'name': 'Contrast media', 'severity': 'moderate',
            'notes': 'Urticaria after CT contrast.'})

    chosen = random.sample(catalog, 2)
    post('/q/oncology.labs/action/onco.lab_order.create', {
        'patient_id': str(patient_id), 'encounter_id': str(encounter_id),
        'test_ids[]': [str(item[0]) for item in chosen],
        'priority': 'routine', 'status': 'ordered'})
    with app.app_context():
        order = (get_model('LabOrders').query.filter_by(patient_id=patient_id)
                 .order_by(get_model('LabOrders').id.desc()).first())
        tests = get_model('LabTests').query.filter_by(order_id=order.id).all()
        test_rows = [(item.id, item.unit, item.reference_range) for item in tests]
    for lab_id, unit, ref in test_rows:
        post('/q/oncology.labs/action/onco.lab.result', {
            'lab_id': str(lab_id), 'status': 'resulted',
            'result_value': '11.2', 'unit': unit or '', 'reference_range': ref or ''})

    post('/q/oncology.chemo/action/onco.cycle.plan', {
        'patient_id': str(patient_id),
        'protocol_id': str(first('ChemoProtocols', code=protocol_code)),
        'cycle_number': '1', 'planned_date': day(7),
        'height_cm': str(height), 'weight_kg': '70',
        'crcl': '80', 'auc_target': '5'})

    invoice_number = f'INV-{5000 + index}'
    post('/q/oncology.billing/action/onco.invoice.create', {
        'patient_id': str(patient_id), 'invoice_number': invoice_number,
        'invoice_date': day(-index), 'total_amount': '0', 'paid_amount': '0',
        'status': 'pending'})
    invoice_id = first('Invoices', invoice_number=invoice_number)
    post('/q/oncology.billing/action/onco.invoice_line.create', {
        'invoice_id': str(invoice_id), 'service_id': str(first('Services', code='CONS')),
        'description': 'Oncology consultation', 'quantity': '1', 'unit_price': '500'})
    post('/q/oncology.billing/action/onco.invoice_line.create', {
        'invoice_id': str(invoice_id), 'service_id': str(first('Services', code='CBC')),
        'description': 'Complete blood count', 'quantity': '2', 'unit_price': '250'})
    post('/q/oncology.billing/action/onco.payment.create', {
        'invoice_id': str(invoice_id), 'patient_id': str(patient_id),
        'amount': '500', 'method': 'cash', 'reference': f'RCPT-{5000 + index}'})

    post('/q/oncology.appointments/action/onco.appointment.create', {
        'patient_id': str(patient_id), 'clinic_id': str(clinic), 'doctor_id': str(doctor),
        'appointment_date': f'{day(index % 14)}T{9 + index % 8}:00',
        'duration_min': '30', 'appointment_type': 'consultation',
        'status': 'scheduled', 'reason': 'Cycle review'})

print(f'SEED OK — {count} QF submissions')
