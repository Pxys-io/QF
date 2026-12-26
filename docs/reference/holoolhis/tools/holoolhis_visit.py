import sys, json, time
sys.path.insert(0, "/home/pxy/HMS-rewrite/scripts")
from playwright.sync_api import sync_playwright
import holoolhis_lib as H

url = sys.argv[1]
name = sys.argv[2] if len(sys.argv) > 2 else None

with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp("http://localhost:9222")
    ctx = browser.contexts[0]
    page = ctx.pages[0]
    info, n = H.visit(page, url, name)
    print(json.dumps({k: info[k] for k in ["url","title","headings","tabs","crumbs"]}, indent=1)[:3000])
    print("\nFORMS:", len(info["forms"]))
    for f in info["forms"]:
        print(" FORM", f["method"], f["action"], "fields:", len(f["fields"]))
        for fl in f["fields"]:
            print("   -", fl["tag"], fl["type"], fl["name"], "|", fl["label"], "| req" if fl["required"] else "", "| opts" if fl.get("options") else "")
    print("\nTABLES:", len(info["tables"]))
    for t in info["tables"]:
        print("  ", t["headers"], "rows:", t["row_count"], "actions:", t["row_actions"])
    print("\nLINKS:")
    for l in info["links"][:60]:
        print("  -", l["text"][:60], "->", l["href"])
    print("\nBUTTONS:", [b["text"] for b in info["buttons"]])
    print("\nBADGES:", info["badges"][:30])
    print("\nTABS:", info["tabs"])
    print("\nTOTAL PAGES STORED:", n)
    browser.close()
