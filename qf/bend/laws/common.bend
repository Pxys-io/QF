# Shared QF law primitives.
#
# Every domain law is built from these predicates.  U32 already excludes
# negative values at the type level; the helpers make the remaining bounds
# explicit and reusable so a new law cannot silently skip them.

import Base

def text_ok(value: String) -> Bool:
  Bool.not(String.is_empty(value))

def id_ok(value: U32) -> Bool:
  U32.is_gt(value, 0)

def positive(value: U32) -> Bool:
  U32.is_gt(value, 0)

def nonnegative(value: U32) -> Bool:
  True{}

def amount_ok(value: U32) -> Bool:
  True{}

def range_ok(+value: U32, lo: U32, hi: U32) -> Bool:
  Bool.and(U32.is_ge(value, lo), U32.is_le(value, hi))

def enum_ok(value: U32, hi: U32) -> Bool:
  U32.is_le(value, hi)

def date_ok(+year: U32, +month: U32, +day: U32) -> Bool:
  Bool.and(U32.is_ge(year, 1900),
    Bool.and(U32.is_le(year, 2100),
      Bool.and(U32.is_ge(month, 1),
        Bool.and(U32.is_le(month, 12),
          Bool.and(U32.is_ge(day, 1), U32.is_le(day, 31))))))

def time_ok(+hour: U32, +minute: U32) -> Bool:
  Bool.and(U32.is_le(hour, 23), U32.is_le(minute, 59))

def pair_distinct(a: U32, b: U32) -> Bool:
  Bool.not(U32.is_eq(a, b))

def ratio_ok(part: U32, whole: U32) -> Bool:
  U32.is_le(part, whole)

def at_least(actual: U32, required: U32) -> Bool:
  U32.is_ge(actual, required)

def at_most(actual: U32, limit: U32) -> Bool:
  U32.is_le(actual, limit)
