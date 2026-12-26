import sys, json, time, urllib.parse, re
sys.path.insert(0, "/home/pxy/HMS-rewrite/scripts")
from playwright.sync_api import sync_playwright
import holoolhis_lib as H

# usage: crawler.py <seed_url> <module_prefix> <start_index> <max_pages> [label]
seed = sys.argv[1]
prefix = sys.argv[2]
start = int(sys.argv[3])
limit = int(sys.argv[4])
label = sys.argv[5] if len(sys.argv) > 5 else prefix.strip("/").replace("/", "-")

MUTATE_WORDS = H.MUTATE_RE

def safe(href, base_host="boulaq.docuin.com"):
    if not href: return False
    if href.startswith("javascript:") or href.startswith("#") or href.startswith("mailto:"): return False
    if href.startswith("/logout"): return False
    p = urllib.parse.urlparse(href if href.startswith("http") else "https://" + base_host + href)
    if p.netloc != base_host: return False
    if p.path.lower().startswith("/logout"): return False
    if p.path != "/" and not p.path.startswith(prefix):
        # allow module-level shared links only if in prefix
        return False
    # inspect href for mutation keywords. GET form-rendering pages are allowed
    # only when they are query-less and clearly a "new/create" page.
    formpage = bool(re.search(r"/(new|create|add)[a-z]*/?$", p.path, re.I))
    if MUTATE_WORDS.search(p.path) and not p.path.rstrip("/").endswith("dashboard") and not (formpage and not p.query):
        return False
    if p.query and MUTATE_WORDS.search(p.query):
        return False
    return True

with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp("http://localhost:9222")
    ctx = browser.contexts[0]
    page = ctx.pages[0]
    seen = set()
    queue = [seed]
    count = 0
    idx = start
    while queue and count < limit:
        url = queue.pop(0)
        norm = url.split("#")[0]
        if norm in seen: continue
        seen.add(norm)
        try:
            info, n = H.visit(page, norm, f"{idx:02d}-{label}-{H.slug(norm)[:60]}")
        except Exception as e:
            print("ERR", norm, str(e)[:120]); continue
        count += 1; idx += 1
        print(f"[{count}] {info['title']} | {norm} | forms={len(info['forms'])} tables={len(info['tables'])}")
        # enqueue safe links (visible + sidebar + topnav)
        all_links = info["links"] + info.get("sidebar_links", []) + info.get("topnav", []) + info.get("hidden_links", [])
        for l in all_links:
            href = l.get("href") or ""
            if not safe(href): continue
            full = urllib.parse.urljoin(norm, href)
            full = full.split("#")[0]
            if full not in seen and full not in queue:
                queue.append(full)
        # also enqueue module tabs only
        time.sleep(0.4)
    print("VISITED", count, "QUEUE LEFT", len(queue))
    browser.close()
