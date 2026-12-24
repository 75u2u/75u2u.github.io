"""日本語名がまだ無いカードの名前を、公式の日本語カードページから取り込む（data/ja.json）。読めないカードは英語名のまま表示される"""
import html, json, os, re, sys, time, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); P = os.path.join(ROOT, "data", "ja.json")
URL = "https://www.gundam-gcg.com/jp/cards/detail.php?detailSearch="


def parse(page, cid):
    """カード画像（…/<番号>.webp）の alt がカード名"""
    for tag in re.findall(r"<img\b[^>]*>", page):
        if re.search(rf"/{re.escape(cid)}\.webp", tag):
            m = re.search(r'\balt="([^"]+)"', tag)
            if m and re.search(r"[^\x00-\x7f]|GQ|GF", m[1]):
                return re.sub(r"\s*（\s*", "（", html.unescape(m[1]).replace("(", "（").replace(")", "）")).strip()


def main(ids=None, limit=60):
    ja = json.load(open(P, encoding="utf-8")); cards = json.load(open(os.path.join(ROOT, "data", "cards_gcg.json"), encoding="utf-8"))["cards"]
    check = bool(ids); todo = ids or [c["id"] for c in cards if c["id"] not in ja["names"]][:limit]; n = 0
    for cid in todo:
        try:
            req = urllib.request.Request(URL + cid, headers={"User-Agent": "Mozilla/5.0 (gcg-sim)"})
            nm = parse(urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace"), cid)
        except Exception as e:
            print("::warning::日本語名の取得に失敗", cid, e); break
        if check: print("確認", cid, "公式:", nm, "／登録済み:", ja["names"].get(cid)); continue
        if nm: ja["names"][cid] = nm; n += 1; print("追加", cid, nm)
        else: print("名前を読めませんでした", cid)
        time.sleep(1)
    if n: json.dump(ja, open(P, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"日本語名: 追加 {n}件 / 未登録 {sum(c['id'] not in ja['names'] for c in cards)}件")


if __name__ == "__main__":
    main(sys.argv[1:])
