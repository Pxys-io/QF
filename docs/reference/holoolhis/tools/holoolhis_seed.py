import sys, json, time
sys.path.insert(0, "/home/pxy/HMS-rewrite/scripts")
from playwright.sync_api import sync_playwright
import holoolhis_lib as H

OUT = "/home/pxy/HMS-rewrite/docs/reference/holoolhis"

with sync_playwright() as p:
    # guest context for login page
    b = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True, args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width":1440,"height":900}, locale="en-US")
    pg = ctx.new_page()
    pg.goto("https://boulaq.docuin.com/login?ReturnUrl=%2Finpat%2Ftests", wait_until="networkidle", timeout=60000)
    time.sleep(1)
    info = H.dump(pg)
    pg.screenshot(path=f"{OUT}/screens/01-login.png", full_page=True)
    print("login stored", H.store(info, "01-login.png"))
    b.close()

    # authenticated dashboard
    b = p.chromium.connect_over_cdp("http://localhost:9222")
    page = b.contexts[0].pages[0]
    info, n = H.visit(page, "https://boulaq.docuin.com/admin/modules", "02-dashboard")
    print("dashboard stored", n)
    b.close()
