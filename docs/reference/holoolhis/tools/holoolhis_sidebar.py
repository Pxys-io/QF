import sys, json
from playwright.sync_api import sync_playwright
url = sys.argv[1]
with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://localhost:9222")
    pg = b.contexts[0].pages[0]
    pg.goto(url, wait_until="networkidle", timeout=60000)
    print(pg.evaluate("""()=>{
      const sb=document.querySelector('aside,.sidebar,.side-nav,.app-sidebar,nav.sidebar');
      const cands=[...document.querySelectorAll('a')].filter(a=>{
        const r=a.getBoundingClientRect(); return r.left<120 && r.width>0;
      });
      return {
        sidebarHTML: sb?sb.outerHTML.slice(0,4000):null,
        leftLinks: cands.map(a=>({t:a.innerText.trim(),h:a.getAttribute('href'),oh:a.outerHTML.slice(0,160)})),
        navText: document.body.innerText.slice(0,600)
      };
    }"""))
    b.close()
