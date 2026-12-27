"""Smoke test for a QF starter project.

Runs against the DATABASE_URL / QF_* env vars configured by `qf test`.
Verifies the starter dashboard widgets and CRUD list/form work through QF.
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from hms import create_app
from hms.extensions import db
from hms.services.qf_models import get_model


def main():
    app = create_app(auto_migrate=True)
    app.config["WTF_CSRF_ENABLED"] = False
    client = app.test_client()

    # login
    resp = client.post(
        "/auth/login",
        data={"username": "admin", "password": "admin123"},
        follow_redirects=False,
    )
    assert resp.status_code in (302, 303), resp.status_code

    # dashboard renders with widgets
    dash = client.get("/q/home.dashboard")
    assert dash.status_code == 200, dash.status_code
    body = dash.data.decode("utf-8", errors="ignore")
    assert "Total items" in body
    assert "Recent items" in body
    assert "Quick actions" in body

    # items list page renders
    items_page = client.get("/q/starter.items")
    assert items_page.status_code == 200, items_page.status_code
    body = items_page.data.decode("utf-8", errors="ignore")
    assert "New item" in body

    # new item form renders
    new_page = client.get("/q/starter.items/new")
    assert new_page.status_code == 200, new_page.status_code
    form_body = new_page.data.decode("utf-8", errors="ignore")
    assert "Name" in form_body
    assert "Create item" in form_body

    # create via QF action endpoint
    create = client.post(
        "/q/starter.items/action/starter.item.create",
        data={
            "name": "Widget A",
            "sku": "W-001",
            "description": "Test item",
            "status": "active",
            "unit_price": "12.5",
            "quantity": "3",
        },
        follow_redirects=False,
    )
    assert create.status_code in (302, 303), create.status_code

    # list shows created item
    items_page = client.get("/q/starter.items")
    assert items_page.status_code == 200
    list_body = items_page.data.decode("utf-8", errors="ignore")
    assert "Widget A" in list_body

    # model exists and row persisted
    with app.app_context():
        StarterItems = get_model("StarterItems")
        assert StarterItems is not None, "StarterItems model not loaded"
        row = StarterItems.query.filter_by(sku="W-001").one()
        assert row.name == "Widget A"

    print("STARTER SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
