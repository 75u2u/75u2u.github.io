"""大会優勝デッキを取り込み、data/meta_decks.json を更新する（GitHub Actions から毎日実行）。

  python tools/update_meta.py            # gcg-db.com から取得して更新
  python tools/update_meta.py page.html  # 保存した HTML から更新（動作確認用）

・カード番号は画像ファイル名（…/GD01-066_….png）と直後の「x3」から読み取る。
・50枚で、カードデータに存在し、大会ルールに合うリストだけを採用する。
・採用できたリストが MIN_DECKS 件に満たないときは、既存ファイルを書き換えない（サイト側の構造変更への安全策）。
"""
import datetime, json, os, re, sys, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "py"))
OUT = os.path.join(ROOT, "data", "meta_decks.json")
URL = "https://gcg-db.com/"
MIN_DECKS = 8
COLOR = {"青": "blue", "緑": "green", "赤": "red", "白": "white", "紫": "purple"}
ARCH = [  # (必要なカード, 名前, AI)
    ("GD05-066", "赤白MF", "mf_s"), ("GD05-002", "青白ストフリ", "default_s"), ("ST13-001", "緑紫ネオ・ジオン", "aggro2_s"),
    ("GD05-017", "青緑ロンド・ベル", "aggro2_s"), ("GD06-033", "赤白ZZ", "g_def_kd_s"),
]
BY_COLORS = {"青白": ("青白", "default_s"), "赤白": ("赤白", "g_def_kd_s"), "緑紫": ("緑紫アグロ", "aggro2_s"), "青緑": ("青緑", "aggro2_s"),
             "青紫": ("青紫アグロ", "aggro2_s"), "赤紫": ("赤紫アグロ", "aggro2_s")}
CARD = re.compile(r"([A-Z]{1,4}\d{0,2}-\d{3})[^\"'>\s]*\.(?:png|webp|jpg)[^<]*?(?:<[^>]*>\s*)*[x×]\s*(\d)", re.S)
HEAD = re.compile(r"<h[1-6][^>]*>(.*?)</h[1-6]>", re.S)
TAG = re.compile(r"<[^>]+>")


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (gcg-web deck updater)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def parse(html):
    """見出し（色）とカード画像の並びを順に読み、50枚たまるごとに1デッキとして切り出す。"""
    events = [(m.start(), "h", TAG.sub("", m.group(1)).strip()) for m in HEAD.finditer(html)]
    events += [(m.start(), "c", (m.group(1), int(m.group(2)))) for m in CARD.finditer(html)]
    events.sort(key=lambda e: e[0])
    decks, cur, n, color, start = [], {}, 0, "", 0
    for pos, kind, val in events:
        if kind == "h":
            if re.fullmatch(r"[青緑赤白紫]{2}", val):
                color = val
            cur, n, start = {}, 0, pos
            continue
        if n == 0:
            start = pos
        cid, k = val
        cur[cid] = cur.get(cid, 0) + k; n += k
        if n >= 50:
            if n == 50:
                seg = html[max(0, start - 1500):start]
                gt, lt = seg.find(">"), seg.find("<")
                if gt >= 0 and (lt < 0 or gt < lt):      # 切り出しがタグの途中から始まった場合
                    seg = seg[gt + 1:]
                seg = seg[:seg.rfind("<")] if seg.rfind("<") > seg.rfind(">") else seg
                ctx = re.sub(r"\s+", " ", re.sub(r"\b[x×]\s*\d\b", " ", TAG.sub(" ", seg))).strip()[-60:]
                ctx = re.sub(r"^.*?(?=ニュータイプチャレンジ|店舗|チャンピオンシップ)", "", ctx)   # 前に混じるページ番号などを落とす
                decks.append({"color": color, "context": ctx, "cards": cur})
            cur, n = {}, 0
    return decks


def classify(d):
    for cid, name, ai in ARCH:
        if d["cards"].get(cid, 0) >= 3:
            return name, ai
    return BY_COLORS.get(d["color"], (d["color"] or "その他", "default_s"))


def main():
    html = open(sys.argv[1], encoding="utf-8").read() if len(sys.argv) > 1 else fetch(URL)
    import sim
    os.chdir(ROOT)
    sim._init(["data/cards_gcg.json"])
    found = parse(html)
    out, seen = [], set()
    for d in found:
        key = json.dumps(d["cards"], sort_keys=True)
        if key in seen or sim.validate(d["cards"], sim._POOL):
            continue
        seen.add(key)
        arch, ai = classify(d)
        out.append({"id": f"auto_{len(out):03d}", "arch": arch, "event": d["context"] or "大会優勝", "ai": ai, "weight": 1, "cards": d["cards"]})
    print(f"読み取り {len(found)} 件 / 採用 {len(out)} 件")
    if len(out) < MIN_DECKS:
        print(f"採用が {MIN_DECKS} 件未満のため、既存の meta_decks.json を残します。")
        return 0
    n_arch = {}
    for d in out:
        n_arch[d["arch"]] = n_arch.get(d["arch"], 0) + 1
    keep = []
    for d in out:   # 1タイプ最大4件まで。重みはタイプの件数（=環境での多さ）を等分
        same = [x for x in keep if x["arch"] == d["arch"]]
        if len(same) < 4:
            keep.append(d)
    for d in keep:
        d["weight"] = round(n_arch[d["arch"]] / min(4, n_arch[d["arch"]]), 2)
    json.dump({"updated": datetime.date.today().isoformat(), "source": "gcg-db.com の優勝デッキ（自動取り込み）", "decks": keep},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print("更新しました:", {k: v for k, v in n_arch.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
