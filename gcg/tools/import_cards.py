"""全カードデータベースをインターネットから取得し、シミュレータ形式に変換する。

  python import_cards.py              # ダウンロードして data/cards_gcg.json を更新
  python import_cards.py --offline    # 前回ダウンロードしたキャッシュから再変換
  python import_cards.py --report     # 変換できなかった効果テキストの一覧を表示

データ元: yzRobo/gcg-api（公式カードリストを毎週取得している非公式データセット）
  https://github.com/yzRobo/gcg-api

・手作業で調整したカード（"auto" が付いていないもの）は効果定義を残し、Lv/コスト/AP/HP/色などの
  数値だけを公式データと照合して、食い違いを報告する（--fix-stats で数値を公式に合わせる）。
・それ以外のカードは効果テキストを定型文パターンで自動変換し、"auto": true を付ける。
  変換できなかった文は "unparsed" に英文のまま残す（最適化ではこうしたカードを候補から外せる）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE, "data", "cards_gcg.json")
CACHE = os.path.join(BASE, "data", "gcgapi_cards.json")
SOURCES = [
    "https://raw.githubusercontent.com/yzRobo/gcg-api/main/data/cards.json",
    "https://api.gcgapi.com/v1/bulk",   # NDJSON
]
TYPE_MAP = {"UNIT": "unit", "PILOT": "pilot", "COMMAND": "command", "BASE": "base"}
KW_MAP = {"Blocker": "blocker", "Repair": "repair", "Breach": "breach", "High-Maneuver": "high_maneuver",
          "Suppression": "suppression", "First Strike": "first_strike", "Support": "support"}
TRIGGER_MAP = {"Deploy": "deploy", "Attack": "attack", "Destroyed": "destroyed", "When Paired": "paired",
               "When Linked": "linked", "Burst": "burst", "Main": "main", "Action": "main"}
NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3}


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


# ------------------------------------------------------------------ 効果テキストの変換
def _n(s):
    s = s.strip().lower()
    return NUM.get(s, int(s) if s.isdigit() else 1)


KNOWN_FILTER = [
    (r"with (\d+) hp\b", "hp_exactly"),
    (r"(\d+) or less hp", "max_hp"), (r"(\d+) or less ap", "max_ap"), (r"lv\.?\s*(\d+) or lower", "max_level"),
]


def _target_filter(t, strict=False):
    """'enemy Unit with 3 or less HP that is Lv.4 or lower' などから条件を抜き出す（大文字小文字を区別しない）。
    strict=True のときは、読めない条件が残っていれば None を返す（黙って無視しない）。"""
    e = {}
    low = t.lower()
    rest = low
    for pat, key in KNOWN_FILTER:
        m = re.search(pat, low)
        if m:
            e[key] = int(m.group(1))
            rest = rest.replace(m.group(0), " ")
    if re.search(r"\brested\b", low):
        e["rested_only"] = True
        rest = re.sub(r"\brested\b", " ", rest)
    if re.search(r"\bactive\b", low):
        e["active_only"] = True
        rest = re.sub(r"\bactive\b", " ", rest)
    if "other than link units" in low:
        e["exclude_link"] = True
        rest = rest.replace("other than link units", " ")
    if "with <blocker>" in low:
        e["blocker_only"] = True
        rest = rest.replace("with <blocker>", " ")
    if strict:
        leftover = re.sub(r"\b(that|are|is|with|and|enemy|units?|the|of|all)\b", " ", rest)
        if re.sub(r"[\s.,]", "", leftover):
            return None
    return e


def parse_sentence(s, ctype):
    """1文を効果アクションのリストに変換。変換できなければ None。"""
    s = s.strip().rstrip(".").strip()
    s = re.sub(r"^You may ", "", s)
    if not s:
        return []
    low = s.lower()
    m = re.match(r"look at the top (?:(\d+|one|two|three) )?cards? of your deck.*?(?:reveal|choose) (?:1|up to 1) (.*?)card", low)
    if m and "add it to your hand" in low:
        traits = re.findall(r"\(([^()]+)\)", s[s.lower().find("reveal"):])
        typ = "pilot" if "pilot card" in low else ("command" if "command card" in low else
                                                    ("unit" if "unit card" in low else None))
        e = {"action": "dig", "n": _n(m.group(1) or "1"), "traits": traits[:2]}
        if typ is None:
            e["any_type"] = True
        else:
            e["type"] = typ
        return [e]
    m = re.match(r"choose 1 enemy player\.? deal (\d+) damage to (?:it|them)", low)
    if m:
        return [{"action": "shield_damage", "amount": int(m.group(1))}]
    m = re.match(r"deal (\d+) damage to all units(.*)", low)
    if m:
        f = _target_filter(m.group(2), strict=True)
        return None if f is None else [{"action": "damage_all", "amount": int(m.group(1)), "both": True, **f}]
    m = re.match(r"(?:choose (\d+) (?:of your|friendly)[^.]*units?\.?|this unit)\s*(?:it |they )?gains? <([a-z\- ]+?)(?: (\d+))?>", low)
    if m and KW_MAP.get(m.group(2).title().replace("Maneuver", "Maneuver")):
        return [{"action": "grant_flag", "flag": KW_MAP[m.group(2).title()], **({"target": "self"} if low.startswith("this unit") else {})}]
    if low in ("add this card to your hand",):
        return [{"action": "to_hand"}]
    if re.match(r"activate this card'?s 【(main|action)】", low):
        return [{"action": "activate_self_main"}]
    if low == "deploy this card":
        return [{"action": "deploy_self" if ctype == "base" else "burst_as_unit"}]
    m = re.match(r"add (\d+|a|an|one) of your shields to your hand", low)
    if m:
        return [{"action": "shield_to_hand", "n": _n(m.group(1))}]
    m = re.match(r"draw (\d+|a|an|one|two)(?: card)?s?(?:\.? then,? discard (\d+|a|one))?\.?$", low)
    if m:
        if m.group(2):
            return [{"action": "draw_discard", "n": _n(m.group(1)), "d": _n(m.group(2))}]
        return [{"action": "draw", "n": _n(m.group(1))}]
    m = re.match(r"discard (\d+|a|one)\.? if you do,? draw (\d+|a|one|two)", low)
    if m:
        return [{"action": "discard_draw", "n": _n(m.group(2))}]
    m = re.match(r"place the top (\d+|a|one|two|three) cards? of your deck into your trash", low)
    if m:
        return [{"action": "mill", "n": _n(m.group(1))}]
    m = re.match(r"place (?:1|an) ex resource", low)
    if m:
        return [{"action": "ex_resource"}]
    # トークン配備: deploy 1 [Graze Custom]((Tekkadan)･AP2･HP2) Unit token
    m = re.search(r"deploy (\d+|a|an|one|two) (?:rested )?\[([^\]]+)\]\((.*?)AP(\d+).*?HP(\d+)\)", s, re.I)
    if m:
        traits = re.findall(r"\(([^()]+)\)", m.group(3))
        e = {"action": "deploy_token", "name": m.group(2), "ap": int(m.group(4)), "hp": int(m.group(5)),
             "traits": traits, "n": _n(m.group(1))}
        if "rested" in low:
            e["rested"] = True
        return [e]
    # 全体ダメージ
    m = re.match(r"deal (\d+) damage to all enemy units?(.*)", low)
    if m:
        f = _target_filter(m.group(2), strict=True)
        return None if f is None else [{"action": "damage_all", "amount": int(m.group(1)), **f}]
    # 対象を選ぶ系: Choose 1 (to 2) enemy Unit(s) ... . <動作>
    m = re.match(r"choose (\d+)(?: to (\d+))? ((?:rested |active |damaged |other )?enemy units?[^.]*?)\.\s*(.+)$", s, re.I)
    if m:
        n = int(m.group(2) or m.group(1))
        filt = _target_filter(m.group(3))
        act = m.group(4).lower()
        mm = re.match(r"deal (\d+) damage to (?:it|them)", act)
        if mm:
            if n > 1:
                return [{"action": "ping_enemies", "n": n, "amount": int(mm.group(1))}]
            return [{"action": "damage", "amount": int(mm.group(1)), **filt}]
        if act.startswith("rest it") or act.startswith("rest them"):
            return [{"action": "rest", **filt}] * n
        if act.startswith("destroy it") or act.startswith("destroy them"):
            return [{"action": "destroy", **filt}] * n
        if "owner's hand" in act:
            return [{"action": "bounce_hand", "n": n, **filt}]
        mm = re.match(r"(?:it|they) gets? ap-(\d+)", act)
        if mm:
            return [{"action": "debuff_ap", "amount": int(mm.group(1))}]
        return None
    # 味方強化
    m = re.match(r"(?:this unit|this card) gets ap\+(\d+)", low)
    if m:
        return [{"action": "buff", "amount": int(m.group(1)), "target": "self"}]
    m = re.match(r"choose (?:1|1 to 2) (?:of your|friendly)[^.]*units?[^.]*\.\s*(?:it|they) gets? ap\+(\d+)", low)
    if m:
        return [{"action": "buff", "amount": int(m.group(1))}]
    m = re.match(r"all (?:of )?your units get ap\+(\d+)", low)
    if m:
        return [{"action": "buff", "amount": int(m.group(1)), "target": "all"}]
    m = re.match(r"(?:this unit|it) recovers (\d+) hp", low)
    if m:
        return [{"action": "recover_self", "amount": int(m.group(1))}]
    m = re.match(r"choose 1 (?:of your|friendly)[^.]*units?[^.]*\.\s*it recovers (\d+) hp", low)
    if m:
        return [{"action": "recover", "amount": int(m.group(1))}]
    return None


CIRCLED = {"①": 1, "②": 2, "③": 3, "④": 4, "⑤": 5, "⑥": 6}


def parse_cost(cost):
    """起動効果のコロンより前（10-1-7-2）→ コストの辞書。読めなければ None。"""
    e = {}
    for part in [x.strip() for x in re.split(r"[,、]", cost) if x.strip()]:
        low = part.lower()
        if part in CIRCLED:
            e["cost"] = CIRCLED[part]
        elif low in ("rest this unit", "rest this base"):
            e["rest_self"] = True
        elif low == "destroy this unit":
            e["destroy_self"] = True
        elif re.match(r"discard (\d+)", low):
            e["discard"] = int(re.match(r"discard (\d+)", low).group(1))
        elif re.match(r"rest (\d+) (?:of your |friendly )?(?:other )?", low) and "unit" in low:
            e["rest_units"] = int(re.match(r"rest (\d+)", low).group(1))
            trs = re.findall(r"\(([^()]+)\)", part)
            if trs:
                e["rest_traits"] = trs
        elif low.startswith("exile") and "trash" in low:
            m = re.search(r"exile (\d+)", low)
            e["exile_trash"] = int(m.group(1)) if m else 1
            trs = re.findall(r"\(([^()]+)\)", part)
            if trs:
                e["exile_traits"] = trs
            for ty in ("unit", "pilot", "command", "base"):
                if f"{ty} card" in low:
                    e["exile_type"] = ty
            for col in ("blue", "red", "green", "white", "purple"):
                if f"{col} card" in low:
                    e["exile_color"] = col
        else:
            return None
    return e


def parse_activation(tags, body, ctype, cond):
    """【起動･メイン】/【起動･アクション】の1行 → 効果1つ（コスト付き、動作は steps）。"""
    timing = "activate_action" if any("Action" in t for t in tags if t.startswith("Activate")) else "activate_main"
    m = re.match(r"^(.*?)[：:](.*)$", body)
    if m and not re.search(r"\(.*[：:].*\)", m.group(1)):
        cost = parse_cost(m.group(1).strip())
        text = m.group(2).strip()
    else:
        cost, text = {}, body          # 10-1-7-5: コロンも条件もなければ宣言だけで起動
    if cost is None:
        return None
    steps = []
    for sent in split_sentences(text):
        s2 = re.sub(r"^If [^,]+,\s*", "", sent)
        acts = parse_sentence(s2, ctype)
        if acts is None:
            low = s2.lower().rstrip(".")
            if re.match(r"(set this unit as active|this unit is set as active)", low):
                acts = [{"action": "set_active", "target": "self"}]
            elif re.match(r"choose 1 (?:of your )?rested", low) and "set it as active" in low:
                acts = [{"action": "set_active", "traits": re.findall(r"\(([^()]+)\)", s2),
                         "blocker": "<blocker>" in low}]
            elif re.match(r"it can'?t attack during this turn", low) and steps and steps[-1]["action"] == "set_active":
                steps[-1]["no_attack"] = True
                continue
            elif re.match(r"choose 1 (?:friendly )?units?[^.]*\.\s*it gets ap\+(\d+)", low):
                acts = [{"action": "buff", "amount": int(re.search(r"ap\+(\d+)", low).group(1))}]
            elif re.match(r"choose 1 units?[^.]*\.\s*it recovers (\d+) hp", low):
                acts = [{"action": "recover", "amount": int(re.search(r"(\d+) hp", low).group(1))}]
            else:
                return None
        steps.extend(acts)
    if not steps:
        return None
    e = {"trigger": timing, **cost, **cond}
    if "Once per Turn" in tags:
        e["once"] = True
    if len(steps) == 1:
        e.update(steps[0])
    else:
        e["action"] = "multi"
        e["steps"] = steps
    return e


def split_sentences(body):
    # 「Choose ～. Deal ～」のように対象選択と動作が別文になっているのを1組に保つ
    body = re.sub(r"Lv\.\s*", "Lv", body)
    parts = [p.strip() for p in re.split(r"(?<=[.!])\s+", body) if p.strip()]
    out = []
    for p in parts:
        prev = re.sub(r"^(if [^,]+,\s*|you may\s+)", "", out[-1], flags=re.I) if out else ""
        if out and re.match(r"then,? discard", p, re.I) and re.match(r"draw ", prev, re.I):
            out[-1] = out[-1] + " " + p
        elif out and re.match(r"(deal|rest|destroy|return it|return them|it gets|they get|it gains|they gain|"
                            r"it recovers|exile|set it)\b", p, re.I) and re.match(r"choose ", prev, re.I):
            out[-1] = out[-1] + " " + p
        else:
            out.append(p)
    # デッキ上を見て加える一連の文は1つにまとめる
    if any(re.match(r"look at the top", p, re.I) for p in out):
        return [" ".join(out)]
    return out


def parse_effect_text(text, ctype):
    """公式効果テキスト全体 → (effects, keywords, unparsed, flags)"""
    effects, kws, unparsed, flags = [], {}, [], {}
    if not text or text.strip() in ("-", ""):
        return effects, kws, unparsed, flags
    text = re.sub(r"(<[^>]+>)\s*\([^)]*\)", r"\1", text)          # キーワードの注釈文を除去
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("("):
            continue
        lead = re.match(r"^((?:【[^】]+】\s*/?\s*)+)", line)
        tags = re.findall(r"【([^】]+)】", lead.group(1)) if lead else []
        qual = {}
        norm = []
        for t in tags:   # 13-2-9-2 / 13-2-10-2: 【ペア時･(条件)パイロット】【ペア中･(条件)パイロット】
            mq = re.match(r"(When Paired|During Pair)[･・](.+?)\s*Pilot$", t)
            if mq:
                q = mq.group(2)
                trs = re.findall(r"\(([^()]+)\)", q)
                if trs:
                    qual["if_pilot_trait"] = trs
                ml = re.search(r"Lv\.?\s*(\d+) or Higher", q, re.I)
                if ml:
                    qual["if_pilot_level"] = int(ml.group(1))
                ml = re.search(r"Lv\.?\s*(\d+) or Lower", q, re.I)
                if ml:
                    qual["if_pilot_max_level"] = int(ml.group(1))
                mc = re.match(r"(Blue|Red|Green|White|Purple)$", q.strip())
                if mc:
                    qual["if_pilot_color"] = mc.group(1).lower()
                t = mq.group(1)
            norm.append(t)
        tags = norm
        body = line[lead.end():].strip() if lead else line
        body = re.sub(r"^[/\s]+", "", body)
        body = re.sub(r"\[([^\]]+)\]\s*$", "", body) if tags == ["Pilot"] else body
        if "Pilot" in tags:
            m = re.search(r"\[([^\]]+)\]", line)
            flags["pilot_command"] = m.group(1) if m else True
            continue
        cond = dict(qual)
        if "During Link" in tags:
            cond["if_link"] = True
        if "During Pair" in tags:
            cond["if_paired"] = True
        trig = None
        for t in tags:
            if t in TRIGGER_MAP:
                trig = TRIGGER_MAP[t] if trig is None or trig == "burst" and t != "Burst" else trig
                if t == "Burst":
                    trig = "burst"
                    break
        if any(t.startswith("Activate") for t in tags):
            m = re.match(r"<Support (\d+)>", body)
            if m:
                kws["support"] = int(m.group(1))
                continue
            eff = parse_activation(tags, body, ctype, dict(qual) | ({"if_link": True} if "During Link" in tags else {})
                                   | ({"if_paired": True} if "During Pair" in tags else {}))
            if eff is None:
                unparsed.append(line)
            else:
                effects.append(eff)
            continue
        if "Action" in tags:
            flags["action"] = True
            if "Main" not in tags:
                flags["action_only"] = True
        # キーワード（常在 / ペア中・リンク中）
        kwm = re.findall(r"<([A-Za-z\- ]+?)(?:\s+(\d+))?>", body)
        if kwm and trig is None:
            gained = re.search(r"(this unit )?gains? <", body, re.I)
            if re.match(r"^<", body) or (gained and gained.group(1)) or (cond and gained):
                for k, v in kwm:
                    if k in KW_MAP:
                        key = KW_MAP[k] + ("_paired" if cond else "")
                        kws[key] = int(v) if v else 1
                rest = re.sub(r"<[^>]+>", "", body).strip(" .")
                rest = re.sub(r"^(this unit )?gains?\s*", "", rest, flags=re.I).strip(" .")
                if rest and not re.match(r"^(during this turn|and)$", rest, re.I):
                    unparsed.append(line)
                continue
        if trig is None:
            unparsed.append(line)                      # 常在効果・条件付き常在効果は未対応
            continue
        ok_all = True
        for sent in split_sentences(body):
            sent = re.sub(r"^Then,\s*", "", sent)          # 5-20-2: 「Then」の後は前の部分と独立に解決
            s2 = re.sub(r"^If [^,]+,\s*", "", sent, flags=re.I)   # 「If ～,」の条件は無視して近似
            if s2 != sent and not re.match(r"^If you do,", sent, re.I):
                flags.setdefault("approx", []).append(sent)
            acts = parse_sentence(s2, ctype)
            if acts is None:
                ok_all = False
                unparsed.append(f"[{'/'.join(tags)}] {sent}")
                continue
            for a in acts:
                effects.append({"trigger": trig, **a, **cond})
        if not ok_all:
            flags["partial"] = True
    return effects, kws, unparsed, flags


# ------------------------------------------------------------------ 変換
def convert(raw):
    """公式データ1件 → シミュレータのカード定義（対象外の種類は None）。"""
    ctype = TYPE_MAP.get((raw.get("card_type") or "").upper())
    if ctype is None:
        return None
    effects, kws, unparsed, flags = parse_effect_text(raw.get("effect") or "", ctype)
    for k in raw.get("keyword_effects") or []:       # 構造化済みキーワードで補完（常在のものだけ）
        key = KW_MAP.get(k.get("keyword"))
        if key and key not in kws and f"{key}_paired" not in kws and re.search(
                rf"^<{re.escape(k['keyword'])}", raw.get("effect") or "", re.M):
            kws[key] = k.get("value") or 1
    if flags.get("action"):
        kws["action"] = 1
    if flags.get("action_only"):
        kws["action_only"] = 1
    c = {"id": raw["card_number"], "name": raw["name"], "type": ctype, "color": (raw.get("color") or "none").lower(),
         "level": raw.get("level") or 0, "cost": raw.get("cost") or 0, "traits": raw.get("traits") or [],
         "keywords": kws, "effects": effects, "auto": True}
    if ctype in ("unit", "base"):
        c["ap"], c["hp"] = raw.get("ap") or 0, raw.get("hp") or 0
    if ctype == "unit":
        c["link"] = raw.get("link_refs") or []
    if ctype == "pilot":
        c["pilot"] = {"name": raw["name"], "ap": raw.get("ap") or 0, "hp": raw.get("hp") or 0}
    if ctype == "command" and isinstance(flags.get("pilot_command"), str):
        # 3-4-6: 【パイロット】付きコマンドは、コマンド効果の代わりにパイロットとしてペアできる
        c["pilot"] = {"name": flags["pilot_command"], "ap": raw.get("ap") or 0, "hp": raw.get("hp") or 0}
    if unparsed:
        c["unparsed"] = unparsed
    if flags.get("approx"):
        c["approx"] = flags["approx"]     # 条件を無視して変換した文（最適化の候補からは既定で除外）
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


STAT_KEYS = ("level", "cost", "ap", "hp", "color")


def merge(raw_cards, db_path=DB_PATH, fix_stats=False, log=print):
    with open(db_path, encoding="utf-8") as f:
        db = json.load(f)
    old = {c["id"]: c for c in db["cards"]}
    by = dedupe(raw_cards)
    manual = {cid: c for cid, c in old.items() if not c.get("auto")}
    out, diffs, n_auto, n_full = [], [], 0, 0
    for cid, raw in sorted(by.items()):
        conv = convert(raw)
        if conv is None:
            continue
        if cid in manual:
            m = dict(manual[cid])
            for k in STAT_KEYS:
                ov = m.get(k) if k != "ap" or m["type"] != "pilot" else m.get("pilot", {}).get("ap")
                nv = conv.get(k) if k != "ap" or conv["type"] != "pilot" else conv.get("pilot", {}).get("ap")
                if k in ("ap", "hp") and m["type"] in ("command",):
                    continue
                if ov is not None and nv is not None and ov != nv:
                    diffs.append(f"{cid} {m['name']}: {k} 手作業={ov} 公式={nv}")
                    if fix_stats:
                        m[k] = nv
            m["text"] = conv["text"]
            out.append(m)
        else:
            out.append(conv)
            n_auto += 1
            n_full += "unparsed" not in conv
    # 公式データに無い手作業カード（推定値のカードなど）も残す
    for cid, m in manual.items():
        if cid not in by:
            out.append(m)
            diffs.append(f"{cid} {m['name']}: 公式データに見つかりません（手作業のまま残します）")
    db["cards"] = out
    db["source"] = "yzRobo/gcg-api (https://github.com/yzRobo/gcg-api)"
    with open(db_path + ".bak", "w", encoding="utf-8") as f:
        json.dump({"cards": list(old.values())}, f, ensure_ascii=False)
    with open(db_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=1)
    n_exact = sum(1 for c in out if c.get("auto") and not c.get("unparsed") and not c.get("approx"))
    log(f"保存: {os.path.relpath(db_path, BASE)}  全 {len(out)} 種"
        f"（手作業 {len(manual)}・自動変換 {n_auto}、うち効果を全文変換 {n_full}／条件まで正確 {n_exact}）")
    if diffs:
        log(f"\n手作業カードと公式データの食い違い {len(diffs)} 件" + ("（公式の値に修正済み）" if fix_stats else "")
            + ":")
        for d in diffs:
            log("  " + d)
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
    ap.add_argument("--fix-stats", action="store_true", help="手作業カードの数値を公式データに合わせる")
    ap.add_argument("--report", action="store_true", help="変換できなかった効果文を一覧表示")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    except Exception:   # noqa: BLE001
        pass
    if args.report:
        return report()
    raw = load_cache() if args.offline else download()
    merge(raw, fix_stats=args.fix_stats)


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
