# Clinical domain laws: patient identity, encounters, appointments, beds,
# vitals, records, nursing, queue, chat, referral, blood, radiology and lab.
#
# A booking is one clinician, one start minute and one duration.  Two bookings
# conflict when they share the clinician and their half-open intervals
# [start, start + duration) intersect.

import ./common.bend as C

type Booking is Data:
  Booking{doctor: U32, start: U32, duration: U32}

def overlaps(a: Booking, b: Booking) -> Bool:
  match a:
    case Booking{+da, +sa, la}:
      match b:
        case Booking{+db, +sb, lb}:
          Bool.and(U32.is_eq(da, db),
            Bool.and(U32.is_lt(sa, (sb + lb : U32)),
                     U32.is_lt(sb, (sa + la : U32))))

def valid(booking: Booking) -> Bool:
  match booking:
    case Booking{_doctor, _start, duration}:
      U32.is_gt(duration, 0)

# A clinician id is positive, the start is inside one day and the duration is
# between one minute and eight hours.
def booking_valid(doctor: U32, start: U32, +duration: U32) -> Bool:
  Bool.and(C.id_ok(doctor),
    Bool.and(U32.is_lt(start, 1440),
      Bool.and(C.positive(duration), U32.is_le(duration, 480))))

# Bed status: 0 available, 1 occupied, 2 blocked, 3 cleaning.
def bed_status_ok(status: U32) -> Bool:
  C.enum_ok(status, 3)

def bed_free(+status: U32, same_patient: Bool) -> Bool:
  Bool.or(U32.is_eq(status, 0),
    Bool.and(U32.is_eq(status, 1), same_patient))

# Vitals: systolic 40..300, diastolic 20..200, systolic > diastolic,
# pulse 20..250, temperature in tenths 250..450, SpO2 0..100.
def vitals_ok(+systolic: U32, +diastolic: U32, +pulse: U32,
              +temperature_x10: U32, +spo2: U32) -> Bool:
  Bool.and(U32.is_ge(systolic, 40),
    Bool.and(U32.is_le(systolic, 300),
      Bool.and(U32.is_ge(diastolic, 20),
        Bool.and(U32.is_le(diastolic, 200),
          Bool.and(U32.is_gt(systolic, diastolic),
            Bool.and(U32.is_ge(pulse, 20),
              Bool.and(U32.is_le(pulse, 250),
                Bool.and(U32.is_ge(temperature_x10, 250),
                  Bool.and(U32.is_le(temperature_x10, 450),
                    U32.is_le(spo2, 100))))))))))

# A patient id is positive, the name is nonempty, age 0..130, gender 0..3 and
# at least one identifier (number/codeword/phone) is present.
def patient_ok(patient_id: U32, +name_len: U32, age: U32,
               gender_code: U32, identifier_len: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(C.positive(name_len),
      Bool.and(U32.is_le(age, 130),
        Bool.and(C.enum_ok(gender_code, 3), C.positive(identifier_len)))))

def patient_update_ok(patient_id: U32, +name_len: U32, age: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(C.positive(name_len), U32.is_le(age, 130)))

def patient_context_ok(patient_id: U32, has_actor: Bool) -> Bool:
  Bool.and(C.id_ok(patient_id), has_actor)

def patient_clear_ok(cleared: Bool) -> Bool:
  match cleared:
    case True{}:
      True{}
    case False{}:
      True{}

def merge_ok(+target: U32, +duplicate: U32) -> Bool:
  Bool.and(C.id_ok(target),
    Bool.and(C.id_ok(duplicate), Bool.not(U32.is_eq(target, duplicate))))

# Encounter type: 0 outpatient, 1 home consultation, 2 er, 3 inpatient,
# 4 follow-up.  Encounter status: 0 active, 1 triaged, 2 in consultation,
# 3 admitted, 4 discharged, 5 cancelled, 6 closed.
def encounter_ok(patient_id: U32, type_code: U32, status_code: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(C.enum_ok(type_code, 4), C.enum_ok(status_code, 6)))

def encounter_status_ok(status: U32) -> Bool:
  C.enum_ok(status, 6)

# Appointment status: 0 scheduled, 1 checked_in, 2 completed, 3 cancelled,
# 4 no_show, 5 rescheduled.
def appointment_status_ok(status: U32) -> Bool:
  C.enum_ok(status, 5)

def ward_ok(+capacity: U32, occupied: U32) -> Bool:
  Bool.and(C.positive(capacity), U32.is_le(occupied, capacity))

def room_ok(ward_id: U32, capacity: U32) -> Bool:
  Bool.and(C.id_ok(ward_id), C.positive(capacity))

def record_ok(encounter_id: U32, diagnosis_count: U32,
              medication_count: U32) -> Bool:
  Bool.and(C.id_ok(encounter_id),
    Bool.and(U32.is_le(diagnosis_count, 100),
      U32.is_le(medication_count, 100)))

# Priority: 0 routine, 1 urgent, 2 stat, 3 emergency.
# Nursing status: 0 ordered, 1 acknowledged, 2 completed, 3 cancelled,
# 4 refused.  Queue status: 0 waiting, 1 called, 2 in_service, 3 completed,
# 4 cancelled.
def nursing_ok(patient_id: U32, priority_code: U32,
               status_code: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(C.enum_ok(priority_code, 3), C.enum_ok(status_code, 4)))

def queue_ok(patient_id: U32, priority_code: U32, status_code: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(C.enum_ok(priority_code, 3), C.enum_ok(status_code, 4)))

def chat_ok(room_id: U32, +body_len: U32) -> Bool:
  Bool.and(C.id_ok(room_id),
    Bool.and(C.positive(body_len), U32.is_le(body_len, 4000)))

# Referral direction: 0 inbound, 1 outbound, 2 feedback.
def referral_ok(patient_id: U32, direction_code: U32,
                +reason_len: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(C.enum_ok(direction_code, 2),
      Bool.and(C.positive(reason_len), U32.is_le(reason_len, 2000))))

# Blood type: 0 O-, 1 O+, 2 A-, 3 A+, 4 B-, 5 B+, 6 AB-, 7 AB+.
def blood_ok(patient_id: U32, +units: U32, blood_type_code: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(U32.is_ge(units, 1),
      Bool.and(U32.is_le(units, 20), C.enum_ok(blood_type_code, 7))))

def radiology_ok(patient_id: U32, +exam_len: U32, urgency_code: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(Bool.and(C.positive(exam_len), U32.is_le(exam_len, 500)),
      C.enum_ok(urgency_code, 2)))

def lab_ok(patient_id: U32, +test_len: U32, urgency_code: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(Bool.and(C.positive(test_len), U32.is_le(test_len, 500)),
      C.enum_ok(urgency_code, 2)))

def result_view_ok(patient_id: U32, result_id: U32) -> Bool:
  Bool.and(C.id_ok(patient_id), C.id_ok(result_id))

def medication_ok(medication_id: U32, +quantity: U32,
                  duration_days: U32) -> Bool:
  Bool.and(C.id_ok(medication_id),
    Bool.and(Bool.and(U32.is_ge(quantity, 1), U32.is_le(quantity, 1000)),
      U32.is_le(duration_days, 365)))

def profile_ok(patient_id: U32, category_code: U32,
               +value_len: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(C.enum_ok(category_code, 9),
      Bool.and(C.positive(value_len), U32.is_le(value_len, 4000))))

def leave_ok(doctor_id: U32, start: U32, +duration: U32) -> Bool:
  Bool.and(C.id_ok(doctor_id),
    Bool.and(U32.is_lt(start, 1440),
      Bool.and(C.positive(duration), U32.is_le(duration, 1440))))

# Surgical case: real patient, 1..720 minute case, urgency 0..2.
def surgery_ok(patient_id: U32, +duration: U32, urgency_code: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(Bool.and(C.positive(duration), U32.is_le(duration, 720)),
      C.enum_ok(urgency_code, 2)))

# Dialysis: real patient, 30..600 minutes, dry weight 20..300 kg (x10).
def dialysis_ok(patient_id: U32, +duration: U32, +dry_x10: U32) -> Bool:
  Bool.and(C.id_ok(patient_id),
    Bool.and(Bool.and(U32.is_ge(duration, 30), U32.is_le(duration, 600)),
      Bool.and(U32.is_ge(dry_x10, 200), U32.is_le(dry_x10, 3000))))

# A care episode needs real patient and unit ids.
def care_admit_ok(patient_id: U32, unit_id: U32) -> Bool:
  Bool.and(C.id_ok(patient_id), C.id_ok(unit_id))

# Observation: SpO2 <= 100, MAP 20..200, temperature 30.0..45.0 C (x10).
def observation_ok(spo2: U32, +mean_pressure: U32, +temp_x10: U32) -> Bool:
  Bool.and(U32.is_le(spo2, 100),
    Bool.and(Bool.and(U32.is_ge(mean_pressure, 20),
                      U32.is_le(mean_pressure, 200)),
      Bool.and(U32.is_ge(temp_x10, 300), U32.is_le(temp_x10, 450))))

# Specimen: 4..40 character barcode, specimen type 0..5.
def specimen_ok(+barcode_len: U32, type_code: U32) -> Bool:
  Bool.and(Bool.and(U32.is_ge(barcode_len, 4), U32.is_le(barcode_len, 40)),
    C.enum_ok(type_code, 5))

# A signed radiology report: 1..20000 characters.
def report_ok(+text_len: U32) -> Bool:
  Bool.and(U32.is_ge(text_len, 1), U32.is_le(text_len, 20000))

# Blood unit: 100..1000 ml, group 0..7.
def blood_unit_ok(+volume_ml: U32, type_code: U32) -> Bool:
  Bool.and(Bool.and(U32.is_ge(volume_ml, 100), U32.is_le(volume_ml, 1000)),
    C.enum_ok(type_code, 7))

# Crossmatch needs real request and unit ids.
def crossmatch_ok(request_id: U32, unit_id: U32) -> Bool:
  Bool.and(C.id_ok(request_id), C.id_ok(unit_id))
