import json, sys
d = json.load(open("/home/pxy/HMS-rewrite/docs/reference/holoolhis/raw/pages.json"))
key = sys.argv[1]
for rec in d:
    if key in rec["url"]:
        print("URL:", rec["url"]); print("TITLE:", rec["title"])
        print("SHOT:", rec.get("screenshot"))
        print("HEADINGS:", rec["headings"])
        print("CRUMBS:", rec.get("crumbs"))
        print("TABS:", rec.get("tabs"))
        print("\n== FORMS ==")
        for f in rec["forms"]:
            print(f"[{f['method']}] {f['action']}  id={f['id']}  cls={f['cls']}")
            for fl in f["fields"]:
                opts = ""
                if fl.get("options"):
                    opts = " OPTIONS=" + ", ".join(f"{o['t']}" for o in fl["options"][:25])
                print(f"  {fl['tag']}[{fl['type']}] name={fl['name']!r} id={fl['id']!r} label={fl['label']!r} req={fl['required']} ph={fl['placeholder']!r} val={str(fl.get('value'))[:40]!r}{opts}")
        print("\n== TABLES ==")
        for t in rec["tables"]:
            print(" headers:", t["headers"])
            print(" rows:", t["row_count"], "first:", t["first_row"])
            print(" actions:", t["row_actions"])
        print("\n== BUTTONS ==", [b["text"] + ("*" if b.get("disabled") else "") for b in rec["buttons"]])
        print("\n== LINKS ==")
        for l in rec["links"]:
            print("  ", repr(l["text"][:70]), "->", l["href"])
        print("\n== BADGES ==", rec.get("badges"))
        print("\n== MODALS ==", rec.get("modals"))
        print("\n== BODY ==")
        print(rec.get("bodySnippet","")[:3000])
        break
