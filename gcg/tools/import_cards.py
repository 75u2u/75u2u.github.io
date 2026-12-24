"""全カードデータベースをインターネットから取得し、シミュレータ形式に変換する。

  python import_cards.py              # ダウンロードして data/cards_gcg.json を更新
  python import_cards.py --offline    # 前回ダウンロードしたキャッシュから再変換
  python import_cards.py --report     # 変換できなかった効果テキストの一覧を表示

データ元: yzRobo/gcg-api（公式カードリストを毎週取得している非公式データセット）
  https://github.com/yzRobo/gcg-api

・効果テキストは tools/cardtext.py が文法に沿って全文を実行形式へ変換する。変換できない文は "unparsed" に英文のまま残し、
  黙って無視はしない（--report で一覧できる）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "py")]
import engine  # noqa: E402,F401
import fx  # noqa: E402
import cardtext  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE, "data", "cards_gcg.json")
CACHE = os.path.join(BASE, "data", "gcgapi_cards.json")
SOURCES = [
    "https://raw.githubusercontent.com/yzRobo/gcg-api/main/data/cards.json",
    "https://api.gcgapi.com/v1/bulk",   # NDJSON
]
TYPE_MAP = {"UNIT": "unit", "PILOT": "pilot", "COMMAND": "command", "BASE": "base"}

# ------------------------------------------------------------------ 取得
def download(log=print):
    last = None
    for url in SOURCES:
        try:
            log(f"ダウンロード中: {url}")
            req = urllib.request.Request(url, headers={"User-Agent": "gcg-sim/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read().decode("utf-8")
            if raw.lstrip().startswith("["):
                cards = json.loads(raw)
            else:
                cards = [json.loads(l) for l in raw.splitlines() if l.strip()]
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            with open(CACHE, "w", encoding="utf-8") as f:
                json.dump(cards, f, ensure_ascii=False)
            log(f"  {len(cards)} 件を取得（キャッシュ: {os.path.relpath(CACHE, BASE)}）")
            return cards
        except Exception as e:   # noqa: BLE001
            last = e
            log(f"  失敗: {e}")
    raise SystemExit(f"カードデータを取得できませんでした: {last}")


def load_cache():
    with open(CACHE, encoding="utf-8") as f:
        return json.load(f)


# ------------------------------------------------------------------ 変換
HINT = ("damage", "damage_all", "destroy", "bounce_hand", "rest", "debuff_ap", "draw", "deploy_token", "set_active", "buff", "grant_flag", "recover", "ex_resource")


def hints(e):
    """AI が『この効果は何をするものか』を素早く見るための要約"""
    e["kinds"] = fx.kinds(e)
    ks = [k for k, _ in e["kinds"]]
    e["action"] = next((h for h in HINT if h in ks), ks[0] if ks else "other")
    amt = next((n for k, n in e["kinds"] if k == e["action"]), 1)
    e["amount"] = amt
    st = e["do"][0] if e["do"] else {}
    if st.get("op") == "on" and "lv_le" in st["sel"]:
        e["max_level"] = st["sel"]["lv_le"]
    if st.get("op") == "self":
        e["target"] = "self"
    return e


# 公式エラッタ（元データが旧文面のままのカード）: 番号 → (旧, 新)
ERRATA = {"ST12-001": ("Pilot】During your turn", "Pilot】【Once per Turn】During your turn")}


def convert(raw):
    if raw.get("effect") and raw.get("card_number") in ERRATA and "Once per Turn" not in raw["effect"]:
        raw = {**raw, "effect": raw["effect"].replace(*ERRATA[raw.get("card_number")])}
    """公式データ1件 → シミュレータのカード定義（対象外の種類は None）。効果は tools/cardtext.py が全文を変換する。"""
    ctype = TYPE_MAP.get((raw.get("card_type") or "").upper())
    if ctype is None:
        return None
    r = cardtext.compile_card(raw.get("effect") or "", ctype)
    kws, flags = r["keywords"], r["flags"]
    for k in ("action", "action_only"):
        if flags.get(k):
            kws[k] = 1
    c = {"id": raw["card_number"], "name": raw["name"], "type": ctype, "color": (raw.get("color") or "none").lower(),
         "level": raw.get("level") or 0, "cost": raw.get("cost") or 0, "traits": raw.get("traits") or [],
         "keywords": kws, "effects": [hints(e) for e in r["effects"]]}
    if r["static"]:
        c["static"] = r["static"]
    for e in c["effects"]:
        for s in e["do"]:
            if s["op"] == "pair_self":
                kws["pilot_from_trash"] = 1
                if s["f"].get("traits"):
                    kws["pair_trait"] = s["f"]["traits"][0]
    if flags.get("also_named"):
        c["also_named"] = flags["also_named"]
    if ctype in ("unit", "base"):
        c["ap"], c["hp"] = raw.get("ap") or 0, raw.get("hp") or 0
    if ctype == "unit":
        c["link"] = raw.get("link_refs") or []
    if ctype == "pilot":
        c["pilot"] = {"name": raw["name"], "ap": raw.get("ap") or 0, "hp": raw.get("hp") or 0}
    if ctype == "command" and isinstance(flags.get("pilot_command"), str):
        # 3-4-6: 【パイロット】付きコマンドは、コマンド効果の代わりにパイロットとしてペアできる
        c["pilot"] = {"name": flags["pilot_command"], "ap": raw.get("ap") or 0, "hp": raw.get("hp") or 0}
    if r["unparsed"]:
        c["unparsed"] = r["unparsed"]
    c["text"] = raw.get("effect") or ""
    return c


def dedupe(raw_cards):
    by = {}
    for r in raw_cards:
        cid = r.get("card_number")
        if not cid:
            continue
        cur = by.get(cid)
        # 元の収録弾（card_number の接頭辞と set_code が一致するもの）を優先
        if cur is None or (r.get("set_code") == cid.split("-")[0] and cur.get("set_code") != cid.split("-")[0]):
            by[cid] = r
    return by


def merge(raw_cards, db_path=DB_PATH, log=print):
    """公式データから全カードを作り直す。数値・効果とも公式の値をそのまま使う。"""
    with open(db_path, encoding="utf-8") as f:
        db = json.load(f)
    old = {c["id"]: c for c in db["cards"]}
    out = [c for c in (convert(r) for _, r in sorted(dedupe(raw_cards).items())) if c is not None]
    if len(out) < len(old) * 0.95:
        raise SystemExit(f"取得したカードが少なすぎます（{len(out)} / 前回 {len(old)}）。更新を中止します。")
    db["cards"] = out
    db["schema"] = 3
    db["note"] = "効果は公式テキストを tools/cardtext.py で変換したもの（py/fx.py が実行）"
    db["source"] = "yzRobo/gcg-api (https://github.com/yzRobo/gcg-api)"
    with open(db_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, separators=(",", ":"))
    bad = [c["id"] for c in out if c.get("unparsed")]
    log(f"保存: {os.path.relpath(db_path, BASE)}  全 {len(out)} 種（効果を全文変換 {len(out) - len(bad)}・一部未対応 {len(bad)} {bad[:20]}）")
    return out


def report(db_path=DB_PATH, log=print):
    with open(db_path, encoding="utf-8") as f:
        cards = json.load(f)["cards"]
    bad = [c for c in cards if c.get("unparsed")]
    log(f"未対応の効果文があるカード: {len(bad)} / {len(cards)}")
    for c in bad:
        log(f"\n{c['id']} {c['name']}")
        for u in c["unparsed"]:
            log("   " + u)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="ダウンロードせずキャッシュから変換")
    ap.add_argument("--report", action="store_true", help="変換できなかった効果文を一覧表示")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    except Exception:   # noqa: BLE001
        pass
    if args.report:
        return report()
    raw = load_cache() if args.offline else download()
    merge(raw)


if __name__ == "__main__":
    main()


# ------------------------------------------------------------------ ブラウザ（Pyodide）用
def merge_texts(raw_text, db_text):
    """公式データ（JSON か NDJSON の文字列）と今のカードDB（JSON 文字列）から、新しいカードDBを作って返す。
    ファイルは一時領域だけを使う。戻り値は JSON 文字列: {"db": 新DBの文字列, "added": [新しいカード番号], "total": 件数}"""
    import tempfile
    raw = json.loads(raw_text) if raw_text.lstrip().startswith("[") else [json.loads(l) for l in raw_text.splitlines() if l.strip()]
    old_ids = {c["id"] for c in json.loads(db_text)["cards"]}
    d = tempfile.mkdtemp()
    p = os.path.join(d, "cards.json")
    with open(p, "w", encoding="utf-8") as f:
        f.write(db_text)
    out = merge(raw, db_path=p, log=lambda *a, **k: None)
    with open(p, encoding="utf-8") as f:
        new_text = f.read()
    added = sorted(c["id"] for c in out if c["id"] not in old_ids)
    return json.dumps({"db": new_text, "added": added, "total": len(out)}, ensure_ascii=False)
