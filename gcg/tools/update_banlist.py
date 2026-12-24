"""公式の「現行の禁止・制限カード」ページを読み、data/banlist.json を更新する（GitHub Actions から実行）。

  python tools/update_banlist.py            # 公式サイトから取得
  python tools/update_banlist.py page.html  # 保存した HTML から（動作確認用）

読み取りに失敗したとき・内容が不自然なとき（禁止も制限も0件、知らないカード番号など）は、今のリストを残して終了コード1を返す。
"""
import datetime, html as H, json, os, re, sys, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "banlist.json")
URL = "https://www.gundam-gcg.com/en/news/01_279.html"
ID = re.compile(r"\b((?:GD|ST|EB|PC)\d{2}-\d{3})\b")


def parse(src):
    """見出しごとに区切って、カード番号を拾う"""
    src = re.sub(r"<(script|style)\b.*?</\1>", " ", src, flags=re.S | re.I)
    ev = []
    for m in re.finditer(r"<h[1-6][^>]*>(.*?)</h[1-6]>|>([^<]+)<", src, re.S | re.I):
        if m[1] is not None:
            ev.append(("h", re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", m[1]))).strip()))
        elif m[2].strip():
            ev.append(("t", re.sub(r"\s+", " ", H.unescape(m[2])).strip()))
    out = {"banned": [], "restricted": {}, "pairs": [], "group": []}
    sec, lab, a = None, None, None
    for k, t in ev:
        if k == "h":
            low = t.lower(); lab = a = None
            m = re.search(r"restricted cards?\s*[<〈＜]\s*(\d)", low)
            sec = "banned" if re.fullmatch(r"banned cards?", low) else ("r", int(m[1])) if m else "pair" if low.startswith("banned pair") else sec if ID.search(t) or low in ("a", "b") else None
            if not (low in ("a", "b") or ID.search(t)): continue
        if sec is None: continue
        if t.strip().upper() in ("A", "B"): lab = t.strip().upper(); continue
        for c in ID.findall(t):
            if sec == "banned": out["banned"].append(c)
            elif isinstance(sec, tuple): out["restricted"][c] = sec[1]
            elif lab == "A": a = c; lab = None
            elif lab == "B" and a: out["pairs"].append([a, c]); a = lab = None
            else: out["group"].append(c)
    out["banned"] = sorted(set(out["banned"])); out["group"] = sorted(set(out["group"]))
    return out


def main():
    if len(sys.argv) > 1: src = open(sys.argv[1], encoding="utf-8").read()
    else:
        req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0 (gcg-web banlist updater)"})
        with urllib.request.urlopen(req, timeout=60) as r: src = r.read().decode("utf-8", "replace")
    p = parse(src); old = json.load(open(OUT, encoding="utf-8"))
    cards = {c["id"]: c for c in json.load(open(os.path.join(ROOT, "data", "cards_gcg.json"), encoding="utf-8"))["cards"]}
    ids = p["banned"] + list(p["restricted"]) + [c for q in p["pairs"] for c in q]
    if not p["banned"] and not p["restricted"] or not ids: raise SystemExit("禁止・制限を1件も読み取れませんでした（ページの構造が変わった可能性）。今のリストを残します。")
    unknown = [c for c in ids if c not in cards]
    if unknown: raise SystemExit(f"カードデータに無い番号があります: {unknown}。今のリストを残します。")
    vg = old["vanilla_group"]; is_v = lambda c: c in cards and (cards[c]["level"], cards[c]["cost"], cards[c].get("ap"), cards[c].get("hp")) == (vg["level"], vg["cost"], vg["ap"], vg["hp"])
    odd = [c for c in p["group"] if not is_v(c)]
    if odd: raise SystemExit(f"組み合わせを読み取れないカードがあります: {odd}。今のリストを残します。")
    new = {**old, "source": URL, "banned": p["banned"], "restricted": p["restricted"], "banned_pairs": sorted(p["pairs"]) or old["banned_pairs"], "vanilla_group": {**vg, "listed": sorted(set(vg["listed"]) | set(p["group"]))}}
    diff = [k for k in ("banned", "restricted", "banned_pairs", "vanilla_group") if new[k] != old[k]]
    new["checked"] = datetime.date.today().isoformat()
    if diff: new["changed"] = new["checked"]
    json.dump(new, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("禁止", new["banned"], "制限", new["restricted"], "禁止ペア", new["banned_pairs"], "変更:", diff or "なし")


if __name__ == "__main__":
    main()
