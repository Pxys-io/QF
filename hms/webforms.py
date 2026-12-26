"""Auth-bound forms only.

Generic admin/dynamic forms live in the core_platform pack; the core keeps the
login and user-profile forms because authentication is an allowed boundary.
"""
from flask_wtf import FlaskForm
from wtforms import (BooleanField, SelectField, StringField)
from wtforms.validators import DataRequired, Email, Length, Optional

from hms.models import Role
from hms.services.qf_models import get_model


class LoginForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired()])
    password = StringField('Password', validators=[DataRequired()])


class UserForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired(), Length(min=3, max=50)])
    email = StringField('Email', validators=[DataRequired(), Email()])
    first_name = StringField('First Name', validators=[DataRequired(), Length(max=100)])
    last_name = StringField('Last Name', validators=[DataRequired(), Length(max=100)])
    employee_id = StringField('Employee ID', validators=[Optional(), Length(max=50)])
    role_id = SelectField('Role', coerce=int, validators=[DataRequired()])
    clinic_id = SelectField('Clinic', coerce=int, validators=[Optional()])
    doctor_level = SelectField('Doctor Level', choices=[
        ('', 'Not a doctor'), ('consultant', 'Consultant'),
        ('specialist', 'Specialist'), ('resident', 'Resident'), ('intern', 'Intern')
    ], validators=[Optional()])
    is_active = BooleanField('Active')

    def __init__(self, *args, **kwargs):
        super(UserForm, self).__init__(*args, **kwargs)
        self.role_id.choices = [(role.id, role.name) for role in Role.query.all()]
        Clinic = get_model('Clinic')
        self.clinic_id.choices = [(0, 'No clinic')] + ([
            (clinic.id, clinic.display_name)
            for clinic in Clinic.query.filter_by(is_active=True).all()
        ] if Clinic else [])
