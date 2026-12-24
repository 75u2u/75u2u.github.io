"""カードの英文テキスト → 実行形式（py/fx.py が解釈）への変換器。

compile_card(text, ctype) → {"effects": [...], "static": [...], "keywords": {...}, "flags": {...}, "unparsed": [...]}
読めない文は unparsed に残す（黙って無視しない）。新弾もこの文法に乗っていれば自動で実装される。

■ 選択条件 sel : {"side":"me|op|any", ...条件}   ■ 手順 step : {"op": ...}   ■ 条件 cond : ["名前", 引数...]
"""
import re

KW = {"blocker": "blocker", "repair": "repair", "breach": "breach", "high-maneuver": "high_maneuver", "suppression": "suppression",
      "first strike": "first_strike", "support": "support"}
COL = "blue|red|green|white|purple"
NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3}


class Bad(Exception):
    pass


def num(x):
    return NUM[x] if x in NUM else int(x)


class Tx:
    """1行ぶんの文。特徴・名前・トークンを記号に置き換えて、文法を単純にする"""
    def __init__(self, s):
        self.T, self.Q, self.K = [], [], []
        s = s.replace("the Unit rested with this ability", "that Unit").replace("’", "'").replace("' s ", "'s ").replace("' t ", "'t ").replace("：", ":").replace("･", "･")
        s = re.sub(r"Lv\.?\s*(\d)", r"lv\1", s); s = re.sub(r"\bLv\.(?! (?:Deal|Return|Destroy|Rest|It)\b)", "lv", s)
        s = re.sub(r"\s+", " ", s.replace("<", " <")).strip().replace("/ <", "/<").replace("・This Unit", "･This Unit").replace("・HP", "･HP")
        s = re.sub(r"(Unit|Pilot|Command) card/(Unit|Pilot|Command) card", r"\1/\2 card", s)

        def tok(m):
            self.K.append(self.token(m.group(1), m.group(2))); return f"@k{len(self.K) - 1}"
        s = re.sub(r"\[([^\]]+)\]\s*\((\(.*?HP\d+(?:･[^)]*)?)\)", tok, s)

        def tr(m):
            self.T.append(re.findall(r"\(([^()]+)\)", m.group(0))); return f"@t{len(self.T) - 1}"
        s = re.sub(r"\([A-Z][^()]*\)(?:/\([A-Z][^()]*\))*", tr, s)

        def q(m):
            self.Q.append([x.strip() for x in re.findall(r'"([^"]+)"', m.group(0))]); return f"@q{len(self.Q) - 1}"
        s = re.sub(r'"[^"]+"(?:(?:/| or )"[^"]+")*', q, s)
        s = re.sub(r"\[([^\]]+)\]", lambda m: (self.Q.append([m.group(1)]), f"@q{len(self.Q) - 1}")[1], s)
        self.s = s.lower()

    @staticmethod
    def token(name, spec):
        k = {"name": name, "ap": int(re.search(r"AP(\d+)", spec).group(1)), "hp": int(re.search(r"HP(\d+)", spec).group(1)),
             "traits": re.findall(r"\(([^()]+)\)", spec), "keywords": {}}
        for a, b in re.findall(r"<([A-Za-z\- ]+?)(?: (\d+))?>", spec):
            k["keywords"][KW[a.lower()]] = int(b or 1)
        if "can't choose the enemy player" in spec: k["keywords"]["no_face"] = 1
        if "can't be paired with a Pilot" in spec: k["keywords"]["no_pair"] = 1
        if "or attack" in spec: k["keywords"]["no_attack"] = 1
        if "can't be set as active or paired" in spec: k["keywords"].update(no_untap=1, no_pair=1)
        return k


# ------------------------------------------------------------------ 条件つきの名詞句
def cardfilter(tx, s):
    """手札・トラッシュ・デッキのカードの条件"""
    f, r = {}, " " + s + " "

    def eat(p, fn):
        nonlocal r
        m = re.search(p, r)
        if m:
            fn(m); r = r[:m.start()] + " " + r[m.end():]
        return m
    eat(r"without @q(\d+) in (?:its|their) card names?", lambda m: f.update(notname=tx.Q[int(m[1])]))
    eat(r"whose lv is equal to or lower than this unit", lambda m: f.update(lv_le_ref=1))
    eat(r"with a? ?@q(\d+) in (?:its|their) card names?", lambda m: f.update(name=tx.Q[int(m[1])]))
    eat(r"with ((?:<[a-z\- ]+>/?)+)", lambda m: f.update(kw=[KW[x] for x in re.findall(r"<([a-z\- ]+)>", m[1])]))
    eat(r"(?:that (?:is|are) )?lv(\d) or lower", lambda m: f.update(lv_le=int(m[1])))
    eat(r"(?:that (?:is|are) )?lv(\d) or higher", lambda m: f.update(lv_ge=int(m[1])))
    eat(r"that (?:is|are) lv(\d)", lambda m: f.update(lv_eq=int(m[1])))
    eat(r"@t(\d+)", lambda m: f.update(traits=tx.T[int(m[1])]))
    eat(rf"\b({COL})\b", lambda m: f.update(color=m[1]))
    eat(r"pilot cards?/command cards? with unique names", lambda m: f.update(types=["pilot", "command"], unique=1))
    eat(r"\b(unit|pilot|command)/(unit|pilot|command)\b", lambda m: f.update(types=[m[1], m[2]]))
    eat(r"with unique names", lambda m: f.update(unique=1))
    ty = [] if "types" in f else [t for t in ("unit", "pilot", "command", "base") if re.search(rf"\b{t}\b", r)]
    if ty: f["type"] = ty[0]
    left = re.sub(r"\b(cards?|unit|pilot|command|base|that|is|are|a|an)\b", " ", r)
    if left.strip(" .,"): raise Bad(f"カード条件: {left.strip()}")
    return f


def sel(tx, s):
    """場のユニット・ベースの条件"""
    f, r = {}, " " + s.strip() + " "

    def eat(p, fn):
        nonlocal r
        m = re.search(p, r)
        if m:
            fn(m); r = r[:m.start()] + " " + r[m.end():]
        return m
    eat(r"battling an enemy unit", lambda m: f.update(battling=1))
    eat(r"battling (?:a|one of your|your) ?((?:friendly )?.*?units?(?: with <[a-z\- ]+>| that is lv\d or higher)?)(?= )", lambda m: f.update(vs=sel(tx, "friendly " + m[1])))
    eat(r"that has no paired pilot", lambda m: f.update(pilot=0)); eat(r"\blinked units?\b", lambda m: f.update(link=1)); eat(r"non-battling", lambda m: f.update(battling=0))
    eat(r"that is lv(\d) or lower or has (\d) or less ap", lambda m: f.update(anyof=[{"lv_le": int(m[1])}, {"ap_le": int(m[2])}]))
    eat(r"with unique card names", lambda m: f.update(unique=1)); eat(r"with (\d) hp", lambda m: f.update(hp_eq=int(m[1])))
    eat(r"belonging to an enemy player with the most units", lambda m: f.update(side="op"))
    eat(r"\b(?:enemy player's|enemy's|belonging to (?:each|an) enemy player|belonging to another player|enemy)\b", lambda m: f.update(side="op"))
    eat(r"\b(?:of )?your\b|\bfriendly\b|\byou have in play\b", lambda m: f.update(side="me"))
    eat(r"\bfriendly\b", lambda m: f.update(side="me"))
    eat(r"\bother than link units\b", lambda m: f.update(nolink=1)); eat(r"\bother than unit tokens\b", lambda m: f.update(notoken=1))
    eat(r"\b(?:another|other)\b", lambda m: f.update(other=1))
    eat(r"\bundamaged\b", lambda m: f.update(damaged=0)); eat(r"\bdamaged\b", lambda m: f.update(damaged=1))
    eat(r"\brested\b", lambda m: f.update(rested=1)); eat(r"\bactive\b", lambda m: f.update(rested=0))
    eat(r"\blink units?\b", lambda m: f.update(link=1)); eat(r"\bunit tokens?\b", lambda m: f.update(token=1))
    eat(r"with no paired pilot|that has no pilot paired with it", lambda m: f.update(pilot=0))
    eat(r"paired with a pilot that is lv(\d) or lower", lambda m: f.update(pf={"lv_le": int(m[1])}))
    eat(r"paired with an? @t(\d+) pilot", lambda m: f.update(pf={"traits": tx.T[int(m[1])]}))
    eat(r"paired with a pilot", lambda m: f.update(pilot=1))
    eat(r"with a? ?@q(\d+) in (?:its|their) card names?", lambda m: f.update(name=tx.Q[int(m[1])]))
    eat(r"with a 【destroyed】 effect", lambda m: f.update(trig="destroyed")); eat(r"with a keyword effect", lambda m: f.update(anykw=1))
    eat(r"without <([a-z\- ]+)>", lambda m: f.update(nokw=KW[m[1]]))
    eat(r"with <([a-z\- ]+)>(?= and)", lambda m: f.update(kw=[KW[m[1]]])) and eat(r"^\s*(.*?) and (?=\d+ or less)", lambda m: None)
    eat(r"with ((?:<[a-z\- ]+>/?)+)", lambda m: f.update(kw=[KW[x] for x in re.findall(r"<([a-z\- ]+)>", m[1])]))
    eat(r"whose lv\.? (?:is|are) equal to or lower than (?:the unit rested with this ability|it|this unit|that unit)", lambda m: f.update(lv_le_ref=1))
    eat(r"whose lv\.? (?:is|are) equal to or lower than the unit rested with this ability", lambda m: f.update(lv_le_ref=1))
    eat(r"whose ap is equal to or less than this unit|with ap equal to or less than (?:it|this unit)", lambda m: f.update(ap_le_ref=1))
    eat(r"with the lowest lv\.?", lambda m: f.update(ext="lv_min")); eat(r"with the highest lv\.?", lambda m: f.update(ext="lv_max")); eat(r"with the lowest hp", lambda m: f.update(ext="hp_min"))
    eat(r"(?:with |and )?(\d+) or less ap", lambda m: f.update(ap_le=int(m[1]))); eat(r"(?:with |and )?(\d+) or more ap", lambda m: f.update(ap_ge=int(m[1])))
    eat(r"(?:with |and )?(\d+) or less hp", lambda m: f.update(hp_le=int(m[1])))
    eat(r"(?:that (?:is|are) )?lv(\d) or lower", lambda m: f.update(lv_le=int(m[1]))); eat(r"(?:that (?:is|are) )?lv(\d) or higher", lambda m: f.update(lv_ge=int(m[1])))
    eat(r"that (?:is|are) lv(\d)", lambda m: f.update(lv_eq=int(m[1])))
    eat(r"this unit is battling|battling this unit", lambda m: f.update(vs_self=1)); eat(r"battling an enemy unit", lambda m: f.update(battling=1)); eat(r"that is being attacked", lambda m: f.update(attacked=1))
    eat(r"(?:that (?:is|are) )?@t(\d+)(?! pilot)", lambda m: f.update(traits=tx.T[int(m[1])])); eat(r"@t(\d+)", lambda m: f.update(traits=f.get("traits", []) + tx.T[int(m[1])]))
    eat(rf"\b({COL})\b", lambda m: f.update(color=m[1]))
    base = bool(re.search(r"\bbases?\b", r)); unit = bool(re.search(r"\bunits?\b", r)) or "link" in f or "token" in f
    if base: f["kind"] = "both" if unit else "base"
    left = re.sub(r"\b(units?|bases?|that|is|are|a|an|the|of|in play|with|and|each|have|you)\b|/", " ", r)
    if left.strip(" .,"): raise Bad(f"対象条件: {left.strip()}")
    f.setdefault("side", "any")
    return f


# ------------------------------------------------------------------ 条件（If / While）
def cond(tx, s):
    s = s.strip(" ,")
    m = re.match(r"(.+?) and (you have .+|there (?:is|are) .+|this is .+|a card with .+|a friendly .+|it is attacking .+|you have \d+ or less .+|if .+|no enemy units have .+|this unit is rested)$", s)
    if m and "either" not in s:
        try:
            return cond(tx, m[1]) + cond(tx, m[2])
        except Bad:
            pass
    t = [
        (r"there are (\d+) or more enemy players", lambda m: ["never"]),
        (r"it is your turn", lambda m: ["my_turn"]), (r"it is your opponent's turn", lambda m: ["op_turn"]),
        (r"no enemy units have attacked this turn", lambda m: ["no_enemy_atk"]),
        (r"you are lv(\d) or higher", lambda m: ["plv_ge", int(m[1])]),
        (r"you are attacking the enemy player|this unit is attacking the enemy player|it is attacking the enemy player", lambda m: ["atk_face"]),
        (r"(?:you are|this unit is|it is) attacking an enemy unit", lambda m: ["atk_unit", {"side": "any"}]),
        (r"you are attacking (a damaged enemy unit)", lambda m: ["atk_unit", {"side": "any", "damaged": 1}]),
        (r"this(?: unit)? is damaged and lv(\d) or lower", lambda m: ["self", {"side": "any", "damaged": 1, "lv_le": int(m[1])}]),
        (r"this(?: unit)? is (damaged|rested|undamaged)", lambda m: ["self", sel(tx, m[1])]),
        (rf"this(?: unit)? is (?:an? )?((?:@t\d+(?:/@t\d+)*|{COL}|link)(?: units?)?)", lambda m: ["self", sel(tx, m[1] + (" unit" if "unit" not in m[1] else ""))]),
        (r"this unit has (\d+) or (more|less) (ap|hp)", lambda m: ["self", {"side": "any", f"{m[3]}_{'ge' if m[2] == 'more' else 'le'}": int(m[1])}]),
        (r"this unit has (\d+) hp", lambda m: ["self", {"side": "any", "hp_eq": int(m[1])}]),
        (r"this unit has (<[a-z\- ]+>)", lambda m: ["self", sel(tx, "with " + m[1])]),
        (r"this unit is battling (.+)", lambda m: ["battling", sel(tx, m[1])]),
        (r"a pilot is not paired with this unit", lambda m: ["self", {"side": "any", "pilot": 0}]),
        (r"your opponent has (\d+) or more cards in their hand", lambda m: ["op_hand_ge", int(m[1])]),
        (r"you have no remaining ex resources", lambda m: ["no_ex"]),
        (r"you have activated an? (@t\d+) command card's 【main】/【action】 during this turn", lambda m: ["cmd_used", cardfilter(tx, m[1])]),
        (r"one of your units has been destroyed by one of your @t(\d+) card's effects during this turn", lambda m: ["own_fx_destroyed", {"traits": tx.T[int(m[1])]}]),
        (r"this is an? (@t\d+) unit", lambda m: ["self", sel(tx, m[1] + " unit")]),
        (r"a card with (@q\d+) in its card name is in your trash", lambda m: ["trash_ge", 1, {"name": tx.Q[int(m[1][2:])]}]),
        (r"a friendly unit paired with a pilot has destroyed an enemy unit with battle damage this turn", lambda m: ["paired_killed"]),
        (r"you have drawn with an effect during this turn", lambda m: ["drew_fx"]),
        (r"during a turn where your opponent has discarded due to one of your effects", lambda m: ["op_discarded"]),
        (r"you deploy this unit from your trash", lambda m: ["from_trash"]),
        (r"you use an ex resource to play this card", lambda m: ["used_ex"]),
        (r"you have no ex resources?", lambda m: ["no_ex"]), (r"your opponent has an ex resource", lambda m: ["op_ex"]),
        (r"you have any shields in play", lambda m: ["shields_ge", 1]),
        (r"there are (\d+) or less enemy shields", lambda m: ["op_shields_le", int(m[1])]),
        (r"there is a player with (\d+) or less shields", lambda m: ["any_shields_le", int(m[1])]),
        (r"an enemy player has (\d+) or more cards in (?:their|his) hand", lambda m: ["op_hand_ge", int(m[1])]),
        (r"an enemy player has (\d+) or more cards in their trash", lambda m: ["op_trash_ge", int(m[1])]),
        (r"you have (\d+) or less cards in your hand", lambda m: ["hand_le", int(m[1])]),
        (r"there are (\d+) or more (.*?)cards? (with @q\d+ in (?:its|their) card names? )?in your trash", lambda m: ["trash_ge", int(m[1]), cardfilter(tx, m[2] + "cards " + (m[3] or ""))]),
        (r"there are (\d+) or less cards in your trash", lambda m: ["trash_le", int(m[1])]),
        (r"you have paid a total of ([①②③]) or more for your units' effects this turn", lambda m: ["paid_ge", "①②③".index(m[1]) + 1]),
        (r"you have not set one of your resources as active with an effect this turn", lambda m: ["no_res_set"]),
        (r"you have an? (non-)?(?:(%s) )?@t(\d+) pilot in play" % COL, lambda m: ["pilot_in_play", {"traits": tx.T[int(m[3])], **({"notcolor" if m[1] else "color": m[2]} if m[2] else {})}]),
        (r"no enemy base is in play", lambda m: ["units_eq0", {"side": "op", "kind": "base"}]),
        (r"you have no (.+?) in play", lambda m: ["units_eq0", {**sel(tx, m[1]), "side": "me"}]),
        (r"(?:you have )?(\d+) to (\d+) (.+?) (?:are )?in play", lambda m: ["units_rng", int(m[1]), int(m[2]), sel(tx, m[3])]),
        (r"you have (\d+) or more (.+?) in play", lambda m: ["units_ge", int(m[1]), {**sel(tx, m[2]), "side": "me"}]),
        (r"you have (?:an? )?(.+?) in play", lambda m: ["units_ge", 1, {**sel(tx, m[1]), "side": "me"}]),
        (r"(?:there are )?(\d+) or more(?: (?!are )(.+?))? (?:are )?in play", lambda m: ["units_ge", int(m[1]), sel(tx, m[2]) if m[2] else {"side": "op"}]),
        (r"(?:there is )?(?:an? )?(.+?) (?:is )?in play", lambda m: ["units_ge", 1, sel(tx, m[1])]),
    ]
    for p, fn in t:
        m = re.fullmatch(p, s)
        if m: return [fn(m)]
    raise Bad(f"条件: {s}")


# ------------------------------------------------------------------ 数（固定・数えて決まるもの）
def amount(tx, s):
    s = s.strip()
    m = re.fullmatch(r"(\d+)", s)
    if m: return int(m[1])
    m = re.fullmatch(r"(?:an amount equal to )?the number of (.+)", s)
    if not m: raise Bad(f"数: {s}")
    x = m[1]
    if x in ("cards in your hand",): return {"n": "hand"}
    if x == "enemy players": return 1
    m = re.fullmatch(r"units rested with this effect", x)
    if m: return {"n": "chosen"}
    m = re.fullmatch(r"(.+?) cards?(?: placed with this effect)", x)
    if m: return {"n": "milled", "f": cardfilter(tx, m[1] + " cards")}
    m = re.fullmatch(r"(.+) in your trash", x)
    if m: return {"n": "trash", "f": cardfilter(tx, m[1])}
    return {"n": "units", "f": sel(tx, re.sub(r" in play$| you have in play$", "", x) + (" you have in play" if "you have" in x else ""))}


DUR = r"(?: (?:during|for) this (turn|battle)| (?:this) (turn|battle))?"


def dur(*g):
    return "battle" if "battle" in [x for x in g if x] else "turn"


def mod(tx, s):
    """『gets AP+2 and <Repair 1>』『gains <Breach 3>』などの中身 → {"ap":, "hp":, "kw":{}}"""
    o = {}
    for part in re.split(r"\s+and (?:gains )?|\s*,\s*", s.strip()):
        part = part.strip()
        m = re.fullmatch(r"(?:gets? )?(ap|hp)([+-])(\d+)", part)
        if m: o[m[1]] = int(m[3]) * (1 if m[2] == "+" else -1); continue
        m = re.fullmatch(r"(?:gains? |gets? )?<([a-z\- ]+?)(?: (\d+))?>", part)
        if m: o.setdefault("kw", {})[KW[m[1]]] = int(m[2] or 1); continue
        m = re.fullmatch(r"all ((?:<[a-z\- ]+>/?)+) on that unit card", part)
        if m: o["copy_kw"] = 1; continue
        raise Bad(f"修正: {part}")
    return o


def immune(tx, s):
    """can't receive ... damage の中身 → {"src":"battle|effect|any", "f":sel}"""
    m = re.fullmatch(r"(?:enemy )?(battle |effect )?damage(?: from (.+))?", s.strip())
    if not m: raise Bad(f"無効化: {s}")
    d = {"src": (m[1] or "any").strip()}
    if m[2] == "enemy commands": return {"src": "effect", "cmd": 1}
    if m[2]: d["f"] = sel(tx, m[2])
    return d


# ------------------------------------------------------------------ 選んだ対象に行うこと
def act(tx, s):
    """1文 → 動作のリスト。対象は直前に選んだもの（it / them）"""
    s = s.strip(" .")
    P = r"(?:it|them|they|that unit|this unit|that enemy unit|the enemy unit|this|you)"
    m = re.fullmatch(rf"deal (\d+) damage to {P}(?: for each (\d+) ap this unit has)?", s)
    if m: return [{"a": "dmg", "n": {"n": "self_ap", "div": int(m[2]), "mul": int(m[1])} if m[2] else int(m[1])}]
    m = re.fullmatch(rf"deal (?:damage to {P} equal to|an amount of damage equal to) (the number of .+?)(?: to that enemy unit)?", s)
    if m: return [{"a": "dmg", "n": amount(tx, m[1])}]
    m = re.fullmatch(r"deal (\d+) damage to it and this unit", s)
    if m: return [{"a": "dmg", "n": int(m[1])}, {"a": "dmg_self", "n": int(m[1])}]
    if s == "it may attack on the turn it is deployed": return [{"a": "flag", "f": "rush_all"}]
    if s == "return it to the bottom of its owner's deck": return [{"a": "bottom"}]
    if s == "begin a battle between them and only perform the damage step": return [{"a": "duel2"}]
    if re.fullmatch(r"begin a battle between this unit and it and only perform the damage step", s): return [{"a": "duel"}]
    if s == "deploy 1 rested unit token of the same kind": return [{"a": "copy"}]
    m = re.fullmatch(r"when this effect destroys an enemy unit, draw (\d)", s)
    if m: return [{"a": "if_dead", "do": [{"op": "draw", "n": int(m[1])}]}]
    m = re.fullmatch(r"during this turn, when they destroy an enemy card with battle damage, draw (\d)", s)
    if m: return [{"a": "grant", "e": {"trigger": "ev:kill_card", "do": [{"op": "draw", "n": int(m[1])}]}}]
    m = re.fullmatch(r"during this turn, when it receives battle damage from an enemy unit, reduce it by (\d)", s)
    if m: return [{"a": "dr", "n": int(m[1]), "src": "battle", "dur": "turn"}]
    m = re.fullmatch(r"during this turn, when it receives enemy damage, reduce it by (\d)", s)
    if m: return [{"a": "dr", "n": int(m[1]), "src": "any", "dur": "turn"}]
    if re.fullmatch(rf"rest {P}", s): return [{"a": "rest"}]
    if re.fullmatch(rf"destroy {P}", s): return [{"a": "destroy"}]
    if re.fullmatch(rf"set {P} as active", s): return [{"a": "active"}]
    if re.fullmatch(rf"return {P} to (?:its|their) owners?'s? hands?", s): return [{"a": "bounce"}]
    m = re.fullmatch(rf"{P} (?:can )?(?:may )?recovers? (\d+) hp(?: and gets ap\+(\d+){DUR})?", s)
    if m: return [{"a": "heal", "n": int(m[1])}] + ([{"a": "mod", "ap": int(m[2]), "dur": "turn"}] if m[2] else [])
    m = re.fullmatch(rf"during this (turn|battle), (?:this unit|it) gets (.+)", s)
    if m: return [{"a": "mod", **mod(tx, m[2]), "dur": m[1]}]
    m = re.fullmatch(rf"{P} (?:also )?((?:gets?|gains?) .+?)(?: (?:during|for) this (turn|battle))?", s)
    if m and "effect" not in m[1] and "equal" not in m[1] and "same number" not in m[1]: return [{"a": "mod", **mod(tx, m[1]), "dur": m[2] or "turn"}]
    m = re.fullmatch(r"(?:during this turn, )?reduce its ap(?: during this (turn|battle))? by (an amount equal to the number of .+?)(?: during this (turn|battle))?", s)
    if m: return [{"a": "mod", "ap": {"neg": amount(tx, m[2])}, "dur": m[1] or m[3] or "turn"}]
    m = re.fullmatch(rf"for each (.+?) in your trash, it gets ap-(\d+) during this turn", s)
    if m: return [{"a": "mod", "ap": {"neg": {"n": "trash", "f": cardfilter(tx, m[1]), "mul": int(m[2])}}, "dur": "turn"}]
    m = re.fullmatch(r"(?:during this turn, )?(?:it|they) may choose (.+?) as (?:its|their) attack target(?: during this turn)?", s)
    if m: return [{"a": "aim", "f": sel(tx, m[1])}]
    if re.fullmatch(r"(?:it|they) can't attack during this turn", s): return [{"a": "flag", "f": "no_attack"}]
    if re.fullmatch(r"it can't choose the (?:enemy player|same enemy player or enemy team) as its attack target during this turn", s): return [{"a": "mod", "kw": {"no_face": 1}, "dur": "turn"}]
    if re.fullmatch(r"it can't activate <blocker> during this turn", s): return [{"a": "flag", "f": "no_block"}]
    if re.fullmatch(r"it won't be set as active during the start phase of your opponent's next turn", s): return [{"a": "freeze"}]
    m = re.fullmatch(r"(?:it|they) can't receive (.+?) during this (turn|battle)", s)
    if m: return [{"a": "immune", **immune(tx, m[1]), "dur": m[2]}]
    m = re.fullmatch(r"during this (turn|battle), reduce the next damage it receives by (\d+)", s)
    if m: return [{"a": "dr", "n": int(m[2]), "src": "any", "next": 1, "dur": m[1]}]
    m = re.fullmatch(r"during this (turn|battle), (?:when it receives enemy battle damage, )?reduce (?:battle damage it receives|it) by (\d+)", s)
    if m: return [{"a": "dr", "n": int(m[2]), "src": "battle", "dur": m[1]}]
    if re.fullmatch(r"during this (?:turn|battle), battle damage it would receive is dealt to this unit instead", s): return [{"a": "guard", "to": "self", "dur": "turn"}]
    if re.fullmatch(r"during this battle, battle damage this unit would receive is dealt to that unit(?:/base)? instead", s): return [{"a": "guard", "from": "self", "dur": "battle"}]
    if re.fullmatch(r"enemy units can't choose it as their attack target this turn", s): return [{"a": "flag", "f": "no_target"}]
    if re.fullmatch(r"during this turn, all enemy units must choose that unit as their attack target when attacking", s): return [{"a": "flag", "f": "taunt"}]
    if re.fullmatch(r"change (?:a|the) (?:battling enemy unit's attack target|attack target of the battling enemy unit) to it", s): return [{"a": "redirect"}]
    m = re.fullmatch(r"when it deals battle damage to an enemy unit that is lv(\d) or lower during this turn, destroy that enemy unit", s)
    if m: return [{"a": "slay", "f": {"side": "any", "lv_le": int(m[1])}}]
    m = re.fullmatch(r"when it destroys an enemy unit with battle damage during this turn, if you have (\d+) or less cards in your hand, draw (\d)", s)
    if m: return [{"a": "grant", "e": {"trigger": "ev:kill", "if": [["hand_le", int(m[1])]], "do": [{"op": "draw", "n": int(m[2])}]}}]
    if re.fullmatch(r"return any remaining card.*", s): return []
    raise Bad(f"動作: {s}")


def is_act(s):
    return bool(re.match(r"(deal|rest|destroy|return|set|reduce|change|during this|for each|when it|enemy units can't|it|they|this unit gets|begin a battle|when this effect|deploy 1 rested unit token of the same)\b", s)) and \
        not re.match(r"(deal \d+ damage to (all|this)|rest this|set this|destroy (?:the|this)|return (?:this unit's|the card|the remaining|any)|during this (?:turn|battle), (?:when one|your shield|this unit|if|all(?! enemy units must)|friendly)|return its paired)", s)


# ------------------------------------------------------------------ 文の並び → 手順
def sentences(s):
    s = re.sub(r"\s+", " ", s.strip())
    return [x.strip(" .") for x in re.split(r"(?<=[.])\s+(?=[a-z@])", s) if x.strip(" .")]


def steps(tx, S):
    out, i = [], 0
    while i < len(S):
        s = S[i]; i += 1
        then = bool(re.match(r"then, ", s)); s = re.sub(r"^then, ", "", s)

        def block(first):
            """『If ～,』の効く範囲: 次の『Then,』まで"""
            nonlocal i
            b = [first]
            while i < len(S) and not re.match(r"then, |after activating|if ", S[i]): b.append(S[i]); i += 1
            return b
        m = re.match(r"if you (?:do|draw with this effect|placed? .+? with this effect),? (.+)|if they draw with this effect, (.+)|if this effect rested (\d+) or more units, (.+)|if you increase a link unit's ap with this effect, (.+)", s)
        m2 = re.match(r"if you placed? (an? .+?) with this effect, (.+)", s)
        if m2:
            f = cardfilter(tx, re.sub(r"^an? ", "", m2[1])); out.append({"op": "if", "c": [["milled", f]], "do": steps(tx, block(m2[2]))}); continue
        if m:
            c = [["did", int(m[3])]] if m[3] else [["did_link"]] if m[5] else [["did"]]
            out.append({"op": "if", "c": c, "do": steps(tx, block(next(x for k, x in enumerate(m.groups()) if x and k != 2)))}); continue
        m = re.match(r"if they don't discard with this effect, (.+)", s)
        if m: out.append({"op": "if", "c": [["not_did"]], "do": steps(tx, block(m[1]))}); continue
        m = re.match(r"(?:during your turn, )?if (.+?), (.+)", s)
        if m:
            c = None
            for mm in re.finditer(r", ", s):      # 条件の区切りは、読める最も短いところ
                try:
                    c = cond(tx, re.sub(r"^(?:during your turn, )?if ", "", s[:mm.start()])); body = s[mm.end():]; break
                except Bad: pass
            if c is None: 
                m3 = re.match(r"if (it has <[a-z\- ]+>|it is paired with a pilot that is lv\d or lower|it is an? @t\d+ unit), (.+)", s)
                if not m3: raise Bad(f"条件: {s}")
                x = m3[1]; f = sel(tx, "with " + x[7:]) if x.startswith("it has") else sel(tx, x[6:])
                c = [["it", f]]; body = m3[2]
            if s.startswith("during your turn"): c = [["my_turn"]] + c
            if body.endswith(" instead") and c[0][0] == "it" and out[-1]["op"] == "on":       # 選んだ対象を見てから、効果の大きさが変わる
                out[-1]["acts"] = [{"a": "if", "c": c, "do": instead(tx, out[-1], body[:-8])["acts"], "else": out[-1]["acts"]}]; continue
            if body.endswith(" instead"):
                out[-1] = {"op": "if", "c": c, "do": [instead(tx, out[-1], body[:-8])], "else": [out[-1]]}; continue
            if re.match(r"(that enemy unit|it|the enemy unit|rest the enemy unit)\b", body) and out and out[-1]["op"] == "on":
                out[-1]["acts"].append({"a": "if", "c": c, "do": act(tx, body)}); continue
            out.append({"op": "if", "c": c, "do": steps(tx, block(body))}); continue
        if re.match(r"after activating this card's 【(?:main|action)】, you may pair this card from your trash with one of your (@t\d+) units", s):
            out.append({"op": "pair_self", "f": sel(tx, re.search(r"@t\d+", s)[0] + " unit")}); continue
        opt = bool(re.match(r"you may |they may ", s)); s1 = re.sub(r"^(?:you|they) may ", "", s)
        # 対象を選ぶ文 → 続く動作をまとめる
        if s1.startswith("choose ") and "from your trash" not in s1 and "from any player" not in s1:
            out.append(choose(tx, s1, opt))
            st = out[-1]
            while i < len(S) and is_act(S[i]) and st["op"] == "on":
                st["acts"] += act(tx, S[i]); i += 1
            if st["op"] == "on" and i < len(S) and re.match(r"if .* instead$", S[i]) is None and not st["acts"]: raise Bad("動作なし: " + s)
            continue
        r = simple(tx, s1, S, i)
        if r is None: raise Bad(f"文: {s1}")
        r, i = r
        if opt:
            for x in r[:1]: x["opt"] = 1
        out += r
    return out


def instead(tx, st, s):
    """『～ instead』: 直前の手順の対象・数を差し替えた版"""
    import copy
    n = copy.deepcopy(st)
    m = re.match(r"choose (.+)", s)
    if m and n["op"] == "on": q = choose(tx, s, False); n["n"], n["sel"] = q["n"], q["sel"]; n.update({"upto": 1} if q.get("upto") else {}); return n
    m = re.match(r"deal (\d+) damage|ap-(\d+)|reduce by (\d+)|(it can't .+)|play .+", s)
    if m and n["op"] == "on":
        a = n["acts"][-1]
        if m[1]: a["n"] = int(m[1])
        elif m[2]: a["ap"] = -int(m[2])
        elif m[3]: a["n"] = int(m[3])
        elif m[4]: n["acts"][-1] = act(tx, m[4] + ("" if "during" in m[4] else " during this battle"))[0]
        return n
    try: return {"op": "if", "c": [], "do": steps(tx, [s])}
    except Bad: raise Bad(f"代替: {s}")


def choose(tx, s, opt):
    m = re.fullmatch(r"choose a number of enemy units up to (the number of .+)", s)
    if m: return {"op": "on", "n": amount(tx, m[1]), "sel": {"side": "op"}, "acts": [], "opt": 1}
    m = re.fullmatch(r"choose a number of your resources equal to the number of enemy players", s)
    if m: return {"op": "res_active", "n": 1}
    m = re.fullmatch(r"choose (\d) of (?:your|their) (?:rested )?resources", s)
    if m: return {"op": "res_active", "n": int(m[1])}
    m = re.fullmatch(r"choose 1 enemy player with (\d+) or more cards in their hand", s)
    if m: return {"op": "op_player", "c": [["op_hand_ge", int(m[1])]]}
    if re.fullmatch(r"choose 1 enemy player", s): return {"op": "op_player", "c": []}
    m = re.fullmatch(r"choose (\d+) enemy base/enemy shield this unit is battling", s)
    if m: return {"op": "on", "n": 1, "sel": {"side": "op", "kind": "area"}, "acts": []}
    m = re.fullmatch(r"choose (\d+) (?:enemy pilot|pilot paired with an (enemy unit.*))", s)
    if m: return {"op": "on", "n": 1, "sel": {**(sel(tx, m[2]) if m[2] else {"side": "op"}), "pilot": 1}, "acts": [], "opt": int(opt), "pilot_only": 1}
    m = re.fullmatch(r"choose (\d+)(?: to (\d+))? (.+?)(?: and (\d+) (.+))?", s)
    if not m: raise Bad(f"選択: {s}")
    if m[4]:
        try:
            return {"op": "on", "n": int(m[1]), "sel": sel(tx, m[3]), "sel2": sel(tx, m[5]), "n2": int(m[4]), "acts": [], "opt": int(opt)}
        except Bad: pass
        m = re.fullmatch(r"choose (\d+)(?: to (\d+))? (.+)", s)
    x = m[3]; mm = re.fullmatch(r"(.+?) or (\d) of (.+)", x)
    if mm: return {"op": "on", "n": 1, "sel": {**sel(tx, mm[1]), "or": sel(tx, mm[3])}, "acts": [], "opt": int(opt)}
    r = {"op": "on", "n": int(m[2] or m[1]), "sel": sel(tx, x), "acts": [], "opt": int(opt)}
    if m[2]: r["upto"] = 1
    return r


def simple(tx, s, S, i):
    """対象選択を伴わない文。戻り値 (手順のリスト, 次の文の番号)"""
    nx = S[i] if i < len(S) else ""
    t = [
        (r"draw (\d+)", lambda m: [{"op": "draw", "n": int(m[1])}]),
        (r"discard (\d+)", lambda m: [{"op": "discard", "n": int(m[1])}]),
        (r"discard (\d+) (.+cards?)", lambda m: [{"op": "discard", "n": int(m[1]), "f": cardfilter(tx, m[2])}]),
        (r"they discard (\d+)", lambda m: [{"op": "op_discard", "n": int(m[1])}]), (r"that enemy player may discard (\d+)", lambda m: [{"op": "op_discard", "n": int(m[1]), "may": 1}]),
        (r"all enemy players each choose 1 of their ((?:active |non-battling )?)units", lambda m: [{"op": "op_choose", "sel": sel(tx, "enemy " + m[1] + "unit"), "a": "rest" if nx.startswith("rest") else "destroy"}]),
        (r"rest them|destroy them", lambda m: []),
        (r"that player chooses (\d) unit cards from their trash", lambda m: [{"op": "op_exile", "n": int(m[1]), "f": {"type": "unit"}}]), (r"exile them from the game", lambda m: []),
        (r"deploy 1 to (\d) @k(\d+) unit tokens", lambda m: [{"op": "token", "n": int(m[1]), "k": tx.K[int(m[2])], "rested": 0}]),
        (r"it may choose (.+?) as its attack target during this turn", lambda m: [{"op": "self", "acts": [{"a": "aim", "f": sel(tx, m[1])}]}]),
        (r"during this turn, this unit gets ap\+(\d) and, if it is a link unit, it gains <([a-z\- ]+)>", lambda m: [{"op": "self", "acts": [{"a": "mod", "ap": int(m[1]), "dur": "turn"}]}, {"op": "if", "c": [["link"]], "do": [{"op": "self", "acts": [{"a": "mod", "kw": {KW[m[2]]: 1}, "dur": "turn"}]}]}]),
        (r"you and that player each choose 1 of your own units", lambda m: [{"op": "duel_each"}]), (r"begin a battle between them and only perform the damage step", lambda m: []),
        (r"all players each choose 1 of their resources", lambda m: [{"op": "res_active", "n": 1, "all": 1}]),
        (r"destroy all (.+)", lambda m: [{"op": "all", "sel": sel(tx, m[1]), "acts": [{"a": "destroy"}]}]),
        (r"during this turn, friendly units can't be destroyed by enemy effects", lambda m: [{"op": "all", "sel": {"side": "me"}, "acts": [{"a": "flag", "f": "fx_undestroy"}]}]),
        (r"deal (\d+) damage to the first card in your opponent's shield area", lambda m: [{"op": "area_dmg", "n": int(m[1])}]),
        (r"it ((?:gains) <.+?>) during this (battle|turn)", lambda m: [{"op": "self", "acts": [{"a": "mod", **mod(tx, m[1]), "dur": m[2]}]}]),
        (r"during this turn, this unit may choose (.+?) as its attack target", lambda m: [{"op": "self", "acts": [{"a": "aim", "f": sel(tx, m[1])}]}]),
        (r"set 1 .*", lambda m: None),
        (r"increase this unit's ap during this turn by an amount equal to the cost paid", lambda m: [{"op": "self", "acts": [{"a": "mod", "ap": {"n": "paid"}, "dur": "turn"}]}]),
        (r"deploy 1( rested)? @k(\d+) unit token or 1( rested)? @k(\d+) unit token", lambda m: [{"op": "mode", "of": [[{"op": "token", "n": 1, "k": tx.K[int(m[2])], "rested": int(bool(m[1]))}], [{"op": "token", "n": 1, "k": tx.K[int(m[4])], "rested": int(bool(m[3]))}]]}]),
        (r"all players draw (\d+)|you and the player who destroyed this unit draw (\d+)", lambda m: [{"op": "draw", "n": int(m[1] or m[2]), "all": 1}]),
        (r"draw a number of cards equal to the number of enemy players", lambda m: [{"op": "draw", "n": 1}]), (r"discard the same number of cards you drew with this effect", lambda m: [{"op": "discard", "n": 1}]),
        (r"they draw (\d+)|draw (\d+) \(op\)", lambda m: [{"op": "draw", "n": 1, "who": "op"}]),
        (r"add (\d+) of your shields to your hand", lambda m: [{"op": "shield_hand", "n": int(m[1])}]),
        (r"add this card to your hand", lambda m: [{"op": "self_hand"}]), (r"deploy this card", lambda m: [{"op": "self_deploy"}]),
        (r"activate this card's 【(?:main|action)】", lambda m: [{"op": "self_main"}]),
        (r"activate 【(?:main|action)】 on the card paired with this unit", lambda m: [{"op": "pilot_main"}]),
        (r"place (\d+) rested resource", lambda m: [{"op": "res_rested", "n": int(m[1])}]),
        (r"(all players )?place (\d+)( rested)? ex resources?", lambda m: [{"op": "ex", "n": int(m[2]), **({"all": 1} if m[1] else {}), **({"rested": 1} if m[3] else {})}]), (r"deploy (\d+) ex base", lambda m: [{"op": "ex_base"}]),
        (r"set (?:it|them) as active", lambda m: [] if any("resource" in q for q in S[max(0, i - 2):i]) else [{"op": "self", "acts": [{"a": "active"}]}]),
        (r"place the top (?:(\d+) )?cards? of your deck into your trash", lambda m: [{"op": "mill", "n": int(m[1] or 1)}]),
        (r"add (\d+) (.+?) you placed from your deck with this effect to your hand", lambda m: [{"op": "milled_hand", "f": cardfilter(tx, m[2])}]),
        (r"deploy (\d+)( rested)? @k(\d+) (unit|base) tokens? and (\d+)( rested)? @k(\d+) unit token", lambda m: [{"op": "token", "n": int(m[1]), "k": tx.K[int(m[3])], "rested": int(bool(m[2]))}, {"op": "token", "n": int(m[5]), "k": tx.K[int(m[7])], "rested": int(bool(m[6]))}]),
        (r"deploy (\d+)( rested)? @k(\d+)(?: unit token)? or (\d+) @k(\d+) unit token", lambda m: [{"op": "mode", "of": [[{"op": "token", "n": 1, "k": tx.K[int(m[3])], "rested": 0}], [{"op": "token", "n": 1, "k": tx.K[int(m[5])], "rested": 0}]]}]),
        (r"(the destroyed unit's owner )?deploys? (\d+)( rested)? @k(\d+) (unit|base) tokens?", lambda m: [{"op": "token", "n": int(m[2]), "k": tx.K[int(m[4])], "rested": int(bool(m[3])), **({"who": "op"} if m[1] else {}), **({"base": 1} if m[5] == "base" else {})}]),
        (r"deploy (\d+) rested unit token of the same kind", lambda m: [{"op": "copy_token"}]),
        (r"deploy (\d+) (.+?cards?.*?) from your hand", lambda m: [{"op": "hand_deploy", "f": cardfilter(tx, m[2])}]),
        (r"pair (\d+) (.+?cards?.*?) from your hand with this unit", lambda m: [{"op": "hand_pair", "f": cardfilter(tx, m[2])}]),
        (r"reveal (\d+) (.+?cards?.*?) from your hand", lambda m: [{"op": "hand_bottom", "f": cardfilter(tx, m[2])}] if nx.startswith("return it to the bottom of your deck") else None),
        (r"pay ([①②③])", lambda m: [{"op": "pay", "n": "①②③".index(m[1]) + 1}]),
        (r"deal (\d+) damage to all units with <blocker>( that are lv\d or lower)?|deal (\d+) damage to all (.+)", lambda m: [{"op": "all", "sel": sel(tx, "units with <blocker>" + (m[2] or "")) if m[1] else sel(tx, m[4]), "acts": [{"a": "dmg", "n": int(m[1] or m[3])}]}]),
        (r"deal damage equal to (the number of .+?) to all (.+)", lambda m: [{"op": "all", "sel": sel(tx, m[2]), "acts": [{"a": "dmg", "n": amount(tx, m[1])}]}]),
        (r"all (.+?) recover (\d+) hp", lambda m: [{"op": "all", "sel": sel(tx, m[1]), "acts": [{"a": "heal", "n": int(m[2])}]}]),
        (r"(?:during this turn, )?all (.+?) ((?:gets? |gains? ).+?)(?: during this (turn|battle))?", lambda m: [{"op": "all", "sel": sel(tx, m[1]), "acts": [{"a": "mod", **mod(tx, m[2]), "dur": m[3] or "turn"}]}]),
        (r"all (your .+?) may choose (.+?) as their attack target during this turn", lambda m: [{"op": "all", "sel": sel(tx, m[1]), "acts": [{"a": "aim", "f": sel(tx, m[2])}]}]),
        (r"set all (.+?) as active", lambda m: [{"op": "all", "sel": {**sel(tx, m[1])}, "acts": [{"a": "active"}]}]),
        (r"they can't attack during this turn", lambda m: [{"op": "last_flag", "f": "no_attack"}]),
        (r"rest all units", lambda m: [{"op": "all", "sel": {"side": "any", "rested": 0}, "acts": [{"a": "rest"}]}]),
        (r"destroy every enemy player's base", lambda m: [{"op": "all", "sel": {"side": "op", "kind": "base"}, "acts": [{"a": "destroy"}]}]),
        (r"destroy the first (\d+) cards in that player's shield area", lambda m: [{"op": "break_area", "n": int(m[1])}]),
        (r"rest this unit", lambda m: [{"op": "self", "acts": [{"a": "rest"}]}]), (r"set this unit as active", lambda m: [{"op": "self", "acts": [{"a": "active"}]}]),
        (r"destroy this unit", lambda m: [{"op": "self", "acts": [{"a": "destroy"}]}]),
        (r"set it as active", lambda m: [{"op": "self", "acts": [{"a": "active"}]}]),
        (r"it can't choose the (?:same )?enemy player(?: or enemy team)? as its attack target during this turn", lambda m: [{"op": "self", "acts": [{"a": "mod", "kw": {"no_face": 1}, "dur": "turn"}]}]),
        (r"it can't attack during this turn", lambda m: [{"op": "self", "acts": [{"a": "flag", "f": "no_attack"}]}]),
        (r"deal (\d+) damage to this (unit|base)", lambda m: [{"op": "self", "acts": [{"a": "dmg", "n": int(m[1])}]}]),
        (r"deal (\d+) damage to that unit", lambda m: [{"op": "foe", "acts": [{"a": "dmg", "n": int(m[1])}]}]),
        (r"destroy that enemy unit", lambda m: [{"op": "foe", "acts": [{"a": "destroy"}]}]),
        (r"return the enemy unit to its owner's hand", lambda m: [{"op": "foe", "acts": [{"a": "bounce"}]}]),
        (r"that friendly unit (?:may )?recovers? (\d+) hp", lambda m: [{"op": "ref", "acts": [{"a": "heal", "n": int(m[1])}]}]),
        (r"the attacking unit gains (<.+?>) during this battle|it gains (<.+?>) during this turn", lambda m: [{"op": "ref", "acts": [{"a": "mod", **mod(tx, m[1] or m[2]), "dur": "battle" if m[1] else "turn"}]}]),
        (r"th(?:is|e) (?:unit|base)?\s*(?:may )?recovers? (\d+) hp|it (?:may )?recovers? (\d+) hp", lambda m: [{"op": "self", "acts": [{"a": "heal", "n": int(m[1] or m[2])}]}]),
        (r"this(?: unit)? gains the same number of <(breach|repair) (\d)> as (the number of .+?)", lambda m: [{"op": "self", "acts": [{"a": "mod", "kw": {m[1]: amount(tx, m[3])}, "dur": "turn"}]}]),
        (r"during this turn, this unit gains the same number of <(breach|repair) (\d)> as (the number of .+?)", lambda m: [{"op": "self", "acts": [{"a": "mod", "kw": {m[1]: amount(tx, m[3])}, "dur": "turn"}]}]),
        (r"this(?: unit)? ((?:gets? |gains? ).+?)(?: during this (turn|battle))?", lambda m: [{"op": "self", "acts": [{"a": "mod", **mod(tx, m[1]), "dur": m[2] or "turn"}]}]),
        (r"during this turn, this unit ((?:gets? |gains? ).+)", lambda m: [{"op": "self", "acts": [{"a": "mod", **mod(tx, m[1]), "dur": "turn"}]}]),
        (r"it gets (ap[+-]\d+)", lambda m: [{"op": "self", "acts": [{"a": "mod", **mod(tx, m[1]), "dur": "turn"}]}]),
        (r"return (?:the card paired with this unit|this unit's paired pilot|its paired pilot) to (?:your|its owner's) hand|return (?:an? )?(?:(%s) )?pilot paired with this unit to its owner's hand" % COL, lambda m: [{"op": "pilot_hand", **({"color": m[1]} if m[1] else {})}]),
        (r"return the card paired with this unit to the top of its owner's deck", lambda m: [{"op": "pilot_hand", "top": 1}]),
        (r"units that are lv(\d) or lower can't activate <blocker> during this battle", lambda m: [{"op": "all", "sel": {"side": "op", "lv_le": int(m[1])}, "acts": [{"a": "flag", "f": "no_block_b"}]}]),
        (r"during this battle, your shield area cards can't receive damage from (.+)", lambda m: [{"op": "area_immune", "f": sel(tx, m[1])}]),
        (r"during this battle, when this unit receives battle damage from an enemy unit whose lv is equal to or lower than it, reduce it by (\d)", lambda m: [{"op": "self", "acts": [{"a": "dr", "n": int(m[1]), "src": "battle", "f": {"side": "any", "lv_le_ref": 1}, "dur": "battle"}]}]),
        (r"during this battle, when this unit receives enemy damage, reduce it by (\d)", lambda m: [{"op": "self", "acts": [{"a": "dr", "n": int(m[1]), "src": "any", "dur": "battle"}]}]),
        (r"it can't receive battle damage during this battle", lambda m: [{"op": "self", "acts": [{"a": "immune", "src": "battle", "dur": "battle"}]}]),
        (r"during this turn, when one of (your .+?) destroys an enemy unit with battle damage, (.+)", lambda m: [{"op": "all", "sel": sel(tx, m[1]), "acts": [{"a": "grant", "e": {"trigger": "ev:kill", "do": steps(tx, [m[2]] + S[i:])}}]}]),
        (r"during this turn, if (a friendly .+?) destroys an enemy unit with battle damage, (.+)", lambda m: [{"op": "all", "sel": sel(tx, m[1]), "acts": [{"a": "grant", "e": {"trigger": "ev:kill", "do": steps(tx, [m[2]] + S[i:])}}]}]),
        (r"exile this card in your trash from the game", lambda m: [{"op": "self_exile"}]), (r"add it from your trash to your hand", lambda m: [{"op": "self_hand", "from": "trash"}]),
        (r"choose (\d) of your own units", lambda m: None),
    ]
    for p, fn in t:
        m = re.fullmatch(p, s)
        if m:
            r = fn(m)
            if r is None: continue
            j = i
            if "destroys an enemy unit with battle damage" in s: j = len(S)
            if r and r[0]["op"] == "hand_bottom": j = i + 1
            return r, j
    # トラッシュから選ぶ
    m = re.fullmatch(r"choose (\d) (.+?) and (\d) (.+?) from your trash", s)
    if m and nx.startswith("exile them"): return [{"op": "exile", "n": int(m[1]), "f": cardfilter(tx, m[2]), "n2": int(m[3]), "f2": cardfilter(tx, m[4])}], i + 1
    m = re.fullmatch(r"choose (\d+) (.+?) from (?:your|any player's) trash(?: and add it to your hand)?", s)
    if m:
        f, n = cardfilter(tx, m[2]), int(m[1])
        if "and add it to your hand" in s: return [{"op": "trash", "to": "hand", "n": n, "f": f}], i
        if nx.startswith("exile"): return [{"op": "exile", "n": n, "f": f}], i + 1
        if nx.startswith("add "): return [{"op": "trash", "to": "hand", "n": n, "f": f}], i + 1
        if nx.startswith("deploy it"): return [{"op": "trash", "to": "field", "n": n, "f": f, **({"rested": 1} if "rested" in nx else {})}], i + 1
        if nx.startswith("pair it with this unit"): return [{"op": "trash", "to": "pair", "n": n, "f": f}], i + 1
        if nx.startswith("pay its cost to deploy it"): return [{"op": "trash", "to": "field", "pay": 1, "n": n, "f": f}], i + 1
        if nx.startswith("return them to their owner's deck and shuffle it"): return [{"op": "trash_deck", "n": n, "f": f}], i + 1
        if "any player" in s: return [{"op": "copy_kw", "f": f, **({"ap": int(re.search(r"ap\+(\d)", nx)[1])} if "ap+" in nx else {})}], i + 1
    # デッキの上を見る
    m = re.fullmatch(r"look at the top (?:(\d+) )?cards? of your deck(?: and return (\d) to the top(?: and (\d) to the bottom)?)?", s)
    if m or re.fullmatch(r"all players each look at the top card of their deck", s):
        n = int(m[1] or 1) if m else 1; rest = " ".join(x + "." for x in S[i:]); j = len(S)
        allp = {"all": 1} if not m else {}
        if m and m[2]:
            if m[3]: return [{"op": "look", "n": n, "top": int(m[2]), "rest": "bottom"}], i
            return [{"op": "look", "n": n, "top": int(m[2]), "rest": "trash" if "into your trash" in nx else "bottom"}], i + 1
        k = next((q for q in range(i, len(S)) if re.search(r"^(?:they )?return (?:it|any|the remaining)|^place the remaining", S[q])), None)
        end = S[k] if k is not None else ""; to = "bottom" if "bottom of" in end and "top or" not in end else "trash" if "place the remaining" in end or "place it into your trash" in end else "topbottom"
        if "top of your deck or place it into your trash" in end: to = "toptrash"
        after = (k + 1) if k is not None else len(S)
        if k == i: return [{"op": "look", "n": n, "top": 1, "rest": to}], after
        x = S[i]
        mm = re.fullmatch(r"if it is an? (.+?), (?:you|they) may reveal it and add it to (?:your|their) hand", x)
        if mm: return [{"op": "dig", "n": n, "take": 1, "f": cardfilter(tx, mm[1]), "to": "hand", "rest": to, **allp}], after
        mm = re.fullmatch(r"you may (?:reveal|deploy|pair) (?:(\d+)|a number of) (?:(.+?cards?.*?)|cards equal to the number of enemy players) among them(?: and (add (?:it|them) to your hand|return it to the top of your deck)| with this unit)?", x)
        if mm:
            tgt = "field" if "deploy" in x[:16] else "pair" if "pair " in x[:14] else "top" if "top of your deck" in x else "hand"
            return [{"op": "dig", "n": n, "take": int(mm[1] or 1), "f": cardfilter(tx, mm[2]) if mm[2] else {}, "to": tgt, "rest": to}], after
    return None


# ------------------------------------------------------------------ 誘発イベント（When ～）
def event(tx, s):
    """『when ～』→ (イベント名, 条件dict)"""
    t = [
        (r"(?:this|it) (?:unit )?destroys an enemy unit paired with an? (@t\d+) pilot with (?:battle )?damage", lambda m: ("kill", {"foe": {"side": "any", "pf": {"traits": tx.T[int(m[1][2:])]}}})),
        (r"this unit destroys an enemy unit with (battle )?damage", lambda m: ("kill", {} if m[1] else {"any": 1})),
        (r"this unit destroys an enemy shield area card with (battle )?damage", lambda m: ("break", {} if m[1] else {"any": 1})),
        (r"this unit destroys an enemy card with (battle )?damage", lambda m: ("kill_card", {} if m[1] else {"any": 1})),
        (r"one of your units destroys an enemy unit with battle damage", lambda m: ("kill", {"who": {"side": "me"}})),
        (r"one of (your .+?) destroys an enemy card with damage", lambda m: ("kill_card", {"who": sel(tx, m[1]), "any": 1})),
        (r"(a friendly .+?) destroys an enemy unit with battle damage", lambda m: ("kill", {"who": sel(tx, m[1])})),
        (r"damage from one of (your .+?) destroys an enemy shield area card", lambda m: ("break", {"who": sel(tx, m[1]), "any": 1})),
        (r"an enemy link unit is destroyed with damage while this unit is attacking", lambda m: ("kill_while", {"foe": {"side": "any", "link": 1}})),
        (r"this unit deals battle damage to (an enemy unit.*)", lambda m: ("hit", {"foe": sel(tx, m[1])})), (r"your (.+?) deals battle damage to an enemy unit", lambda m: ("hit", {"who": {**sel(tx, m[1]), "side": "me"}})),
        (r"an enemy unit is destroyed with effect damage while this unit is attacking", lambda m: ("kill_while", {"fx": 1})),
        (r"you pair a pilot with one of (your .*?units)", lambda m: ("pairs", {"pilot": {}, "who": sel(tx, m[1])})),
        (r"this unit is attacked", lambda m: ("attacked", {})), (r"this unit is blocked by (an enemy unit.*)", lambda m: ("blocked", {"foe": sel(tx, m[1])})),
        (r"one of your (other .+?) attacks", lambda m: ("attacks", {"who": {**sel(tx, m[1]), "side": "me"}})), (r"another unit attacks an enemy unit", lambda m: ("attacks", {"who": {"side": "any", "other": 1}, "vs_unit": 1})),
        (r"(?:this unit or )one of (your .+?) is deployed", lambda m: ("deployed", {"who": {**sel(tx, m[1])}, "orself": 1})), (r"one of (your .+?) is deployed", lambda m: ("deployed", {"who": sel(tx, m[1])})), (r"(another friendly .+?) is deployed", lambda m: ("deployed", {"who": sel(tx, m[1])})),
        (r"you pair a (.+?) with one of your (.*?)units", lambda m: ("pairs", {"pilot": cardfilter(tx, m[1]), "who": {**sel(tx, m[2] + "units"), "side": "me"}})),
        (r"(a friendly .+?) links", lambda m: ("links", {"who": sel(tx, m[1])})),
        (r"you place an ex resource", lambda m: ("ex", {})),
        (r"this unit receives (enemy )?effect damage(?: from an enemy)?", lambda m: ("hurt", {"src": "effect", **({"enemy": 1} if m[1] else {})})),
        (r"one of (your .+?) receives effect damage", lambda m: ("hurt", {"src": "effect", "who": sel(tx, m[1])})), (r"one of (your .+?) receives damage from an enemy", lambda m: ("hurt", {"src": "any", "enemy": 1, "who": sel(tx, m[1])})),
        (r"you use this unit's <support> to increase an? (@t\d+) unit's ap", lambda m: ("support_used", {"foe": sel(tx, m[1] + " unit")})),
        (r"you pair a pilot with this unit or one of (your .+?)", lambda m: ("pairs", {"pilot": {}, "who": sel(tx, m[1]), "orself": 1})),
        (r"one of (your .+?) destroys an enemy shield area card with damage", lambda m: ("break", {"who": sel(tx, m[1]), "any": 1})),
        (r"this rested unit is set as active by an effect", lambda m: ("fx_active", {})), (r"this unit activates <blocker>", lambda m: ("blocks", {})),
        (r"one of your ex resources is exiled from the game", lambda m: ("ex_spent", {})),
        (r"you pay ([①②③]) or more cost for one of your units' effects", lambda m: ("paid", {"n": "①②③".index(m[1]) + 1})),
        (r"this unit recovers hp", lambda m: ("healed", {})), (r"this unit's ap is reduced by an enemy effect", lambda m: ("weakened", {})),
        (r"this unit is rested by an effect", lambda m: ("fx_rested", {})), (r"one of your units is rested by one of your opponent's effects", lambda m: ("fx_rested", {"who": {"side": "me"}, "enemy": 1})),
        (r"one of your units is destroyed by an effect", lambda m: ("fx_destroyed", {"who": {"side": "me"}})),
        (r"you activate an? (@t\d+ )?command's 【main】/【action】(?: effect)?", lambda m: ("command", {"f": cardfilter(tx, m[1]) if m[1] else {}})),
        (r"you play and activate an? (@t\d+) command card using an ex resource", lambda m: ("command", {"f": cardfilter(tx, m[1]), "ex": 1})),
        (r"you pay ([①②③]) or more for (?:one of your unit's effects|a friendly unit's effect)", lambda m: ("paid", {"n": "①②③".index(m[1]) + 1})),
        (r"you draw with an effect", lambda m: ("fx_draw", {})),
        (r"this base receives battle damage from (an enemy unit.*)", lambda m: ("base_hit", {"foe": sel(tx, m[1])})), (r"this base receives battle damage while (you have .+)", lambda m: ("base_hit", {"if": cond(tx, m[1])})),
    ]
    for p, fn in t:
        m = re.fullmatch(p, s)
        if m: return fn(m)
    raise Bad(f"きっかけ: {s}")


# ------------------------------------------------------------------ 常在効果
def static(tx, s, base):
    """誘発も起動もしない行 → [static...] または ("ev", effect)"""
    cs = []
    for _ in range(4):
        m = re.match(r"during your turn, ", s)
        if m: cs.append(["my_turn"]); s = s[m.end():]; continue
        m = re.match(r"during your opponent's turn, ", s)
        if m: cs.append(["op_turn"]); s = s[m.end():]; continue
        m = re.match(r"(during a turn where your opponent has discarded due to one of your effects), ", s)
        if m: cs += cond(tx, m[1]); s = s[m.end():]; continue
        m = re.match(r"(?:while|if) ", s)
        if m:
            ok = False
            for mm in re.finditer(r", ", s):
                try: cs += cond(tx, s[m.end():mm.start()]); s = s[mm.end():]; ok = True; break
                except Bad: pass
            if ok: continue
        break
    m = re.search(r" during your opponent's turn$", s)
    if m: cs.append(["op_turn"]); s = s[:m.start()]
    m = re.search(r" during your turn$", s)
    if m: cs.append(["my_turn"]); s = s[:m.start()]
    m = re.match(r"when ", s)
    if m:
        for mm in re.finditer(r", ", s):
            try: ev, f = event(tx, s[m.end():mm.start()]); break
            except Bad: ev = None
        if ev and not (ev == "hurt" and re.search(r"reduce it by \d$", s)):
            body = s[mm.end():]
            x = re.fullmatch(r"(?:(?:you may )?rest this base\. if you do, |you may )?(.*)", body)
            e = {"trigger": "ev:" + ev, "ev": f, "if": cs}
            mr = re.fullmatch(r"if (.+?), reduce it by (\d)|reduce it by (\d)", body)
            if body.startswith("you may rest this base. if you do, "): e["rest_self"] = 1; body = body[len("you may rest this base. if you do, "):]
            if "you may pair that card from your trash with one of your units" in body:
                e["do"] = [{"op": "pair_ref", "f": {"side": "me", "name": tx.Q[0]}}]; return ("ev", e)
            e["do"] = steps(tx, sentences(body))
            if f.get("who") and not f.get("orself") and re.match(r"it (gains|gets) ", body):       # 「味方の○○が～したとき、それは～を得る」: それ＝できごとの主
                for st in e["do"]:
                    if st["op"] == "self": st["op"] = "ref"
            return ("ev", e)
    who, r = "self", s
    # 〜を受けるとき軽減
    m = re.fullmatch(r"when (this unit|one of (your .+?)) receives (?:enemy )?(battle |effect )?damage(?: from an enemy)?, (?:if (.+?), )?reduce it by (\d+)", s)
    if m: return [{"who": sel(tx, m[2]) if m[2] else "self", "if": cs + (cond(tx, m[4]) if m[4] else []), "dr": int(m[5]), "src": (m[3] or "any").strip()}]
    m = re.fullmatch(r"when this unit would receive battle damage from an enemy unit with ap equal to or less than it, it doesn't receive that damage", s)
    if m: return [{"who": "self", "if": cs, "immune": {"src": "battle", "f": {"side": "any", "ap_le_ref": 1}}}]
    W = r"(this unit|this|it|this base|all (?:other )?.+?|friendly .+?|this unit and all .+?)"
    m = re.fullmatch(rf"{W} (?:can't|cannot) receive (\d+) or less enemy effect damage", s)
    if m: return [{"who": sel(tx, m[1]), "if": cs, "immune": {"src": "effect", "max": int(m[2])}}]
    m = re.fullmatch(rf"{W} (?:can't|cannot) receive (.+)", s)
    if m:
        im = {"immune": immune(tx, m[2]), "if": cs}
        if m[1] == "friendly shields": return [{"who": "shields", **im}]
        if m[1] == "friendly bases": return [{"who": {"side": "me", "kind": "base"}, **im}]
        return [{"who": "self" if m[1] in ("this unit", "it", "this base", "this") else sel(tx, m[1]), **im}]
    m = re.fullmatch(r"this unit(?:'s)? ap (?:can't be reduced by enemy effects|does not decrease due to the opponent's effects)", s)
    if m: return [{"who": "self", "if": cs, "flag": "ap_guard"}]
    if re.fullmatch(r"enemy units can't be set as active by enemy effects", s): return [{"who": {"side": "op"}, "if": cs, "flag": "no_fx_active"}]
    m = re.fullmatch(r"this unit can't choose the enemy player as its attack target", s)
    if m: return [{"who": "self", "if": cs, "kw": {"no_face": 1}}]
    if re.fullmatch(r"this unit can't attack(?: while (.+))?", s): 
        mm = re.fullmatch(r"this unit can't attack while (.+)", s); return [{"who": "self", "if": cs + (cond(tx, mm[1]) if mm else []), "flag": "no_attack"}]
    m = re.fullmatch(r"this unit can only attack during a turn when one of (your .+?) is deployed", s)
    if m: return [{"who": "self", "if": [["not", ["deployed_now", sel(tx, m[1])]]], "flag": "no_attack"}]
    m = re.fullmatch(r"(?:on the turn this unit is deployed, it|this unit|it) may choose (.+?) as its attack target(?: and attack it)?", s)
    if m:
        if "on the turn" in s: return [{"who": "self", "if": cs, "flag": "rush"}]
        return [{"who": "self", "if": cs, "aim": sel(tx, m[1])}]
    m = re.fullmatch(r"enemy units( other than link units)? choose (?:one of )?(this rested unit|your rested .+?) as their attack target if possible when attacking", s)
    if m: return [{"who": "self" if m[2].startswith("this") else sel(tx, m[2]), "if": cs + ([["self", {"side": "any", "rested": 1}]] if m[2].startswith("this") else []), "taunt": 2 if m[1] else 1}]
    m = re.fullmatch(r"all units that are lv(\d) or lower other than unit tokens are deployed rested|all enemy units whose lv is equal to or lower than that number are deployed rested", s)
    if m: return [{"who": "deploy", "if": cs, "rest_lv": int(m[1])}]
    m = re.fullmatch(r"each enemy player's rested units with the lowest lv\.? won't be set as active during the start phase of their turn", s)
    if m: return [{"who": "start", "if": cs, "freeze": "lv_min"}]
    m = re.fullmatch(r"the enemy unit battling this unit gains (<.+>)", s)
    if m: return [{"who": "foe", "if": cs, **mod(tx, m[1])}]
    m = re.fullmatch(r"all your units gain @t(\d+)", s)
    if m: return [{"who": {"side": "me"}, "if": cs, "trait": tx.T[int(m[1])]}]
    m = re.fullmatch(r"increase this unit's ap by an amount equal to (the number of .+|the amount of damage it has received)", s)
    if m: return [{"who": "self", "if": cs, "ap": {"n": "damage"} if "damage" in m[1] else amount(tx, m[1])}]
    m = re.fullmatch(r"this unit gains the same number of <(repair|breach) (\d)> as (the number of .+)", s)
    if m: return [{"who": "self", "if": cs, "kw": {m[1]: {**amount(tx, m[3]), "mul": int(m[2])}}}]
    m = re.fullmatch(r"this unit and all (your .+?) (gets? .+)", s)
    if m: return [{"who": "self", "if": cs, **mod(tx, m[2])}, {"who": {**sel(tx, m[1]), "other": 1}, "if": cs, **mod(tx, m[2])}]
    # 手札・トラッシュのコスト
    m = re.fullmatch(r"this card in your (hand|trash) gets (?:lv\.? ?-(\d) and )?cost -(\d)(?: for each (.+))?", s)
    if m: return [{"who": "cost", "zone": m[1], "if": cs, "lv": -int(m[2] or 0), "cost": -int(m[3]), **({"per": sel(tx, re.sub(r" in play$", "", m[4]))} if m[4] else {})}]
    m = re.fullmatch(r"reduce the cost of this card in your hand by an amount equal to (the number of .+)", s)
    if m: return [{"who": "cost", "zone": "hand", "if": cs, "lv": 0, "cost": {"neg": amount(tx, m[1])}}]
    m = re.fullmatch(r"when playing this card from your hand and pairing it with (?:a|an) (.+?), (?:it gets cost -(\d)|play this card as if it has (\d) cost)", s)
    if m:
        f = {"side": "me", "linkname": tx.Q[int(re.search(r"@q(\d+)", m[1])[1])]} if "link condition" in m[1] else sel(tx, m[1])
        return [{"who": "cost", "zone": "hand", "pair": f, "if": cs, "lv": 0, **({"cost": -int(m[2])} if m[2] else {"set_cost": int(m[3])})}]
    m = re.fullmatch(r"when playing this card from your hand, if (.+?), play it as if it has (\d) lv\.? and cost", s)
    if m: return [{"who": "cost", "zone": "hand", "if": cond(tx, m[1]), "set_lv": int(m[2]), "set_cost": int(m[2])}]
    m = re.fullmatch(r"when playing this card from your hand, you may (destroy|discard) 1 (.+?)\. if you do, play this card as if it has (\d) lv\.? and cost", s)
    if m:
        f = {"destroy": sel(tx, m[2])} if m[1] == "destroy" else {"discard": cardfilter(tx, m[2])}
        return [{"who": "cost", "zone": "hand", "if": [], "alt": f, "set_lv": int(m[3]), "set_cost": int(m[3])}]
    if re.fullmatch(r"when you rest your base with one of your units' effects, you may rest this unit instead", s): return [{"who": "self", "if": [], "flag": "rest_for_base"}]
    m = re.fullmatch(r"when you would rest a unit with a friendly @t(\d+) unit's effect, you may rest this base instead", s)
    if m: return [{"who": "self", "if": cs, "flag": "rest_for_unit", "by": tx.T[int(m[1])]}]
    if s == "enemy units can't choose this unit as their attack target": return [{"who": "self", "if": cs, "flag": "no_target"}]
    m = re.fullmatch(r"this unit gets ap\+(\d) for each of (your .+)", s)
    if m: return [{"who": "self", "if": cs, "ap": {"n": "units", "f": sel(tx, m[2]), "mul": int(m[1])}}]
    m = re.fullmatch(r"when your (@t\d+) cards deal damage to enemy units, increase the damage dealt by (\d)", s)
    if m: return [{"who": "dmg_bonus", "if": cs, "f": {"traits": tx.T[int(m[1][2:])]}, "n": int(m[2])}]
    # 一般形: 〜は AP+/HP+/キーワード を得る
    m = re.fullmatch(rf"{W} ((?:gets? |gains? ).+)", s)
    if m:
        w = m[1]
        return [{"who": "self" if w in ("this unit", "this", "it") else sel(tx, re.sub(r"^all ", "", w)), "if": cs, **mod(tx, m[2])}]
    raise Bad(f"常在: {s}")


# ------------------------------------------------------------------ 起動コスト
def costs(tx, s):
    e = {}
    for part in [x.strip() for x in s.split(",")]:
        if re.fullmatch(r"[①②③④⑤]", part): e["cost"] = "①②③④⑤".index(part) + 1
        elif part in ("rest this unit", "rest this base"): e["rest_self"] = 1
        elif part == "return this unit to the bottom of its owner's deck": e["bottom_self"] = 1
        elif part == "destroy this unit": e["destroy_self"] = 1
        elif re.fullmatch(r"discard (\d)", part): e["discard"] = int(part[-1])
        elif re.match(r"exile (\d+) (.+?)(?: (?:from|in) your trash)(?: from the game)?$", part):
            m = re.match(r"exile (\d+) (.+?)(?: (?:from|in) your trash)(?: from the game)?$", part); e["x"] = e.get("x", []) + [{"op": "exile", "n": int(m[1]), "f": cardfilter(tx, m[2])}]
        elif re.match(r"(rest|destroy) (\d) (.+)", part):
            if part.endswith(" and this unit"): e["destroy_self"] = 1; part = part[:-len(" and this unit")]
            m = re.match(r"(rest|destroy) (\d) (.+)", part); f = sel(tx, m[3]); f["side"] = "me"; f.update({"other": 1} if "other" in part or e.get("destroy_self") or e.get("rest_self") else {})
            if m[1] == "rest": f["rested"] = 0
            e["x"] = e.get("x", []) + [{"op": "on", "n": int(m[2]), "sel": f, "acts": [{"a": m[1]}]}]
        elif re.match(r"discard (\d) (.+)", part):
            m = re.match(r"discard (\d) (.+)", part); e["x"] = e.get("x", []) + [{"op": "discard", "n": int(m[1]), "f": cardfilter(tx, m[2])}]
        else: raise Bad(f"コスト: {part}")
    return e


TRIG = {"deploy": "deploy", "attack": "attack", "destroyed": "destroyed", "when paired": "paired", "when linked": "linked", "burst": "burst", "main": "main", "action": "main"}


def compile_card(text, ctype, special=None):
    out = {"effects": [], "static": [], "keywords": {}, "flags": {}, "unparsed": []}
    t = re.sub(r"(<[^>]+>)\s*\((?!\()[^()]*(?:\([^()]*\)[^()]*)*\)", r"\1", text or "").replace("\r", "")
    L = [x.strip() for x in t.split("\n")]
    L = [x for x in L if x and x != "-" and not re.fullmatch(r"\(.*\)", x)]
    k = 0
    while k < len(L):
        line = L[k]; k += 1
        bullets = []
        while k < len(L) and L[k].startswith("■"): bullets.append(L[k][1:].strip()); k += 1
        try:
            one(line, bullets, ctype, out)
        except Bad as e:
            out["unparsed"].append(f"{line}{' ／ ' + ' ／ '.join(bullets) if bullets else ''}  《{e}》")
    return out


def one(line, bullets, ctype, out):
    if line.startswith("【Burst】Add this card to your hand. If there are 3 or more (MF) cards in your trash, you may deploy it as an"):
        a, h = re.search(r"AP(\d)[・･]HP(\d)", line).groups()
        out["effects"].append({"trigger": "burst", "if": [], "do": [{"op": "as_unit", "c": [["trash_ge", 3, {"traits": ["MF"]}]], "ap": int(a), "hp": int(h)}]}); return
    m = re.match(r"【When Paired】Draw (\d)\. Then, discard (\d)\. If you discard a \(Special Move\) Command card with this effect, you may activate its 【Main】", line)
    if m: out["effects"].append({"trigger": "paired", "if": [], "do": [{"op": "draw", "n": int(m[1])}, {"op": "discard", "n": int(m[2]), "main_if": {"traits": ["Special Move"]}}]}); return
    if line.startswith("【Deploy】Look at the top") and "1 card with \"" in line or "Unit card/1 card with" in line:
        m = re.search(r"top (\d) cards.*?1 (\w+) \(([^)]+)\) Unit card/1 card with \"([^\"]+)\"", line)
        if m: out["effects"].append({"trigger": "linked" if "Linked" in line else "deploy", "if": [], "do": [{"op": "dig", "n": int(m[1]), "take": 1, "f": {"anyof": [{"color": m[2], "traits": [m[3]], "type": "unit"}, {"name": [m[4]]}]}, "to": "hand", "rest": "bottom"}]}); return
    if "Unit token if you have no Units in play, deploy 1" in line:
        tx = Tx(line[line.index("：") + 1:]); T3 = [{"op": "token", "n": 1, "k": k, "rested": 0} for k in tx.K]; none, two = {"side": "me"}, {"side": "me"}
        out["effects"].append({"trigger": "activate_main", "once": 1, "cost": "①②③".index(line[line.index("：") - 1]) + 1, "if": [], "do": [{"op": "if", "c": [["units_eq0", none]], "do": [T3[0]], "else": [{"op": "if", "c": [["units_ge", 2, two]], "do": [T3[2]], "else": [T3[1]]}]}]}); return
    m = re.match(r"If another friendly \((.+?)\) Unit is in play at the start of your opponent's turn, during this turn, when a friendly shield area card receives enemy effect damage, reduce it by (\d)", line)
    if m: out["static"].append({"who": "shields", "if": [["op_turn"], ["at_start", m[1]]], "dr": int(m[2]), "src": "effect"}); return
    m = re.match(r"【When Linked】Look at the top 2 cards of your deck and return 1 to the top\. Place the remaining card into your trash\. If there is a player with (\d) or less Shields, add the card to your hand", line)
    if m: out["effects"].append({"trigger": "linked", "if": [], "do": [{"op": "if", "c": [["any_shields_le", int(m[1])]], "do": [{"op": "dig", "n": 2, "take": 1, "f": {}, "to": "hand", "rest": "trash"}], "else": [{"op": "look", "n": 2, "top": 1, "rest": "trash"}]}]}); return
    lead = re.match(r"^((?:【[^】]+】\s*/?\s*)+)", line)
    tags = [x.replace("･", "・") for x in re.findall(r"【([^】]+)】", lead[1])] if lead else []
    body = line[lead.end():].strip() if lead else line
    if "Pilot" in tags:
        m = re.search(r"\[([^\]]+)\]", line); out["flags"]["pilot_command"] = m[1] if m else True; return
    m = re.match(r"This card's name is also treated as \[([^\]]+)\]", line)
    if m: out["flags"]["also_named"] = [m[1]]; return
    cs, trig, once, act_, dev = [], None, False, None, 0
    for t in tags:
        parts = [x.strip() for x in t.split("・")]; h = parts[0].lower(); q = "・".join(parts[1:])
        md = re.fullmatch(r"Development (\d+)", q)
        if md: dev = int(md[1]); q = ""
        if h == "once per turn": once = True; continue
        if h == "during link": cs.append(["link"]); continue
        if h == "activate": act_ = "activate_main" if q == "Main" else "activate_action"; continue
        pf = None
        if q:
            txq = Tx(q); ql = re.sub(r"\s*pilot$", "", txq.s).strip(); pf = {}
            m = re.fullmatch(r"@t(\d+)", ql); c = re.fullmatch(COL, ql); lv = re.fullmatch(r"lv(\d) or (higher|lower)", ql)
            if m: pf["traits"] = txq.T[int(m[1])]
            elif c: pf["color"] = ql
            elif lv: pf["lv_ge" if lv[2] == "higher" else "lv_le"] = int(lv[1])
            else: raise Bad(f"タグ: {t}")
        if h == "during pair": cs.append(["paired", pf or {}]); continue
        if h not in TRIG: raise Bad(f"タグ: {t}")
        if h == "burst": trig = "burst"
        elif trig != "burst":
            if trig == "deploy" and h == "attack":       # 【配備時】/【アタック時】: どちらでも発動する
                n0 = len(out["effects"]); one(line.replace("【Deploy】/【Attack】", "【Deploy】"), bullets, ctype, out)
            trig = TRIG[h]
        if pf: cs.append(["paired", pf])
        if h == "action" and ctype == "command": out["flags"]["action"] = 1
    if ctype == "command" and trig == "main" and "Main" not in tags and "Action" in tags: out["flags"]["action_only"] = 1
    # 「次の効果を得る／次から選ぶ」
    if re.search(r"You may exile the specified number of \(G Generation\) cards", body):
        sub = []
        for b in bullets: tx = Tx(b); sub += steps(tx, sentences(tx.s))
        out["effects"].append({"trigger": trig, "if": cs, "do": [{"op": "exile", "n": dev, "f": {"traits": ["G Generation"]}, "opt": 1}, {"op": "if", "c": [["did"]], "do": sub}], **({"once": 1} if once else {})}); return
    if re.search(r"When playing this card, choose 1 of the following effects and activate it", body):
        modes = []
        for b in bullets: tx = Tx(b); modes.append(steps(tx, sentences(tx.s)))
        out["effects"].append({"trigger": trig, "if": cs, "do": [{"op": "mode", "of": modes}]}); return
    m = re.search(r"(It|[Tt]his Unit) gains the following effect during this (turn|battle)\s*[:：]", body)
    if m:
        sub = {"effects": [], "static": [], "keywords": {}, "flags": {}, "unparsed": []}
        for b in bullets: one(b, [], "unit", sub)
        g = [{"a": "grant", "e": e, "dur": m[2]} for e in sub["effects"]] + [{"a": "grant_st", "s": x, "dur": m[2]} for x in sub["static"]]
        tx = Tx(body[:m.start()].strip()); S = sentences(tx.s) if tx.s else []
        if m[1] == "It": st = [choose(tx, S[-1], False)]; st[0]["acts"] = g
        else:
            st = [{"op": "self", "acts": g}]
            mm = re.match(r"if (.+?),?$", tx.s.strip())
            if mm: cs = cs + cond(tx, mm[1])
        out["effects"].append({"trigger": trig, "if": cs, "do": st, **({"once": 1} if once else {})}); return
    tx = Tx(body); s = tx.s.strip()
    if act_:
        m = re.fullmatch(r"<support (\d+)>(?: during this turn\.\))?", s)
        if m: out["keywords"]["support"] = int(m[1]); return
        m = re.match(r"([^:]*?):\s*(.*)$", s); c = costs(tx, m[1]) if m else {}
        s = m[2] if m else s
        if s.startswith("destroy this and choose"): c["destroy_self"] = 1; s = s[len("destroy this and "):]
        out["effects"].append({"trigger": act_, "if": cs, **c, "do": steps(tx, sentences(s)), **({"once": 1} if once else {})}); return
    if trig:
        # 【Destroyed】の条件
        m = re.match(r"if this unit is destroyed (with battle damage|by one of your @t(\d+) card's effects), (.+)", s)
        if m:
            cs = cs + [["by_battle"] if m[1].startswith("with") else ["by_own", {"traits": tx.T[int(m[2])]}]]; s = m[3]
        if s.startswith("if they") : raise Bad(s)
        out["effects"].append({"trigger": trig, "if": cs, "do": steps(tx, sentences(s)), **({"once": 1} if once else {})}); return
    # ターン終了時
    m = re.match(r"at the end of the turn when this unit is paired with a pilot, ", s)
    if m: out["effects"].append({"trigger": "eot", "if": cs + [["paired_now"]], "do": steps(tx, sentences(s[m.end():]))}); return
    m = re.match(r"at the end of the turn, ", s)
    if m: out["effects"].append({"trigger": "eot", "if": cs, "do": steps(tx, sentences(s[m.end():]))}); return
    m = re.match(r"at the end of (your|a) turn(?: where you have paid ([①②]) or more for one of your other (@t\d+) units' effects)?, ", s)
    if m:
        if m[2]: cs = cs + [["paid_by", "①②".index(m[2]) + 1, tx.T[int(m[3][2:])]]]
        else: cs = cs + [["my_turn"]]
        out["effects"].append({"trigger": "eot", "if": cs, "do": steps(tx, sentences(s[m.end():]))}); return
    m = re.fullmatch(r"@q(\d+)(?: @t\d+)?", s)
    if m and tx.Q[int(m[1])][0].lower() in KW: out["keywords"][KW[tx.Q[int(m[1])][0].lower()]] = 1; return
    # キーワードだけの行
    if re.fullmatch(r"(?:<[a-z\- ]+?(?: \d+)?>[ .]*)+", s) and not cs:
        for a, b in re.findall(r"<([a-z\- ]+?)(?: (\d+))?>", s): out["keywords"][KW[a]] = int(b or 1)
        return
    s = s.rstrip(". ")
    if s.startswith("count up the number of"):
        out["static"].append({"who": "deploy", "if": cs, "rest_lv": {"n": "units", "f": {"side": "me", "name": tx.Q[0], "orself": 1}}}); return
    r = static(tx, s, ctype == "base")
    if isinstance(r, tuple):
        e = r[1]; e["if"] = cs + e.get("if", [])
        if once: e["once"] = 1
        out["effects"].append(e)
    else:
        for x in r:
            x["if"] = cs + x.get("if", [])
            if once: x["once"] = 1
            out["static"].append(x)
