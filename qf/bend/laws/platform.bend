# Platform and administration laws: workflows, forms, metadata tables, roles,
# users, settings, catalogs, menus, modules and widgets.

import ./common.bend as C

def workflow_ok(definition_id: U32, version: U32, step_count: U32) -> Bool:
  Bool.and(C.id_ok(definition_id),
    Bool.and(C.positive(version), C.positive(step_count)))

def workflow_start_ok(patient_id: U32, +key_len: U32) -> Bool:
  Bool.and(C.id_ok(patient_id), C.positive(key_len))

def workflow_cancel_ok(instance_id: U32) -> Bool:
  C.id_ok(instance_id)

# Task status: 0 pending, 1 in_progress, 2 completed, 3 cancelled, 4 skipped.
def workflow_task_ok(status_code: U32) -> Bool:
  C.enum_ok(status_code, 4)

def workflow_transition_ok(+from_code: U32, +to_code: U32) -> Bool:
  Bool.or(
    Bool.or(
      Bool.and(U32.is_eq(from_code, 0),
        Bool.or(U32.is_eq(to_code, 1),
          Bool.or(U32.is_eq(to_code, 2), U32.is_eq(to_code, 3)))),
      Bool.and(U32.is_eq(from_code, 1),
        Bool.or(U32.is_eq(to_code, 2), U32.is_eq(to_code, 3)))),
    Bool.or(
      Bool.and(U32.is_eq(from_code, 2), U32.is_eq(to_code, 2)),
      Bool.or(
        Bool.and(U32.is_eq(from_code, 3), U32.is_eq(to_code, 3)),
        Bool.and(U32.is_eq(from_code, 4), U32.is_eq(to_code, 4)))))

# A form must have fields; required fields cannot exceed provided values and
# provided values cannot exceed the number of fields.
def form_ok(+field_count: U32, +required_count: U32,
            +provided_count: U32) -> Bool:
  Bool.and(C.positive(field_count),
    Bool.and(U32.is_le(required_count, provided_count),
      U32.is_le(provided_count, field_count)))

# Field type: 0 text, 1 textarea, 2 number, 3 date, 4 datetime, 5 select,
# 6 checkbox, 7 radio, 8 file, 9 image, 10 video, 11 json, 12 signature.
def form_field_ok(+type_code: U32, +label_len: U32, required: Bool) -> Bool:
  match required:
    case True{}:
      Bool.and(C.enum_ok(type_code, 12), C.positive(label_len))
    case False{}:
      Bool.and(C.enum_ok(type_code, 12), C.positive(label_len))

def form_submission_ok(template_id: U32, value_count: U32,
                       required_count: U32) -> Bool:
  Bool.and(C.id_ok(template_id), U32.is_ge(value_count, required_count))

def meta_table_ok(+name_len: U32, field_count: U32) -> Bool:
  Bool.and(C.positive(name_len), U32.is_le(field_count, 200))

def meta_field_ok(+name_len: U32, type_code: U32) -> Bool:
  Bool.and(C.positive(name_len), C.enum_ok(type_code, 12))

def meta_record_ok(table_id: U32, value_count: U32) -> Bool:
  Bool.and(C.id_ok(table_id), C.nonnegative(value_count))

def role_ok(+name_len: U32, permission_count: U32) -> Bool:
  Bool.and(C.positive(name_len), U32.is_le(permission_count, 10000))

def user_ok(user_id: U32, +username_len: U32, role_count: U32) -> Bool:
  Bool.and(C.id_ok(user_id),
    Bool.and(C.positive(username_len), U32.is_ge(role_count, 1)))

def setting_ok(+key_len: U32, value_len: U32) -> Bool:
  Bool.and(C.positive(key_len), C.nonnegative(value_len))

def catalog_ok(+key_len: U32, item_count: U32) -> Bool:
  Bool.and(C.positive(key_len), U32.is_le(item_count, 10000))

def menu_ok(+label_len: U32, order: U32) -> Bool:
  Bool.and(C.positive(label_len), U32.is_le(order, 10000))

def module_ok(+name_len: U32) -> Bool:
  C.positive(name_len)

# Widget kind: 0 html, 1 chart, 2 image, 3 viewer, 4 upload, 5 annotation.
def widget_ok(+name_len: U32, kind_code: U32) -> Bool:
  Bool.and(C.positive(name_len), C.enum_ok(kind_code, 5))

def schema_name_ok(snake_case: Bool, +name_len: U32) -> Bool:
  Bool.and(snake_case, C.positive(name_len))

# Equipment maintenance cost 0..1,000,000 (in minor-free currency units).
def equipment_ok(+cost: U32) -> Bool:
  U32.is_le(cost, 1000000)

# Housekeeping quality score 1..5.
def housekeeping_ok(+score: U32) -> Bool:
  Bool.and(U32.is_ge(score, 1), U32.is_le(score, 5))

# Page widget layout: kind 0 metric, 1 list, 2 chart, 3 detail,
# 4 quick_actions, 5 custom; column span 1..12; nonempty title.
def page_widget_ok(+kind_code: U32, +col: U32, +title_len: U32) -> Bool:
  Bool.and(C.enum_ok(kind_code, 5),
    Bool.and(U32.is_ge(col, 1),
      Bool.and(U32.is_le(col, 12), C.positive(title_len))))
