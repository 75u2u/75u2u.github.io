"""data/version.json を書く（ブラウザのキャッシュ更新と「最終更新」表示に使う）。"""
import datetime, hashlib, json, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
h = hashlib.sha1()
for d, _, fs in sorted(os.walk(ROOT)):
    if {".git", "__pycache__"} & set(os.path.relpath(d, ROOT).split(os.sep)): continue
    for f in sorted(fs):
        if f.endswith((".py", ".json", ".js", ".html")) and f != "version.json":
            h.update(open(os.path.join(d, f), "rb").read())
p = os.path.join(ROOT, "data", "version.json")
old = json.load(open(p)) if os.path.exists(p) else {}
ch = hashlib.sha1(open(os.path.join(ROOT, "data", "cards_gcg.json"), "rb").read()).hexdigest()
today = datetime.date.today().isoformat()
new = {"built": h.hexdigest()[:12], "cards_hash": ch, "cards_updated": old.get("cards_updated", today) if old.get("cards_hash") == ch else today}
json.dump(new, open(p, "w")); print(new)
