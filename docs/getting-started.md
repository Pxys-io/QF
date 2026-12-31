# Getting started

## Requirements

- Python 3.12+ (the reference environment uses Python 3.14)
- SQLite for development/tests (PostgreSQL adapter is supported by the schema layer)
- Optional: [Bend](https://bend-lang.com) for domain-law write validation
  (`curl -fsSL https://bend-lang.com/install.sh | sh`)

## Install

```bash
git clone https://github.com/Pxys-io/QF.git
cd QF
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## Run the reference HealthOS app

```bash
# Create the schema, seed baseline data and sync the migration ledger
python manage.py reset-db

# Development server
python app.py
# or: ./hms.sh status | logs | restart | reset | url

# Default login: admin / admin123 (change in production)
```

Open http://127.0.0.1:5000. The QF page runtime renders the YAML pages under `hms/pages/definitions/`.

## Run the QF Builder

The builder is a separate Flask app with its own session cookie:

```bash
DATABASE_URL=sqlite:///instance/hms.db BUILDER_PORT=5001 \
  .venv/bin/python app_builder.py
# http://127.0.0.1:5001/builder — sign in with an admin (manage_system)
```

In production nginx proxies `/builder` to `127.0.0.1:5001` (see `deploy/`). The main app redirects `GET /builder` to the standalone builder.

## Run the warehouse ERP example

```bash
./examples/warehouse_erp/run.sh reset-db    # isolated SQLite DB + demo seed
./examples/warehouse_erp/run.sh serve       # http://127.0.0.1:5050
```

The dashboard demonstrates KPI metric widgets, a recent-items list, a stock chart, quick-action buttons, a shared `_shared.yaml` widget and widget-driven ERP pages.

## Run the test suite

Tests use isolated SQLite databases under `/tmp` and never touch a live database.

```bash
# Full backend + browser E2E + link check
TZ=UTC bash tests/run_all.sh

# Targeted examples
.venv/bin/python tests/qf_language.py
.venv/bin/python tests/qf_widgets.py
.venv/bin/python tests/qf_db_versioning.py
.venv/bin/python tests/warehouse_erp.py
```

Bend proofs:

```bash
cd qf/bend && bend PROOF.bend   # prints PROOF OK
```

## Your first QF page

Create `pages/hello.yaml` in a project (or `hms/pages/definitions/` for the reference app):

```yaml
key: hello.orders
version: 1
status: published
name: Orders

page:
  title: Orders
  tabs:
    - key: list
      label: Orders
      view: orders.list
      permission: view_orders
      default: true

queries:
  orders.list:
    permission: view_orders
    model: Order
    rows:
      id: id
      number: order_number
      customer: customer
      total: {field: total, format: money}
    order: [{field: id, dir: desc}]
    paginate: false

views:
  orders.list:
    type: list
    query: orders.list
    columns:
      - {key: number, label: Number}
      - {key: customer, label: Customer}
      - {key: total, label: Total}
    empty: No orders yet.
```

Add the page to `navigation.yaml`, ensure the `Order` table exists in `qf/db/tables/*.yaml`, then reload the app. Use the builder to edit visually or raw YAML.

## Next steps

- [Language overview](language/overview.md) — all concepts one by one
- [Build an ERP module](qf-erp-guide.md) — full walkthrough
- [Builder](builder.md) — visual authoring
- [Database, migrations & versioning](language/database-migrations.md) — evolving schemas safely
