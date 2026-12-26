# Proof for the shared law primitives.
import Base
import ../laws/common.bend as C

def proof() -> Bool:
  checks : List<Bool> = [
    C.text_ok("x"),
    Bool.not(C.text_ok("")),
    C.id_ok(1),
    Bool.not(C.id_ok(0)),
    C.range_ok(5, 1, 10),
    Bool.not(C.range_ok(0, 1, 10)),
    Bool.not(C.range_ok(11, 1, 10)),
    C.enum_ok(0, 3),
    C.enum_ok(3, 3),
    Bool.not(C.enum_ok(4, 3)),
    C.date_ok(2026, 12, 4),
    Bool.not(C.date_ok(1899, 12, 4)),
    Bool.not(C.date_ok(2026, 0, 4)),
    Bool.not(C.date_ok(2026, 13, 4)),
    Bool.not(C.date_ok(2026, 12, 0)),
    Bool.not(C.date_ok(2026, 12, 32)),
    C.time_ok(0, 0),
    C.time_ok(23, 59),
    Bool.not(C.time_ok(24, 0)),
    Bool.not(C.time_ok(0, 60)),
    C.pair_distinct(1, 2),
    Bool.not(C.pair_distinct(2, 2)),
    C.ratio_ok(5, 10),
    Bool.not(C.ratio_ok(11, 10)),
    C.at_least(10, 10),
    Bool.not(C.at_least(9, 10)),
    C.at_most(10, 10),
    Bool.not(C.at_most(11, 10))
  ]
  List.all(&1, Bool, b => b, checks)
