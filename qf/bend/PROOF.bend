# Executable proof harness for every QF domain law.
# Run before committing:
#   cd qf/bend && bend PROOF.bend

import Base
import ./LAWS.bend as L
import ./proofs/common.bend as Common
import ./proofs/clinical.bend as Clinical
import ./proofs/finance.bend as Finance
import ./proofs/inventory.bend as Inventory
import ./proofs/platform.bend as Platform
import ./proofs/warehouse.bend as Warehouse
import ./proofs/accounting.bend as Accounting

def report(ok: Bool) -> IO(Unit):
  match ok:
    case True{}:
      do IO<Unit>:
        IO.print("PROOF OK: common, clinical, finance, inventory, platform, warehouse and accounting laws hold")
    case False{}:
      do IO<Unit>:
        IO.print("PROOF FAILED")

def main() -> IO(Unit):
  do IO<Unit>:
    checks : List<Bool> = [
      Common.proof(),
      Clinical.proof(),
      Finance.proof(),
      Inventory.proof(),
      Platform.proof(),
      Warehouse.proof(),
      Accounting.proof()
    ]
    acceptable : Bool = List.all(&1, Bool, b => b, checks)
    report(acceptable)
