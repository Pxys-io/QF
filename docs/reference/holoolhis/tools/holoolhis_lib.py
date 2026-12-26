"""Shared read-only page inspection helpers for HoloolHIS recon."""
import json, os, re, time

OUT = "/home/pxy/HMS-rewrite/docs/reference/holoolhis"
PAGES_JSON = f"{OUT}/raw/pages.json"

MUTATE_RE = re.compile(
    r"(delete|remove|destroy|edit|update|create|new|add|save|submit|approve|reject|"
    r"pay|refund|discharge|admit|transfer|void|cancel|post|send|complete|confirm|"
    r"logout|signout|reset|kill|archive|restore|assign|close|open|start|finish|"
    r"punch|checkin|checkout|generate|issue|apply|renew|revoke|lock|unlock)", re.I)

SAFE_QUERY = re.compile(r"^(page|p|pageindex|pageIndex|pagesize|sort|sortdir|q|search|filter|status|date|from|to|type|id)$", re.I)


def slug(u):
    s = re.sub(r"^https?://[^/]+", "", u)
    s = re.sub(r"[?&=]", "-", s)
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")
    return s[:110].lower() or "root"


def dump(page):
    return page.evaluate(r"""() => {
      const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
      const txt = el => (el.innerText || el.textContent || '').replace(/\s+/g,' ').trim();
      const lab = el => {
        if (el.id){ const l=document.querySelector('label[for="'+CSS.escape(el.id)+'"]'); if(l) return txt(l); }
        const p = el.closest('label'); if (p) return txt(p);
        const g = el.closest('.form-group,.field,.mb-3,.form-field,td,div');
        if (g){ const l=g.querySelector('label'); if(l) return txt(l); }
        return '';
      };
      const field = e => ({
        tag: e.tagName.toLowerCase(), type: (e.type||''), name: e.name||'', id: e.id||'',
        label: lab(e), placeholder: e.getAttribute('placeholder')||'',
        required: !!e.required, disabled: !!e.disabled, readonly: !!e.readOnly,
        pattern: e.getAttribute('pattern')||'', min: e.getAttribute('min')||'',
        max: e.getAttribute('max')||'', maxlength: e.getAttribute('maxlength')||'',
        autocomplete: e.getAttribute('autocomplete')||'',
        value: (e.type==='password'||e.type==='hidden') ? '' : (e.value||''),
        options: e.tagName==='SELECT' ? [...e.options].slice(0,80).map(o=>({v:o.value,t:txt(o),sel:o.selected})) : undefined,
        checked: e.type==='checkbox'||e.type==='radio' ? !!e.checked : undefined,
        help: (()=>{const n=e.nextElementSibling; return n && (n.classList.contains('help-text')||n.classList.contains('form-text')||n.classList.contains('text-muted'))?txt(n):''})()
      });
      const forms = [...document.querySelectorAll('form')].map(f=>({
        action: f.getAttribute('action')||'', method: (f.getAttribute('method')||'get').toLowerCase(),
        id: f.id||'', cls: (f.className||'').toString().slice(0,100),
        fields: [...f.querySelectorAll('input,select,textarea')].filter(e=>vis(e)||e.type==='hidden').map(field)
      }));
      const tables = [...document.querySelectorAll('table')].map(t=>{
        const heads = [...t.querySelectorAll('thead th')].map(h=>txt(h));
        const rows = [...t.querySelectorAll('tbody tr')];
        const cols = heads.length ? heads : (rows[0]?[...rows[0].querySelectorAll('td')].map(c=>txt(c).slice(0,30)):[]);
        return {id:t.id||'', cls:(t.className||'').toString().slice(0,80), headers:cols,
                row_count: rows.length,
                first_row: rows[0]?[...rows[0].querySelectorAll('td')].map(c=>txt(c).slice(0,60)):[],
                row_actions: rows[0]?[...rows[0].querySelectorAll('a,button')].map(b=>txt(b)).filter(Boolean).slice(0,15):[]};
      });
      const links = [...document.querySelectorAll('a[href]')].filter(a=>vis(a)).map(a=>({
        text: txt(a).slice(0,90), href: a.getAttribute('href'),
        title: a.getAttribute('title')||'', cls:(a.className||'').toString().slice(0,70)
      }));
      const buttons = [...document.querySelectorAll('button,input[type=submit],input[type=button]')].filter(vis).map(b=>({
        text: (txt(b)||b.value||'').trim().slice(0,60), type: b.type||'', tag:b.tagName.toLowerCase(),
        cls:(b.className||'').toString().slice(0,60), disabled: !!b.disabled
      }));
      const tabs = [...document.querySelectorAll('[role=tab],.nav-tabs a,.nav-tabs button,.nav-pills a,.nav-pills button,.tab-link,.subtabs a')].map(t=>({
        text: txt(t).slice(0,50), href: t.getAttribute('href')||'', active: t.classList.contains('active')||t.getAttribute('aria-selected')==='true'
      }));
      const badges = [...document.querySelectorAll('.badge,.status,.status-badge,.tag,.chip,.label')].map(b=>txt(b)).filter(Boolean).slice(0,60);
      const crumbs = [...document.querySelectorAll('.breadcrumb a,.breadcrumb li,.breadcrumbs a,.breadcrumbs span')].map(c=>txt(c)).filter(Boolean);
      const sidebar_links = [...document.querySelectorAll('#sidebar-menu a[href], .sidebar a[href], .main_menu a[href], .side_menu a[href], .left_col a[href]')].map(a=>({
        text: txt(a).slice(0,70), href: a.getAttribute('href')
      })).filter(x=>x.href && !x.href.startsWith('#'));
      const hidden_links = [...document.querySelectorAll('a[href]')].filter(a=>!vis(a)).map(a=>({
        text: txt(a).slice(0,70), href: a.getAttribute('href'), cls:(a.className||'').toString().slice(0,60)
      })).filter(x=>x.href && !x.href.startsWith('#') && !x.href.startsWith('javascript'));
      const topnav = [...document.querySelectorAll('.top_nav a[href], .nav_menu a[href], .header-nav a[href]')].map(a=>({
        text: txt(a).slice(0,60), href: a.getAttribute('href')
      }));
      const selects = [...document.querySelectorAll('select')].map(s=>({name:s.name,id:s.id,label:lab(s),options:[...s.options].slice(0,40).map(o=>o.text.trim())}));
      return {
        url: location.href, title: document.title,
        headings: [...document.querySelectorAll('h1,h2,h3,h4,h5')].filter(vis).map(h=>txt(h)).filter(Boolean).slice(0,40),
        crumbs, tabs, forms, tables, links, buttons, badges, selects, sidebar_links, hidden_links, topnav,
        modals: [...document.querySelectorAll('.modal,.dialog,[role=dialog]')].filter(vis).map(m=>txt(m).slice(0,400)),
        bodySnippet: (document.body.innerText||'').replace(/\n{2,}/g,'\n').slice(0,2500)
      };
    }""")


def store(page_info, screenshot=None):
    data = []
    if os.path.exists(PAGES_JSON):
        try:
            data = json.load(open(PAGES_JSON))
        except Exception:
            data = []
    data = [d for d in data if d.get("url") != page_info["url"]]
    rec = dict(page_info)
    if screenshot:
        rec["screenshot"] = screenshot
    data.append(rec)
    os.makedirs(os.path.dirname(PAGES_JSON), exist_ok=True)
    tmp = PAGES_JSON + ".tmp"
    json.dump(data, open(tmp, "w"), indent=1)
    os.replace(tmp, PAGES_JSON)
    return len(data)


def visit(page, url, name=None, do_shot=True, delay=0.9):
    page.goto(url, wait_until="networkidle", timeout=60000)
    time.sleep(delay)
    info = dump(page)
    shot = None
    if do_shot:
        shot = f"{name}.png" if name else f"{slug(url)}.png"
        try:
            page.screenshot(path=f"{OUT}/screens/{shot}", full_page=True)
        except Exception:
            shot = None
    n = store(info, shot)
    return info, n
