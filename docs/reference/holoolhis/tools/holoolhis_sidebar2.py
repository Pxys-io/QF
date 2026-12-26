import sys, json, time
from playwright.sync_api import sync_playwright
url = sys.argv[1]
with sync_playwright() as p:
    b = p.chromium.connect_over_cdp("http://localhost:9222")
    pg = b.contexts[0].pages[0]
    pg.goto(url, wait_until="networkidle", timeout=60000)
    time.sleep(0.5)
    print(pg.evaluate("""()=>{
      const a=[...document.querySelectorAll('a')].find(x=>x.innerText.trim()==='Nurse');
      let c=a; for(let i=0;i<4 && c.parentElement;i++) c=c.parentElement;
      return {html:c.outerHTML.slice(0,6000)};
    }"""))
    b.close()
