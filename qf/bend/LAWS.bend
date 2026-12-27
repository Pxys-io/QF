# Aggregate law module.
#
# The Bend proof harness requires `PROOF.bend` to import `./LAWS.bend`.  This
# module is that stable entry point; the laws themselves live in the domain
# modules under `laws/` and are imported here so a single import exposes the
# whole suite.
import ./laws/common.bend as Common
import ./laws/accounting.bend as Accounting
import ./laws/clinical.bend as Clinical
import ./laws/finance.bend as Finance
import ./laws/inventory.bend as Inventory
import ./laws/platform.bend as Platform
import ./laws/warehouse.bend as Warehouse
