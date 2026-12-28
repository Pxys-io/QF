"""Healthcare demo data and seed profile owned by the healthcare pack."""
from __future__ import annotations

from hms.extensions import db

HEALTHCARE_MODULES = [
    ('patient_management', 'Patient Management', 'Patient registration and records', 'fas fa-users', '#198754'),
    ('clinical_operations', 'Clinical Operations', 'Appointments, medical records and labs', 'fas fa-stethoscope', '#dc3545'),
    ('financial_management', 'Financial Management', 'Billing, payments and invoices', 'fas fa-dollar-sign', '#fd7e14'),
]

HEALTHCARE_MENU = [
    {
        'name': 'patients', 'display_name': 'Patients', 'icon': 'fas fa-users',
        'menu_type': 'dropdown', 'sort_order': 1,
        'children': [
            {'name': 'patient_list', 'display_name': 'Patient List', 'icon': 'fas fa-list', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'patients.list_patients'},
            {'name': 'new_patient', 'display_name': 'New Patient', 'icon': 'fas fa-plus', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'patients.create_patient'},
        ],
    },
    {
        'name': 'clinical', 'display_name': 'Clinical', 'icon': 'fas fa-stethoscope',
        'menu_type': 'dropdown', 'sort_order': 2,
        'children': [
            {'name': 'appointments', 'display_name': 'Appointments', 'icon': 'fas fa-calendar-alt', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'clinical.appointments'},
            {'name': 'medical_records', 'display_name': 'Medical Records', 'icon': 'fas fa-file-medical', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'clinical.medical_records'},
            {'name': 'lab_tests', 'display_name': 'Lab Tests', 'icon': 'fas fa-vial', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'clinical.lab_tests'},
        ],
    },
    {
        'name': 'financial', 'display_name': 'Financial', 'icon': 'fas fa-dollar-sign',
        'menu_type': 'dropdown', 'sort_order': 4,
        'children': [
            {'name': 'billing', 'display_name': 'Billing', 'icon': 'fas fa-file-invoice-dollar', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'financial.billing'},
        ],
    },
    {
        'name': 'reports', 'display_name': 'Reports', 'icon': 'fas fa-chart-bar',
        'menu_type': 'dropdown', 'sort_order': 5,
        'children': [
            {'name': 'all_reports', 'display_name': 'All Reports', 'icon': 'fas fa-chart-bar', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'reporting.reports'},
            {'name': 'financial_report', 'display_name': 'Financial Report', 'icon': 'fas fa-chart-line', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'reporting.financial_report'},
            {'name': 'patient_activity', 'display_name': 'Patient Reports', 'icon': 'fas fa-users', 'menu_type': 'link', 'action_type': 'route', 'action_target': 'reporting.patient_activity'},
        ],
    },
]

HEALTHCARE_QUICK_ACTIONS = [
    ('new_patient', 'New Patient', 'fas fa-user-plus', 'primary', 'route', 'patients.create_patient', 0),
    ('new_appointment', 'New Appointment', 'fas fa-calendar-plus', 'success', 'route', 'clinical.create_appointment', 1),
    ('new_bill', 'New Bill', 'fas fa-file-invoice-dollar', 'warning', 'route', 'financial.create_bill', 2),
]

DEFAULT_CLINICS = [
    ('general_medicine', 'General Medicine', '09:00', '17:00', 30, '0,1,2,3,4'),
    ('pediatrics', 'Pediatrics', '09:00', '16:00', 30, '0,1,2,3,4'),
    ('cardiology', 'Cardiology', '10:00', '16:00', 45, '0,1,3,4'),
    ('dermatology', 'Dermatology', '09:30', '15:30', 20, '1,2,3,4'),
    ('orthopedics', 'Orthopedics', '08:30', '15:00', 30, '0,2,4'),
]


def seed_clinics() -> None:
    from hms.models import Clinic
    created = 0
    for name, display_name, open_time, close_time, slot, days in DEFAULT_CLINICS:
        clinic = Clinic.query.filter_by(name=name).first()
        if not clinic:
            clinic = Clinic(name=name, display_name=display_name,
                            open_time=open_time, close_time=close_time,
                            slot_minutes=slot, working_days=days, is_active=True)
            db.session.add(clinic)
            created += 1
    db.session.commit()
    print(f"  clinics: {created} created, {len(DEFAULT_CLINICS)} total")


def seed_demo_doctor() -> None:
    from hms.models import Clinic, Role, User
    from werkzeug.security import generate_password_hash
    role = Role.query.filter_by(name='Doctor').first()
    if not role:
        return
    clinic = Clinic.query.filter_by(name='general_medicine').first()
    doctor_role_users = User.query.filter_by(role_id=role.id).all()
    if doctor_role_users:
        for user in doctor_role_users:
            if not user.department_id and clinic:
                user.department_id = clinic.id
            if not user.doctor_level:
                user.doctor_level = 'specialist'
        db.session.commit()
        print("  doctor: existing doctor profile updated")
        return
    user = User(
        username='doctor', email='doctor@hms.local',
        password_hash=generate_password_hash('doctor123'),
        first_name='Demo', last_name='Doctor', employee_id='EMP-0002',
        role_id=role.id, department_id=clinic.id if clinic else None,
        doctor_level='consultant', active=True,
    )
    db.session.add(user)
    db.session.commit()
    print("  doctor: created demo doctor (doctor / doctor123)")


def seed_meta_tables() -> None:
    from hms.services.qf_dynamic import ensure_meta_tables_exist
    ensure_meta_tables_exist()
    print("  meta tables: ensured")


def seed_healthcare_platform_extras() -> None:
    from packs.core_platform.seed import seed_menu, seed_modules, seed_quick_actions
    seed_modules(HEALTHCARE_MODULES)
    seed_menu(HEALTHCARE_MENU)
    seed_quick_actions(HEALTHCARE_QUICK_ACTIONS)


def seed_profile() -> None:
    """Healthcare seed profile: generic platform data plus demo clinics/doctor."""
    from packs.core_platform.seed import seed_profile as seed_core
    seed_core()
    seed_healthcare_platform_extras()
    seed_meta_tables()
    seed_clinics()
    seed_demo_doctor()
