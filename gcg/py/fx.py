"""カード効果の実行部。tools/cardtext.py が公式テキストから作った手順（steps）をそのまま実行する。

  sel  : 場のユニット・ベースの条件      cond : 発動条件      step : 1つの手順
どのカードを選ぶか・「～してよい」を使うかは、見込みの得点（val）で決める。人が操作しているときは本人に聞く。
"""
from engine import Unit, CardDef, token_card, link_ok      # 先に engine を import すること
EX_BASE = None      # engine が読み込み後に入れる

ADD = {"repair", "breach", "support"}       # 複数もらうと数字が足し合わされるキーワード


class X:
    """効果1つの解決に必要な文脈"""
    __slots__ = ("g", "p", "u", "c", "ref", "foe", "prev", "did", "milled", "paid", "why")

    def __init__(s, g, p, u=None, c=None, ref=None, foe=None, paid=0, why=None):
        s.g, s.p, s.u, s.c, s.ref, s.foe = g, p, u, c, ref, foe
        s.prev, s.did, s.milled, s.paid, s.why = ([ref] if ref is not None else []), 0, [], paid, why


# ================================================================== 条件
def cmatch(f, c, x=None):
    """カードが条件を満たすか"""
    if "anyof" in f: return any(cmatch(y, c, x) for y in f["anyof"])
    if "type" in f and c.type != f["type"]: return False
    if "types" in f and c.type not in f["types"]: return False
    if "traits" in f and not set(f["traits"]) & set(c.traits): return False
    if "color" in f and c.color != f["color"]: return False
    if "notcolor" in f and c.color == f["notcolor"]: return False
    if "lv_le" in f and c.level > f["lv_le"]: return False
    if "lv_ge" in f and c.level < f["lv_ge"]: return False
    if "lv_eq" in f and c.level != f["lv_eq"]: return False
    if "name" in f and not any(n in c.name for n in f["name"]): return False
    if "notname" in f and any(n in c.name for n in f["notname"]): return False
    if "kw" in f and not any(c.keywords.get(k) or ("kw:" + k) in c.st_self for k in f["kw"]): return False
    if "lv_le_ref" in f and (x is None or x.u is None or c.level > x.u.card.level): return False
    return True


def traits(t):
    r = t.card.traits
    g = t.owner.game if t.owner is not None else None
    if g is not None and "trait" in g._aura:
        for y in _aura(t, "trait"): r = r + y
    return r


def match(x, f, t):
    """場のユニット／ベース t が条件を満たすか"""
    if "anyof" in f and not any(match(x, {"side": "any", **y}, t) for y in f["anyof"]): return False
    if "or" in f and match(x, f["or"], t): return True
    if f.get("orself") and t is x.u: return True
    sd = f.get("side", "any")
    if sd != "any" and (t.owner is x.p) != (sd == "me"): return False
    if f.get("other") and t is x.u: return False
    c = t.card
    k = f.get("kind")
    if (c.type == "base") != (k == "base") and k != "both": return False
    if "rested" in f and bool(t.rested) != bool(f["rested"]): return False
    if "damaged" in f and (t.damage > 0) != bool(f["damaged"]): return False
    if f.get("link") and not t.is_link: return False
    if f.get("nolink") and t.is_link: return False
    if f.get("token") and not c.keywords.get("token"): return False
    if f.get("notoken") and c.keywords.get("token"): return False
    if "pilot" in f and (t.pilot is not None) != bool(f["pilot"]): return False
    if "pf" in f and (t.pilot is None or not cmatch(f["pf"], t.pilot)): return False
    if "traits" in f and not set(f["traits"]) & set(traits(t)): return False
    if "color" in f and c.color != f["color"]: return False
    if "lv_le" in f and c.level > f["lv_le"]: return False
    if "lv_ge" in f and c.level < f["lv_ge"]: return False
    if "lv_eq" in f and c.level != f["lv_eq"]: return False
    if "ap_le" in f and t.ap > f["ap_le"]: return False
    if "ap_ge" in f and t.ap < f["ap_ge"]: return False
    if "hp_le" in f and t.hp > f["hp_le"]: return False         # 公式Q&A Q96: 受けたダメージを引いた現在のHP
    if "hp_ge" in f and t.hp < f["hp_ge"]: return False
    if "hp_eq" in f and t.hp != f["hp_eq"]: return False
    if "name" in f and not any(n in c.name for n in f["name"]): return False
    if "linkname" in f and not set(f["linkname"]) & set(c.link): return False
    if "kw" in f and not any(t.kw(q) for q in f["kw"]): return False
    if "nokw" in f and t.kw(f["nokw"]): return False
    if f.get("anykw") and not any(t.kw(q) for q in ("blocker", "repair", "breach", "first_strike", "high_maneuver", "suppression", "support")): return False
    if "trig" in f and not any(e.get("trigger") == f["trig"] for e in list(c.effects) + (list(t.pilot.effects) if t.pilot else [])): return False
    if "battling" in f and _in_battle(x.g, t) != bool(f["battling"]): return False
    if f.get("vs_self") and not (x.u is not None and _foe_of(x.g, x.u) is t): return False
    if f.get("attacked") and getattr(x.g, "_battling", None) is not t: return False
    if "vs" in f:
        o = _foe_of(x.g, t)
        if o is None or not match(x, f["vs"], o): return False
    r = f.get("_ref")
    if "lv_le_ref" in f:
        b = x.prev[0] if x.prev and x.prev[0] is not None and x.prev[0] is not t else x.ref if x.ref is not None and x.ref in x.ref.owner.units else x.u     # 選んだユニット → できごとの主 → 自分
        if b is None or c.level > b.card.level: return False
    if "ap_le_ref" in f and (x.u is None or t.ap > x.u.ap): return False
    return True


def _in_battle(g, t):
    a = getattr(g, "_attacker", None)
    return getattr(g, "_batt_on", False) and (t is a or t is getattr(g, "_battling", None))


def _foe_of(g, t):
    if not getattr(g, "_batt_on", False): return None
    a, b = getattr(g, "_attacker", None), getattr(g, "_battling", None)
    return b if t is a else a if t is b and b is not None else None


def pool(x, f):
    """条件に合う場のカード"""
    ps = [x.p] if f.get("side") == "me" else [x.g.opp(x.p)] if f.get("side") == "op" else x.g.players
    if "or" in f: ps = x.g.players
    k = f.get("kind"); r = []
    for q in ps:
        if k != "base": r += q.units
        if (k in ("base", "both") or "or" in f) and q.base is not None: r.append(q.base)
    r = [t for t in r if match(x, f, t)]
    e = f.get("ext")
    if e and r:
        key = (lambda t: t.hp) if e == "hp_min" else (lambda t: t.card.level)
        b = max(map(key, r)) if e == "lv_max" else min(map(key, r))
        r = [t for t in r if key(t) == b]
    return r


def ok(x, cs):
    for c in cs:
        if not _ok1(x, c): return False
    return True


def _ok1(x, c):
    k, g, p, u = c[0], x.g, x.p, x.u
    if k == "my_turn": return g.active == p.idx
    if k == "op_turn": return g.active != p.idx
    if k == "link": return u is not None and u.is_link
    if k == "paired": return u is not None and u.pilot is not None and cmatch(c[1], u.pilot)
    if k == "units_ge": return len(pool(x, c[2])) >= c[1]
    if k == "units_eq0": return not pool(x, c[1])
    if k == "units_rng": return c[1] <= len(pool(x, c[3])) <= c[2]
    if k == "trash_ge": return sum(1 for t in p.trash if cmatch(c[2], t)) >= c[1]
    if k == "trash_le": return len(p.trash) <= c[1]
    if k == "plv_ge": return p.level >= c[1]
    if k == "self": return u is not None and match(x, {**c[1], "side": "any"} if u.card.type != "base" else {**c[1], "side": "any", "kind": "base"}, u)
    if k == "at_start": return any(i != id(u) and c[1] in tr for i, tr in p.tl.get("start_units", ()))
    if k == "it": return bool(x.prev) and x.prev[0] is not None and match(x, {**c[1], "side": "any"}, x.prev[0])
    if k == "did": return x.did >= (c[1] if len(c) > 1 else 1)
    if k == "not_did": return not x.did
    if k == "did_link": return bool(x.did) and any(t is not None and t.is_link for t in x.prev)
    if k == "milled": return any(cmatch(c[1], t) for t in x.milled)
    if k == "atk_face": return getattr(g, "_batt_on", False) and getattr(g, "_battling", None) is None
    if k == "atk_unit": return getattr(g, "_batt_on", False) and getattr(g, "_battling", None) is not None and match(x, c[1], g._battling)
    if k == "battling":
        o = _foe_of(g, u) if u is not None else None
        return o is not None and match(x, c[1], o)
    if k == "hand_le": return len(p.hand) <= c[1]
    if k == "op_hand_ge": return len(g.opp(p).hand) >= c[1]
    if k == "op_trash_ge": return len(g.opp(p).trash) >= c[1]
    if k == "op_shields_le": return len(g.opp(p).shields) <= c[1]
    if k == "any_shields_le": return any(len(q.shields) <= c[1] for q in g.players)
    if k == "shields_ge": return len(p.shields) >= c[1]
    if k == "pilot_in_play": return any(t.pilot is not None and cmatch(c[1], t.pilot) for t in p.units)
    if k == "no_ex": return p.ex_res + p.ex_rest <= 0
    if k == "op_ex": return g.opp(p).ex_res + g.opp(p).ex_rest > 0
    if k == "used_ex": return bool(p.tl.get("ex_now"))
    if k == "from_trash": return u is not None and "from_trash" in u.flags
    if k == "no_enemy_atk": return not g.opp(p).tl.get("atk")
    if k == "paid_ge": return p.tl.get("paid", 0) >= c[1]
    if k == "paid_by": return any(n >= c[1] and i != id(u) and set(c[2]) & set(t) for n, i, t in p.tl.get("paid_by", ()))
    if k == "no_res_set": return not p.tl.get("res_set")
    if k == "cmd_used": return any(cmatch(c[1], t) for t in p.tl.get("cmd", ()))
    if k == "own_fx_destroyed": return bool(set(c[1]["traits"]) & set(p.tl.get("own_fx", ())))
    if k == "drew_fx": return bool(p.tl.get("drew"))
    if k == "op_discarded": return bool(g.opp(p).tl.get("disc_by_op"))
    if k == "paired_killed": return bool(p.tl.get("pk"))
    if k == "deployed_now": return any(t is not u and t.deployed_turn == g.turn and match(x, c[1], t) for t in p.units)
    if k == "paired_now": return u is not None and u.pilot is not None and u.paired_turn == g.turn
    if k == "by_battle": return x.why is not None and x.why[0] == "battle"
    if k == "by_own": return x.why is not None and x.why[0] == "fx" and x.why[1] is p and x.why[2] is not None and bool(set(c[1]["traits"]) & set(x.why[2].traits))
    if k == "not": return not _ok1(x, c[1])
    if k == "never": return False
    raise ValueError(f"未実装の条件: {k}")


def num(x, n):
    """固定の数、または数えて決まる数"""
    if not isinstance(n, dict): return n
    if "neg" in n: return -num(x, n["neg"])
    k, m = n["n"], n.get("mul", 1)
    if k == "hand": v = len(x.p.hand)
    elif k == "trash":
        L = [t for t in x.p.trash if cmatch(n["f"], t)]
        v = len({t.name for t in L}) if n["f"].get("unique") else len(L)
    elif k == "units": v = len(pool(x, n["f"]))
    elif k == "milled": v = sum(1 for t in x.milled if cmatch(n["f"], t))
    elif k == "chosen": v = x.did
    elif k == "damage": v = x.u.damage if x.u is not None else 0
    elif k == "self_ap": v = x.u.ap // n.get("div", 1) if x.u is not None else 0
    elif k == "paid": v = x.paid
    else: raise ValueError(f"未実装の数: {k}")
    return v * m


# ================================================================== 常在効果
def prep(card):
    """カードの常在効果を種類ごとに引けるようにしておく（1枚につき1回）"""
    a, b, ev = {}, {}, set()
    for s in card.static:
        w = s["who"]
        ks = [k for k in ("ap", "hp", "immune", "dr", "aim", "taunt", "trait", "rest_lv", "freeze") if k in s] + ["kw:" + k for k in s.get("kw", {})]
        if "flag" in s: ks.append("flag:" + s["flag"])
        if w == "cost": ks = ["cost"]
        elif w == "dmg_bonus": ks = ["bonus"]
        elif w == "shields": ks = ["sh:" + k for k in ks]
        elif w == "foe": ks = ["foe:" + k for k in ks]
        for k in ks: (a if w in ("self", "cost") else b).setdefault(k, []).append(s)
    for e in card.effects:
        t = e.get("trigger", "")
        if t.startswith("ev:") or t == "eot": ev.add(t)
    card.st_self, card.st_aura, card.evs = a, b, frozenset(ev)


def game_index(g):
    """この対戦に出てくる可能性のある、全体に効く常在効果と誘発の種類"""
    au, ev = {}, set()
    for q in g.players:
        for c in set(q.deck) | set(q.hand) | set(q.shields) | set(q.trash):
            for k in c.st_aura: au.setdefault(k, set()).add(c)
            ev |= c.evs
    g._aura, g._evs = _Aura({k: frozenset(v) for k, v in au.items()}), ev


class _Aura:
    """全体に効く常在の種類 → それを持つカード。対戦中は変わらないので複製時も共有する"""
    __slots__ = ("d",)

    def __init__(s, d): s.d = d

    def __contains__(s, k): return k in s.d


def _cards(t):
    return (t.card,) if t.pilot is None else (t.card, t.pilot)


def _self(t, key):
    """自分自身に効く常在（パイロットの文も含む）＋一時的に得た効果"""
    r = None
    if not t.mods and key not in t.card.st_self and (t.pilot is None or key not in t.pilot.st_self): return ()
    for c in _cards(t):
        L = c.st_self.get(key)
        if L:
            x = X(t.owner.game, t.owner, t, c)
            for s in L:
                if ok(x, s["if"]): r = r or []; r.append((s, x))
    for m in t.mods:
        if m[0] == "st" and (key in m[1] or (key[:3] == "kw:" and key[3:] in m[1].get("kw", {})) or (key[:5] == "flag:" and m[1].get("flag") == key[5:])):
            x = X(t.owner.game, t.owner, t, t.card)
            if ok(x, m[1]["if"]): r = r or []; r.append((m[1], x))
    return r or ()


def _aura_src(t, key):
    """場のほかのカードから t に効く常在"""
    g = t.owner.game
    S = g._aura.d.get(key)
    if S is None: return
    for q in g.players:
        for y in (q.units if q.base is None else q.units + [q.base]):
            if y.card not in S and (y.pilot is None or y.pilot not in S): continue
            for c in _cards(y):
                L = c.st_aura.get(key)
                if L:
                    x = X(g, q, y, c)
                    for s in L:
                        if isinstance(s["who"], dict) and match(x, s["who"] if t.card.type != "base" else s["who"], t) and ok(x, s["if"]): yield s, x


def _aura(t, key):
    return [s[key] for s, x in _aura_src(t, key)]


def stat(t, key):
    """常在効果による AP/HP/キーワードの合計"""
    o = t.owner
    g = o.game if o is not None else None
    if g is None: return 0
    v = 0
    if key in t.card.st_self or t.mods or t.pilot is not None and key in t.pilot.st_self:
        for s, x in _self(t, key): v += num(x, s["kw"][key[3:]] if key[:3] == "kw:" else s[key])
    if key in g._aura.d:
        for s, x in _aura_src(t, key): v += num(x, s["kw"][key[3:]] if key[:3] == "kw:" else s[key])
    if key == "kw:first_strike" and "foe:" + key in g._aura:
        o2 = _foe_of(g, t)
        if o2 is not None:
            for c in _cards(o2):
                for s in c.st_aura.get("foe:" + key, ()):
                    if ok(X(g, o2.owner, o2, c), s["if"]): v += 1
    return v


def flag(t, name):
    """できる／できないの常在・一時効果"""
    if name in t.flags: return True
    g = t.owner.game if t.owner is not None else None
    if g is None: return False
    k = "flag:" + name
    return bool(_self(t, k)) or (k in g._aura and any(True for _ in _aura_src(t, k)))


def aims(t):
    """アクティブな敵を攻撃対象にできる条件のリスト"""
    return [(s["aim"], x) for s, x in _self(t, "aim")] + [(m[1], X(t.owner.game, t.owner, t, t.card)) for m in t.mods if m[0] == "aim"]


def can_aim(u, t):
    return any(match(x, {**f, "side": "any"}, t) for f, x in aims(u))


def taunt(t, u):
    """敵 u が攻撃するとき、できる限り t を狙わなければならないか"""
    if not t.rested: return False
    if "taunt" in t.flags: return True
    L = [s["taunt"] for s, x in _self(t, "taunt")]
    if "taunt" in t.owner.game._aura: L += _aura(t, "taunt")
    return any(v == 1 or not u.is_link for v in L)


def cost_of(g, p, c, zone="hand", unit=None):
    """今の条件での (Lv, コスト, 代わりに払うもの)"""
    lv, co, alt = c.level, c.cost, None
    L = c.st_self.get("cost")
    if not L: return lv, co, None
    x = X(g, p, None, c)
    for s in L:
        if s["zone"] != zone or not ok(x, s["if"]): continue
        if "pair" in s and not (unit is not None and match(x, s["pair"], unit)): continue
        if "alt" in s:
            a = s["alt"]
            if "destroy" in a and pool(x, {**a["destroy"], "side": "me"}) or "discard" in a and any(h is not c and cmatch(a["discard"], h) for h in p.hand): alt = s
            continue
        if "set_cost" in s: co = min(co, s["set_cost"]); lv = min(lv, s.get("set_lv", lv)); continue
        k = len(pool(x, s["per"])) if "per" in s else 1
        lv += s["lv"] * k; co += num(x, s["cost"]) * k
    return max(0, lv), max(0, co), alt


# ================================================================== ダメージ・破壊
def _immune(t, n, kind, src, card, enemy):
    """kind: 'battle' / 'effect'。無効なら True"""
    L = [(s["immune"], x) for s, x in _self(t, "immune")]
    g = t.owner.game
    if "immune" in g._aura: L += [(s["immune"], x) for s, x in _aura_src(t, "immune")]
    L += [(m[1], X(g, t.owner, t, t.card)) for m in t.mods if m[0] == "immune"]
    for d, x in L:
        if d["src"] not in ("any", kind) or not enemy: continue
        if d.get("max") is not None and n > d["max"]: continue
        if d.get("cmd") and not (card is not None and card.type == "command"): continue
        if "f" in d:
            if src is None: continue
            x.prev = []; x.u = t
            if not match(x, {**d["f"], "side": "any"}, src): continue
        return True
    return False


def _reduce(t, n, kind, src):
    g = t.owner.game
    L = [(s["dr"], s.get("src", "any"), None, x, s) for s, x in _self(t, "dr")]
    if "dr" in g._aura: L += [(s["dr"], s.get("src", "any"), None, x, s) for s, x in _aura_src(t, "dr")]
    for v, k, _, x, s in L:
        if k not in ("any", kind): continue
        if s.get("once"):
            key = (id(t), "dr", id(s))
            if key in t.owner.once: continue
            t.owner.once.add(key)
        n -= v
    for m in list(t.mods):
        if m[0] != "dr" or m[1].get("src", "any") not in ("any", kind): continue
        d = m[1]
        if "f" in d and (src is None or not match(X(g, t.owner, t, t.card), {**d["f"], "side": "any"}, src)): continue
        n -= d["n"]
        if d.get("next"): t.mods.remove(m)
    if t.dr_turn: n -= t.dr_turn
    return max(0, n)


def bonus(g, p, card):
    """『自分の(特徴)のカードが敵ユニットに与えるダメージ+n』"""
    if "bonus" not in g._aura or card is None: return 0
    b = 0
    for y in p.units:
        for c in _cards(y):
            for s in c.st_aura.get("bonus", ()):
                if cmatch(s["f"], card) and ok(X(g, p, y, c), s["if"]): b += s["n"]
    return b


def hurt(g, t, n, kind, src_p, src=None, card=None):
    """ダメージを与える。戻り値は実際に与えた量（破壊は呼び出し側で処理）"""
    enemy = src_p is not t.owner
    if n > 0 and enemy and t.card.type != "base": n += bonus(g, src_p, card)
    if n <= 0 or _immune(t, n, kind, src, card, enemy): return 0
    if enemy or t.mods: n = _reduce(t, n, kind, src) if enemy else n
    if n <= 0: return 0
    t.damage += n
    if "ev:hurt" in g._evs: emit(g, "hurt", src_p, t, kind=kind, enemy=enemy, foe=src)
    return n


def fx_damage(x, t, n):
    """効果ダメージ → 破壊まで"""
    g = x.g; o = t.owner
    d = hurt(g, t, n, "effect", x.p, x.u, x.c)
    if t.hp <= 0 and (t in o.units or t is o.base):
        kill(x, t, "damage")
    return d


def kill(x, t, how="destroy"):
    """効果による破壊"""
    g, o = x.g, t.owner
    if t is o.base:
        g.destroy_base(o); return True
    if t not in o.units: return False
    if how == "destroy" and o is not x.p and flag(t, "fx_undestroy"): return False
    if o is x.p and x.c is not None: o.tl["own_fx"] = tuple(o.tl.get("own_fx", ())) + tuple(x.c.traits)
    g.destroy_unit(o, t, ("fx", x.p, x.c))
    if "ev:fx_destroyed" in g._evs: emit(g, "fx_destroyed", x.p, t)
    if o is not x.p and how == "damage":
        if "ev:kill_card" in g._evs and x.u is not None: emit(g, "kill_card", x.p, x.u, foe=t, battle=False)
        if "ev:kill" in g._evs and x.u is not None: emit(g, "kill", x.p, x.u, foe=t, battle=False)
        if "ev:kill_while" in g._evs and getattr(g, "_batt_on", False): emit(g, "kill_while", x.p, g._attacker, foe=t, battle=False)
    return True


def leave(g, t):
    """破壊以外で場を離れる"""
    o = t.owner
    if t is o.base: o.base = None; return True
    if t in o.units: o.units.remove(t); return True
    return False


def recover(g, t, n):
    b = t.damage; t.damage = max(0, b - n)
    if t.damage < b and "ev:healed" in g._evs: emit(g, "healed", t.owner, t)
    return b - t.damage


# ================================================================== 誘発イベント
def emit(g, ev, actor, unit=None, **d):
    """できごとを全カードに知らせ、当てはまる効果を解決する"""
    if g.winner is not None: return
    k = "ev:" + ev
    if k not in g._evs: return
    todo = []
    for q in (g.players[g.active], g.players[1 - g.active]):        # ターンプレイヤーから（Q108）
        L = q.units if q.base is None else q.units + [q.base]
        if unit is not None and unit.owner is q and unit not in L: L = L + [unit]     # 相打ちで離れていても自身の誘発は働く
        for y in L:
            for c in _cards(y):
                if k in c.evs:
                    for i, e in enumerate(c.effects):
                        if e.get("trigger") == k: todo.append((q, y, c, i, e))
            for m in y.mods:
                if m[0] == "grant" and m[1].get("trigger") == k: todo.append((q, y, y.card, id(m[1]), m[1]))
    for q, y, c, i, e in todo:
        if g.winner is not None: return
        f = e.get("ev") or {}
        x = X(g, q, y, c, ref=unit, foe=d.get("foe"), paid=d.get("n", 0))
        if ev in ("ex", "command", "paid", "fx_draw", "ex_spent"):
            if actor is not q: continue
            if ev == "command" and (not cmatch(f.get("f", {}), d["card"]) or f.get("ex") and not d.get("ex")): continue
            if ev == "paid" and d["n"] < f.get("n", 1): continue
        elif "who" in f:
            if not (f.get("orself") and unit is y) and not match(x, f["who"], unit): continue
        elif unit is not y: continue
        if "foe" in f and (d.get("foe") is None or not match(x, {**f["foe"], "side": "any"}, d["foe"])): continue
        if "pilot" in f and not cmatch(f["pilot"], d["pilot"]): continue
        if ev == "hurt" and (f.get("src", "any") not in ("any", d["kind"]) or f.get("enemy") and not d["enemy"]): continue
        if ev in ("kill", "break", "kill_card") and not d.get("battle") and not f.get("any"): continue
        if f.get("fx") and d.get("battle"): continue
        if f.get("vs_unit") and getattr(g, "_battling", None) is None: continue
        if ev == "fx_rested" and f.get("enemy") and actor is q: continue
        if "if" in f and not ok(x, f["if"]): continue
        if not ok(x, e.get("if", ())): continue
        key = (id(y), c.id, i)
        if e.get("once") and key in q.once: continue
        if e.get("rest_self"):
            if y.rested: continue
            y.rested = True
        if e.get("once"): q.once.add(key)
        g.log(f"  誘発: {c.name}")
        run(x, e["do"])
    g.check_rules()


# ================================================================== 手順の実行
def execute(g, p, e, c, u, why=None):
    """engine の ACTIONS["fx"]。戻り値はカード自身が場か手札へ動いたか（バースト用）"""
    x = X(g, p, u, c, why=why)
    return run(x, e["do"])


def run(x, S):
    moved = False
    for i, st in enumerate(S):
        if x.g.winner is not None: return moved
        if st.get("opt") and not want(x, st, S[i + 1:]):
            x.did = 0; continue
        moved = bool(step(x, st)) or moved
    return moved


def want(x, st, rest):
    """『～してよい』を使うか"""
    ai = x.g.ais[x.p.idx] if x.g.ais else None
    f = getattr(ai, "fx_optional", None)
    if not feasible(x, st): return False
    if f is not None: return f(x.g, x.p, x.c, st)
    v = val(x, [st])
    if rest and rest[0]["op"] == "if" and rest[0]["c"] and rest[0]["c"][0][0] in ("did", "milled"): v += val(x, rest[0]["do"])
    return v > 0


def feasible(x, st):
    o = st["op"]
    if o == "on": return bool(pool(x, st["sel"]))
    if o == "discard": return sum(1 for h in x.p.hand if h is not x.c and cmatch(st.get("f", {}), h)) >= st["n"]
    if o == "exile": return sum(1 for h in x.p.trash if cmatch(st["f"], h)) >= st["n"]
    if o == "pay": return x.p.avail >= st["n"]
    if o == "trash": return any(cmatch(st["f"], h) for h in x.p.trash)
    if o in ("hand_deploy", "hand_pair", "hand_bottom"): return any(cmatch(st["f"], h) for h in x.p.hand)
    return True


def pick(g, q, c, L, dflt, text):
    """q が1つ選ぶ。人が操作中なら聞き、AI なら dflt() の決め方に従う"""
    f = getattr(g.ais[q.idx] if g.ais else None, "fx_choose", None)
    return f(g, q, c, L, 1, text, False)[0] if f is not None and len(L) > 1 else dflt()


def choose(x, L, n, key, text, opt=False, upto=False):
    """L から n 個選ぶ（人が操作中なら聞く）"""
    if not L: return []
    ai = x.g.ais[x.p.idx] if x.g.ais else None
    f = getattr(ai, "fx_choose", None)
    if f is not None and len(L) > (0 if opt or upto else n): return f(x.g, x.p, x.c, L, n, text, opt or upto)
    L = sorted(L, key=key, reverse=True)[:n]
    return [t for t in L if key(t) > 0] if opt or upto else L


def step(x, st):
    g, p, u, o = x.g, x.p, x.u, st["op"]
    opp = g.opp(p)
    if o == "if":
        if ok(x, st["c"]): return run(x, st["do"])
        if st.get("else"): return run(x, st["else"])
        x.did = 0                                       # 条件を満たさず何もしなかった → 続く『そうした場合』も働かない
        return False
    if o == "on":
        n = num(x, st["n"])
        if st["sel"].get("kind") == "area":
            if getattr(g, "_batt_on", False) and g._battling is None: g.hit_shield_area(opp, st["acts"][0]["n"], from_attack=False, src=u, card=x.c); x.did = 1
            return
        L = pool(x, st["sel"])
        k2 = (lambda t: sum(aval(x, t, a) for a in st["acts"]))
        if any(a["a"] == "duel2" for a in st["acts"]):
            M = pool(x, st["sel2"]); x.did = 0
            if L and M:
                a = choose(x, L, 1, lambda t: t.ap, "戦わせる自分のユニット")[0]
                b = choose(x, M, 1, lambda t: (t.hp <= a.ap) * 100 + t.value(), "戦わせる相手のユニット")[0]
                g.duel(a, b); x.did = 1
            return
        if "sel2" in st:
            M = [t for t in pool(x, st["sel2"])]
            if not L or not M: x.did = 0; return
            T = choose(x, L, n, k2, "対象（1つ目）")
            T = T + choose(x, [t for t in M if t not in T], num(x, st["n2"]), k2, "対象（2つ目）")
        else: T = choose(x, L, n, k2, "対象", bool(st.get("opt")), bool(st.get("upto")))
        x.did = len(T)
        if T: x.prev = T
        for t in T:
            for a in st["acts"]: act(x, t, a, st)
        return
    if o == "all":
        T = pool(x, st["sel"]); x.did = len(T)
        cnt = 0
        for t in T:
            for a in st["acts"]: cnt += bool(act(x, t, a, st))
        if any(a["a"] == "rest" for a in st["acts"]): x.did = cnt
        x.prev = T or x.prev
        return
    if o in ("self", "foe", "ref"):
        t = u if o == "self" else x.foe if o == "foe" else x.ref
        x.did = 0
        if t is None or (t not in t.owner.units and t is not t.owner.base): return
        for a in st["acts"]: x.did = max(x.did, 1 if act(x, t, a, st) is not False else 0)
        return
    if o == "last_flag":
        for t in x.prev:
            if t is not None: t.flags.add(st["f"])
        return
    if o == "draw":
        for q in (g.players if st.get("all") else [opp] if st.get("who") == "op" else [p]): g.fx_draw(q, st["n"])
        x.did = st["n"]; return
    if o in ("discard", "op_discard"):
        q = p if o == "discard" else opp
        x.did = 0
        yes = getattr(g.ais[q.idx], "ask_yes", None) if o == "op_discard" and st.get("may") and q.hand else None
        if yes is not None:
            if not yes(g, q, x.c, "手札を1枚捨てて、相手の効果を防ぎますか？", "捨てる", "捨てない"): return
        elif o == "op_discard" and st.get("may") and (len(q.hand) == 0 or g.ais[q.idx].keep_value(g, q, g.ais[q.idx].choose_discard(g, q)) > 5 if hasattr(g.ais[q.idx], "keep_value") else True): return
        for _ in range(st["n"]):
            L = [h for h in q.hand if h is not x.c and cmatch(st.get("f", {}), h)]
            if not L: break
            ai = g.ais[q.idx]
            d = ai.choose_discard(g, q, pool=L) if hasattr(ai, "ask_yes") else ai.choose_discard(g, q)
            if d not in L: d = min(L, key=lambda h: ai.keep_value(g, q, h)) if hasattr(ai, "keep_value") else L[0]
            q.hand.remove(d); q.trash.append(d); x.did += 1
            if o == "op_discard": q.tl["disc_by_op"] = True
            g.log(f"  P{q.idx} が {d.name} を捨てる")
            if st.get("main_if") and d.type == "command" and cmatch(st["main_if"], d): g.activate_main_of(p, d, u)
        return
    if o == "op_player": x.did = 1 if ok(x, st.get("c", ())) else 0; return
    if o == "op_choose":        # 相手が自分のユニットを1体選ぶ
        L = pool(x, st["sel"]); x.did = 0
        if L:
            t = pick(g, opp, x.c, L, lambda: min(L, key=Unit.value), "効果を受ける自分のユニット"); act(x, t, {"a": st["a"]}, st); x.did = 1
        return
    if o == "duel_each":
        if p.units and opp.units:
            a = choose(x, list(p.units), 1, lambda t: t.ap, "戦わせる自分のユニット")[0]
            b = pick(g, p, x.c, list(opp.units), lambda: max(opp.units, key=lambda t: (t.ap >= a.hp, t.hp > a.ap, -t.value())), "戦わせる相手のユニット"); g.duel(a, b)
        return
    if o == "shield_hand":
        x.did = 0
        for _ in range(st["n"]):
            if p.shields: s = p.shields.pop(); p.hand.append(s); p.seen.add(s.id); x.did += 1
        return
    if o == "self_hand":
        if st.get("from") == "trash":
            if x.c in p.trash: p.trash.remove(x.c); p.hand.append(x.c)
            return
        p.hand.append(x.c); return True
    if o == "self_deploy":
        if x.c.type == "base": g.play_base(p, x.c, free=True, from_hand=False); return True
        if x.c.type == "unit" and len(p.units) < g.cfg["max_units"]: g.play_unit(p, x.c, free=True, from_hand=False); return True
        return False
    if o == "as_unit":
        if ok(x, st["c"]) and len(p.units) < g.cfg["max_units"]: g.play_unit(p, g.as_unit(x.c, st["ap"], st["hp"]), free=True, from_hand=False)
        else: p.hand.append(x.c)
        return True
    if o == "self_exile":
        x.did = 0
        if x.c in p.trash: p.trash.remove(x.c); p.exile.append(x.c); x.did = 1
        return
    if o == "self_main": g.activate_main_of(p, x.c, u); return
    if o == "pilot_main":
        if u is not None and u.pilot is not None and u.pilot.type == "command": g.activate_main_of(p, u.pilot, u); p.pair_self = None
        return
    if o == "res_rested":
        for _ in range(st["n"]):
            if p.res_deck > 0 and p.level < g.cfg["max_resources"]: p.res_deck -= 1; p.res_rested += 1
        return
    if o == "res_active":
        for q in (g.players if st.get("all") else [p]):
            k = min(st["n"], q.res_rested); q.res_rested -= k; q.res_active += k
            if k: q.tl["res_set"] = True
        return
    if o == "ex":
        for q in (g.players if st.get("all") else [p]): g.add_ex(q, st["n"], bool(st.get("rested")))
        x.did = 1; return
    if o == "ex_base":
        if p.base is None or p.base.card is EX_BASE: p.base = Unit(EX_BASE, g.turn, p)
        return
    if o == "mill":
        x.milled = []
        for _ in range(min(st["n"], len(p.deck))): c = p.deck.pop(); p.trash.append(c); x.milled.append(c)
        x.did = len(x.milled); return
    if o == "milled_hand":
        L = [c for c in x.milled if cmatch(st["f"], c) and c in p.trash]
        if L: c = pick(g, p, x.c, L, lambda: max(L, key=lambda c: c.ap + c.hp), "手札に加えるカード"); p.trash.remove(c); p.hand.append(c); p.seen.add(c.id)
        return
    if o == "token":
        q = opp if st.get("who") == "op" else p; k = st["k"]
        tk = token_card(k["name"], k["ap"], k["hp"], k["traits"], k["keywords"], "base" if st.get("base") else "unit")
        if st.get("base"):
            if q.base is None or q.base.card is EX_BASE: g.play_base(q, tk, free=True, from_hand=False)
            return
        for _ in range(st["n"]):
            if len(q.units) >= g.cfg["max_units"]: break
            t = g.play_unit(q, tk, free=True, from_hand=False)
            if t is not None and st.get("rested"): t.rested = True
        q.stats["tokens"] = q.stats.get("tokens", 0) + st["n"]; return
    if o == "mode":
        best = max(st["of"], key=lambda S: val(x, S)); f = getattr(g.ais[p.idx], "fx_mode", None)
        return run(x, st["of"][f(g, p, x.c, st["of"])] if f else best)
    if o == "hand_deploy":
        L = [h for h in p.hand if cmatch(st["f"], h)]; x.did = 0
        if L and len(p.units) < g.cfg["max_units"] or L and L[0].type == "base":
            c = choose(x, L, 1, lambda h: h.ap + h.hp + h.cost, "手札から出すカード")
            if c: c = c[0]; p.hand.remove(c); x.did = 1; (g.play_base if c.type == "base" else g.play_unit)(p, c, free=True, from_hand=False)
        return
    if o == "hand_pair":
        L = [h for h in p.hand if cmatch(st["f"], h)]; x.did = 0
        if L and u is not None and u in p.units and u.pilot is None:
            c = pick(g, p, x.c, L, lambda: max(L, key=lambda h: (link_ok(u.card, h), h.pilot_ap + h.pilot_hp)), "セットするカード"); p.hand.remove(c); g.do_pair(p, c, u); x.did = 1
        return
    if o == "hand_bottom":
        L = [h for h in p.hand if cmatch(st["f"], h)]; x.did = 0
        if L: c = pick(g, p, x.c, L, lambda: min(L, key=lambda h: h.cost + h.ap), "デッキの下に置くカード"); p.hand.remove(c); p.deck.insert(0, c); x.did = 1
        return
    if o == "pay":
        x.did = 0
        if p.avail >= st["n"]: g.pay(p, st["n"]); g.fx_paid(p, st["n"], u); x.did = 1
        return
    if o in ("exile", "op_exile"):
        q = p if o == "exile" else opp; x.did = 0
        for n, f in ((st["n"], st["f"]), (st.get("n2", 0), st.get("f2"))):
            L = [c for c in q.trash if f is not None and cmatch(f, c)]
            if o == "exile" and len(L) < n: return
            f2 = getattr(g.ais[p.idx] if g.ais else None, "fx_choose", None)
            for c in (f2(g, p, x.c, L, n, "トラッシュから除外するカード", False) if f2 is not None and len(L) > n else sorted(L, key=lambda c: (c.type == "unit", c.cost))[:n]): q.trash.remove(c); q.exile.append(c); x.did += 1
        return
    if o == "trash":
        L = [c for c in p.trash if cmatch(st["f"], c, x) and c is not x.c or (cmatch(st["f"], c, x) and p.trash.count(c) > 1)]
        x.did = 0
        if st["to"] == "field" and st.get("pay"): L = [c for c in L if p.level >= cost_of(g, p, c, "trash")[0] and p.avail >= cost_of(g, p, c, "trash")[1]]
        if st["to"] == "field" and len(p.units) >= g.cfg["max_units"]: return
        if st["to"] == "pair" and (u is None or u.pilot is not None or u not in p.units): return
        if not L: return
        T = choose(x, L, st["n"], (lambda c: (link_ok(u.card, c) if u is not None and st["to"] == "pair" else 0) * 10 + c.ap + c.hp + c.cost + c.pilot_ap + c.pilot_hp + 0.1), "トラッシュから選ぶカード")
        for c in T:
            p.trash.remove(c); x.did += 1
            if st["to"] == "hand": p.hand.append(c); p.seen.add(c.id)
            elif st["to"] == "pair": g.do_pair(p, c, u)
            else:
                if st.get("pay"): k = cost_of(g, p, c, "trash")[1]; g.pay(p, k); g.fx_paid(p, k, u)
                n = g.play_unit(p, c, free=True, from_hand=False, from_trash=True)
                if n is not None and st.get("rested"): n.rested = True
        return
    if o == "trash_deck":
        x.did = 0
        if len(p.trash) >= st["n"]:
            for _ in range(st["n"]): p.deck.append(p.trash.pop())
            g.rng.shuffle(p.deck); x.did = st["n"]
        return
    if o == "copy_kw":
        x.did = 0
        L = [c for q in g.players for c in q.trash if cmatch(st["f"], c)]
        if L and u is not None:
            KS = ("repair", "breach", "first_strike", "support", "high_maneuver", "suppression", "blocker")
            w = {"suppression": 4, "high_maneuver": 3, "breach": 2, "first_strike": 2, "repair": 1, "blocker": 1}
            c = pick(g, p, x.c, L, lambda: max(L, key=lambda c: sum(w.get(k, 0) for k in KS if c.keywords.get(k))), "能力を写すカード")
            for k in KS:
                if c.keywords.get(k): u.mods.append(("kw", (k, c.keywords[k]), "turn"))
            u.temp_ap += st.get("ap", 0); x.did = 1
        return
    if o in ("look", "dig"):
        for q in (g.players if st.get("all") else [p]): _look(x, q, st)
        return
    if o == "pilot_hand":
        x.did = 0
        pl = u.pilot if u is not None else None
        if pl is not None and (not st.get("color") or pl.color == st["color"]):
            if u in p.units: u.pilot = None
            elif pl in p.trash: p.trash.remove(pl)
            else: return
            (p.deck if st.get("top") else p.hand).append(pl); x.did = 1
        return
    if o == "pair_self": p.pair_self = st["f"]; return
    if o == "pair_ref": p.pair_self = st["f"]; return
    if o == "break_area":
        for _ in range(st["n"]):
            if opp.base is not None: g.destroy_base(opp)
            elif opp.shields: g.break_shield(opp)
        return
    if o == "area_dmg": g.hit_shield_area(opp, st["n"], from_attack=False, src=u, card=x.c); return
    if o == "area_immune": p.area = p.area + ((st["f"],),); return
    raise ValueError(f"未実装の手順: {o}")


def _look(x, q, st):
    g = x.g; ai = g.ais[q.idx] if g.ais else None
    n = min(st["n"], len(q.deck)); top = [q.deck.pop() for _ in range(n)]
    if st["op"] == "dig":
        L = [c for c in top if cmatch(st["f"], c, x)]
        if st["to"] == "field" and len(q.units) >= g.cfg["max_units"]: L = []
        if st["to"] == "pair" and (x.u is None or x.u.pilot is not None): L = []
        L.sort(key=lambda c: ((link_ok(x.u.card, c) if st["to"] == "pair" else 0), c.level <= q.level + 2, c.level, c.cost), reverse=True)
        f = getattr(ai, "fx_choose", None)
        T = f(g, q, x.c, L, st["take"], "加えるカード", True) if f is not None and L else L[:st["take"]]
        x.did = len(T); later = []
        for c in T:
            top.remove(c)
            if st["to"] == "hand": q.hand.append(c); q.seen.add(c.id)
            else: later.append(c)
        _rest(g, q, top, st["rest"])
        for c in later:
            if st["to"] == "field": g.play_unit(q, c, free=True, from_hand=False)
            elif st["to"] == "pair": g.do_pair(q, c, x.u)
            else: q.deck.append(c)
    else:
        f = getattr(ai, "fx_choose", None); free = st["rest"] in ("topbottom", "toptrash")
        if f is not None and top:
            to = "トラッシュに置く" if st["rest"] in ("trash", "toptrash") else "デッキの下に置く"
            keep = f(g, q, x.c, top, st["top"], f"デッキの上に残すカード（残さないカードは{to}）", free); rest = list(top)
            for c in keep: rest.remove(c)
        else:
            top.sort(key=lambda c: _use(q, c), reverse=True)
            keep = top[:st["top"]]; rest = top[st["top"]:]
        if f is None and st["rest"] in ("topbottom", "toptrash"):
            if keep and _use(q, keep[0]) < 1.0: rest = keep; keep = []
        _rest(g, q, rest, "trash" if st["rest"] in ("trash", "toptrash") else "bottom")
        q.deck += keep[::-1]


def _use(q, c):
    """今ほしいカードか（デッキの上に残すかどうか）"""
    v = 1.0 + (c.type == "unit") * 0.5 + c.cost * 0.1
    if c.level > q.level + 2: v -= 1.2
    if c.type == "pilot" and any(link_ok(t.card, c) for t in q.units if t.pilot is None): v += 1.5
    return v


def _rest(g, q, L, to):
    if to == "trash": q.trash += L; return
    if to in ("topbottom", "toptrash") and L:
        if len(L) == 1 and _use(q, L[0]) >= 1.0: q.deck.append(L[0]); return
        if to == "toptrash": q.trash += L; return
    g.rng.shuffle(L)
    for c in L: q.deck.insert(0, c)


# ================================================================== 選んだ対象への動作
def act(x, t, a, st=None):
    g, p, k = x.g, x.p, a["a"]
    o = t.owner
    if t not in o.units and t is not o.base: return False
    if k == "dmg": return fx_damage(x, t, num(x, a["n"]))
    if k == "dmg_self":
        if x.u is not None and x.u in p.units: fx_damage(x, x.u, a["n"])
        return
    if k == "destroy":
        if st is not None and st.get("pilot_only"):
            if t.pilot is not None: o.trash.append(t.pilot); t.pilot = None; _check(x, t)
            return
        return kill(x, t)
    if k == "rest":
        if t.rested: return False
        if o is p and x.u is not None:          # 「代わりに～をレストしてよい」
            b = p.base
            if t is b:
                w = next((y for y in p.units if not y.rested and y is not x.u and flag(y, "rest_for_base")), None)
                if w is not None and w.ap <= 3: t = w
            elif b is not None and not b.rested and any(set(s.get("by", ())) & set(x.u.card.traits) for s, z in _self(b, "flag:rest_for_unit")): t = b
        t.rested = True
        if "ev:fx_rested" in g._evs: emit(g, "fx_rested", p, t)
        return True
    if k == "active":
        if not t.rested or t.card.keywords.get("no_untap"): return False
        if o is not p and flag(t, "no_fx_active") or (o is not p and False): return False
        t.rested = False
        if "ev:fx_active" in g._evs: emit(g, "fx_active", p, t)
        return True
    if k == "bounce":
        if st is not None and st.get("pilot_only"):
            if t.pilot is not None: o.hand.append(t.pilot); t.pilot = None; _check(x, t)
            return
        leave(g, t)
        if not t.card.keywords.get("token"): o.hand.append(t.card.origin or t.card)
        if t.pilot is not None: o.hand.append(t.pilot)
        g.log(f"  手札に戻す {t.card.name}"); return True
    if k == "bottom":
        leave(g, t)
        if t.pilot is not None: o.deck.insert(0, t.pilot)
        if not t.card.keywords.get("token"): o.deck.insert(0, t.card.origin or t.card)
        g.log(f"  デッキの下へ {t.card.name}"); return True
    if k == "heal": return recover(g, t, num(x, a["n"]))
    if k == "mod":
        if "ap" in a:
            v = num(x, a["ap"])
            if v < 0 and o is not p and flag(t, "ap_guard"): v = 0
            if v:
                if a.get("dur") == "battle": t.mods.append(("ap", v, "battle"))
                else: t.temp_ap += v
                if v < 0 and o is not p and "ev:weakened" in g._evs: emit(g, "weakened", p, t)
        for q, v in a.get("kw", {}).items(): t.mods.append(("kw", (q, num(x, v)), a.get("dur", "turn")))
        return True
    if k == "aim": t.mods.append(("aim", _freeze(x, a["f"]), "turn")); return
    if k == "flag": t.flags.add(a["f"]); return
    if k == "freeze": t.mods.append(("freeze", 1, "start")); return
    if k == "immune": t.mods.append(("immune", {q: v for q, v in a.items() if q not in ("a", "dur")}, a["dur"])); return
    if k == "dr": t.mods.append(("dr", {q: v for q, v in a.items() if q not in ("a", "dur")}, a["dur"])); return
    if k == "guard":
        if a["to"] == "self" if "to" in a else False:
            if x.u is not None and x.u is not t: t.mods.append(("guard", x.u, "turn"))
        elif x.u is not None and x.u is not t: x.u.mods.append(("guard", t, "battle"))
        return
    if k == "redirect": g._redirect = t; return
    if k == "slay": _grant(g, t, {"trigger": "ev:hit", "ev": {"foe": a["f"]}, "do": [{"op": "foe", "acts": [{"a": "destroy"}]}]}, "turn"); return
    if k == "grant": _grant(g, t, a["e"], a.get("dur", "turn")); return
    if k == "grant_st": t.mods.append(("st", a["s"], a.get("dur", "turn"))); return
    if k == "duel":
        if x.u is not None and x.u in p.units: g.duel(x.u, t)
        return
    if k == "if":
        if ok(x, a["c"]):
            for b in a["do"]: act(x, t, b, st)
        else:
            for b in a.get("else", ()): act(x, t, b, st)
        return
    if k == "if_dead": return
    if k == "copy":
        if len(p.units) < g.cfg["max_units"] and t.card.keywords.get("token"):
            n = g.play_unit(p, t.card, free=True, from_hand=False)
            if n is not None: n.rested = True
        return
    raise ValueError(f"未実装の動作: {k}")


def _freeze(x, f):
    """『このユニットのLv以下』のように発動時に決まる条件は、数字にしておく"""
    if "ap_le_ref" in f and x.u is not None: return {**{k: v for k, v in f.items() if k != "ap_le_ref"}, "ap_le": x.u.ap}
    if "lv_le_ref" in f and x.u is not None: return {**{k: v for k, v in f.items() if k != "lv_le_ref"}, "lv_le": x.u.card.level}
    return f


def _grant(g, t, e, d):
    e = {"if": [], **e}
    t.mods.append(("grant", e, d))
    if e["trigger"] not in g._evs: g._evs = set(g._evs) | {e["trigger"]}


def _check(x, t):
    if t.hp <= 0 and t in t.owner.units: x.g.destroy_unit(t.owner, t, ("fx", x.p, x.c))


# ================================================================== 見込みの得点（選択と、AIの評価に使う）
def _tv(t):
    return t.value() if t.card.type != "base" else 3 + t.hp


def aval(x, t, a):
    """対象 t に動作 a をする得（自分にとってプラスなら正）"""
    g, p, k = x.g, x.p, a["a"]
    mine = t.owner is p; s = -1 if mine else 1
    atk = mine and g.active == p.idx and g.can_attack(t)
    if k == "dmg":
        n = num(x, a["n"])
        if not mine:
            if n > 0: n += bonus(g, p, x.c)
            if t.card.type != "base" and _immune(t, n, "effect", x.u, x.c, True): return 0
        if n <= 0: return 0
        if t.hp <= n: return s * (_tv(t) + 2)
        if not mine and any(g.can_attack(y) and t.rested and y.ap >= t.hp - n for y in p.units) and g.active == p.idx: return n * 0.4 + _tv(t) * 0.5
        return s * n * (0.45 if not mine else 0.3) + (0.02 * t.ap if not mine else 0)
    if k == "destroy": return s * (_tv(t) + 2) if not (t.owner is not p and flag(t, "fx_undestroy")) else 0
    if k in ("bounce", "bottom"): return s * (_tv(t) * (0.8 if k == "bounce" else 1.0) + (1 if t.card.keywords.get("token") else 0))
    if k == "rest":
        if t.rested: return 0
        if mine: return -(0.4 + (t.ap * 0.7 if atk else 0) + (1.2 if t.kw("blocker") else 0))
        v = 0.5 + 0.3 * t.ap + (1.5 if t.kw("blocker") else 0)
        if g.active == p.idx and any(g.can_attack(y) and y.ap >= t.hp for y in p.units): v += _tv(t) * 0.7
        return v
    if k == "active":
        if not t.rested: return 0
        return -s * (1.0 + 0.6 * t.ap + (1 if t.kw("blocker") else 0))
    if k == "freeze": return s * (0.5 + 0.4 * t.ap) if t.rested else 0
    if k == "heal": return -s * min(num(x, a["n"]), t.damage) * 0.6
    if k == "mod":
        v = 0.0
        if "ap" in a:
            n = num(x, a["ap"])
            if n < 0: v += min(-n, max(0, t.ap)) * 0.5 * s * (1.5 if _in_battle(g, t) else 1) if not (not mine and flag(t, "ap_guard")) else 0
            else: v += -s * (0.8 * n if atk or _in_battle(g, t) else 0.1 * n)
            if _in_battle(g, t) and mine == (n > 0): v += _swing(x, t, n)
        for q, z in a.get("kw", {}).items():
            w = {"blocker": 1.0, "breach": 0.5, "repair": 0.5, "suppression": 2.0, "high_maneuver": 1.2, "first_strike": 1.2, "no_face": -0.5, "support": 0.3}.get(q, 0.5) * (num(x, z) if q in ADD else 1)
            v += -s * w * (1 if atk or q in ("blocker", "repair") or _in_battle(g, t) else 0.1)
        return v
    if k == "aim": return (1.0 + 0.1 * t.ap) if atk and any(not y.rested for y in g.opp(p).units) else 0.05
    if k == "flag": return {"no_attack": 0.0, "no_block": 1.0 if t.kw("blocker") and not t.rested else 0, "no_target": 0.3, "taunt": 0.3 + 0.1 * t.hp, "rush_all": 0.5 * t.ap, "fx_undestroy": 0.2, "no_block_b": 0.5}.get(a["f"], 0)
    if k in ("immune", "dr"):
        v = 0.3 if mine else 0
        f = _foe_of(g, t)
        if f is not None and mine and f.ap >= t.hp: v += t.value() * 0.8
        return v
    if k == "guard": return 0.3 + 0.05 * t.hp
    if k == "redirect":
        f = getattr(g, "_attacker", None)
        return 0 if f is None or f.owner is p else (2.0 + (t.hp > f.ap) * 3 + (t.ap >= f.hp) * f.value() * 0.6 - (t.hp <= f.ap) * t.value() * 0.7 + (g._battling is None) * 1.5)
    if k in ("slay", "grant", "grant_st"): return 1.0 if atk else 0.2
    if k in ("duel", "duel2"):
        if x.u is None: return 0
        return (t.value() + 2 if x.u.ap >= t.hp else 0) - (x.u.value() if t.ap >= x.u.hp else 0)
    if k == "if":
        keep = x.prev
        if a["c"][0][0] == "it": x.prev = [t]          # 選ぶ前の見積もり: その対象を選んだものとして条件を見る
        y = ok(x, a["c"]); x.prev = keep
        return sum(aval(x, t, b) for b in (a["do"] if y else a.get("else", ())))
    if k == "if_dead": return 0.5
    if k == "copy": return t.card.ap + t.card.hp
    if k == "dmg_self": return -(x.u.value() if x.u is not None and x.u.hp <= a["n"] else 0.3 * a["n"])
    return 0


def _swing(x, t, n):
    """戦闘中のユニットのAPが n 変わると勝敗がひっくり返るか"""
    f = _foe_of(x.g, t)
    if f is None: return 0
    if n > 0: return f.value() if t.ap < f.hp <= t.ap + n else 0
    return f.value() if t.ap >= f.hp > t.ap + n else 0


def val(x, S):
    v = 0.0
    for st in S:
        v += sval(x, st)
    return v


def sval(x, st):
    g, p, u, o = x.g, x.p, x.u, st["op"]
    opp = g.opp(p)
    if o == "if":
        k = st["c"][0][0] if st["c"] else ""
        if k in ("did", "milled", "did_link", "not_did"): return val(x, st["do"]) * (1 if k == "did" else 0.5)
        return val(x, st["do"]) if ok(x, st["c"]) else val(x, st.get("else") or [])
    if o == "on":
        if st["sel"].get("kind") == "area": return 1.5 if getattr(g, "_batt_on", False) and g._battling is None else 0
        L = pool(x, st["sel"])
        if not L: return 0
        if "sel2" in st:
            M = pool(x, st["sel2"])
            if not M: return 0
            if st["acts"][0]["a"] == "duel2":
                return max((b.value() + 1 if a.ap >= b.hp else 0) - (a.value() if b.ap >= a.hp else 0) for a in L for b in M)
            f = lambda t: sum(aval(x, t, a) for a in st["acts"])
            return max(map(f, L)) + max(map(f, M))
        w = sorted((sum(aval(x, t, a) for a in st["acts"]) for t in L), reverse=True)[:num(x, st["n"])]
        return sum(q for q in w if q > 0) if st.get("opt") or st.get("upto") else sum(w)
    if o == "all": return sum(sum(aval(x, t, a) for a in st["acts"]) for t in pool(x, st["sel"]))
    if o in ("self", "foe", "ref"):
        t = u if o == "self" else x.foe if o == "foe" else x.ref
        return sum(aval(x, t, a) for a in st["acts"]) if t is not None and t.owner is not None else 0.3
    if o == "draw": return (0 if st.get("all") else -1.5 if st.get("who") == "op" else 1.5) * st["n"]
    if o == "discard": return -0.9 * st["n"]
    if o == "op_discard": return 1.0 * min(st["n"], len(opp.hand))
    if o == "op_choose": L = pool(x, st["sel"]); return min((aval(x, t, {"a": st["a"]}) for t in L), default=0)
    if o == "shield_hand":
        th = sum(1 for t in opp.units if t.ap > 0)
        return st["n"] * (1.2 - (0.5 if len(p.shields) <= 3 else 0.2) * max(1, th) * 0.5)
    if o in ("self_hand", "self_deploy", "as_unit"): return 1.5
    if o == "self_main": return 2.0
    if o == "pilot_main": return val(X(g, p, u, u.pilot), [s for e in u.pilot.effects if e.get("trigger") == "main" for s in e["do"]]) if u is not None and u.pilot is not None and u.pilot.type == "command" else 0
    if o == "res_rested": return 1.8 * st["n"]
    if o == "res_active": return (1.0 * min(st["n"], p.res_rested)) if g.active == p.idx else 0.5
    if o == "ex": return 1.4 * st["n"] if p.ex_res < 5 and not st.get("all") else 0.2
    if o == "ex_base": return 3 if p.base is None else 0.2
    if o == "mill": return 0.2
    if o == "milled_hand": return 0.8
    if o == "token":
        if st.get("base"): return st["k"]["hp"] if p.base is None else 0
        n = min(st["n"], g.cfg["max_units"] - len(p.units)); k = st["k"]
        return (-1 if st.get("who") == "op" else 1) * n * (k["ap"] + k["hp"]) * 0.6
    if o == "mode": return max(val(x, S) for S in st["of"])
    if o in ("hand_deploy", "hand_pair"):
        if o == "hand_pair" and (u is None or u.pilot is not None): return 0
        return max((h.cost + h.ap + h.hp + h.pilot_ap + h.pilot_hp for h in p.hand if cmatch(st["f"], h)), default=0) * 0.5 * (len(p.units) < 6)
    if o == "hand_bottom": return -0.5
    if o == "pay": return -0.7 * st["n"]
    if o == "exile": return -0.15 * st["n"]
    if o == "op_exile": return 0.2
    if o == "trash":
        L = [c for c in p.trash if cmatch(st["f"], c, x)]
        if st.get("pay"): L = [c for c in L if p.avail >= cost_of(g, p, c, "trash")[1]]
        if not L or st["to"] == "field" and len(p.units) >= 6 or st["to"] == "pair" and (u is None or u.pilot is not None): return 0
        b = max(c.ap + c.hp + c.cost + c.pilot_ap + c.pilot_hp for c in L)
        return 1.5 if st["to"] == "hand" else b * (0.6 if not st.get("pay") else 0.3)
    if o == "trash_deck": return 0.3 if len(p.trash) >= st["n"] else 0
    if o == "copy_kw": return 1.0
    if o == "look": return 0.4
    if o == "dig": return 0.5 + 0.2 * st["n"]
    if o == "pilot_hand": return 0.8 if u is not None and u not in p.units else 0.0
    if o in ("pair_self", "pair_ref"): return 1.5 if any(match(x, st["f"], t) and t.pilot is None for t in p.units) else 0
    if o == "break_area": return 3.0 * st["n"]
    if o == "area_dmg": return 2.0
    if o == "area_immune":
        a = getattr(g, "_attacker", None)
        return 3.0 if a is not None and a.owner is not p and g._battling is None and match(x, {**st["f"], "side": "any"}, a) else 0
    return 0.3


def value(g, p, e, c=None, u=None):
    """AI用: この効果を今使うと、どれくらい得か"""
    x = X(g, p, u, c)
    if not ok(x, [q for q in e.get("if", ()) if q[0] not in ("link", "paired", "by_battle", "by_own")]): return 0.0
    v = val(x, e["do"])
    for s in e.get("x", ()): v += val(x, [s])
    return v


def battle_value(g, p, e, c=None, u=None):
    """AI用: アクションステップで使う価値。戦闘中のユニットに関係しない使い方は、急がないので割り引く"""
    v = value(g, p, e, c, u)
    if v <= 0 or not getattr(g, "_batt_on", False): return v
    x = X(g, p, u, c)

    def near(S):
        for s in S:
            if s["op"] == "on" and any(_in_battle(g, t) for t in pool(x, s["sel"]) + (pool(x, s["sel2"]) if "sel2" in s else [])): return True
            if s["op"] in ("area_immune", "self") or s["op"] == "on" and any(a["a"] == "redirect" for a in s["acts"]): return True
            if s["op"] == "if" and near(s["do"]): return True
        return False
    a = g._attacker
    if near(e["do"]):
        rm = a is not None and a.owner is not p and any(s["op"] == "on" and any(b["a"] in ("destroy", "bounce", "bottom") or b["a"] == "dmg" and a.hp <= num(x, b["n"]) for b in s["acts"]) and match(x, s["sel"], a) for s in e["do"] if s["op"] == "on" and "sel" in s and s["sel"].get("kind") != "area")
        return v + (2.5 if rm else 0)          # 攻撃してきた相手を除去すれば、その攻撃も止まる
    return v * 0.35


def kinds(e):
    """効果の種類の一覧 [(名前, 大きさ)]（NNの入力と、AIの『除去カードか』の判定に使う）"""
    r = []

    def go(S):
        for s in S:
            o = s["op"]
            if o == "if": go(s["do"]); go(s.get("else") or [])
            elif o == "mode": [go(q) for q in s["of"]]
            elif o in ("on", "all", "self", "foe", "ref"):
                for a in [b for y in s["acts"] for b in (y["do"] + y.get("else", []) if y["a"] == "if" else [y])]:
                    k = a["a"]; n = a.get("n", 1); n = n if isinstance(n, int) else 2; own = o == "self" or s.get("sel", {}).get("side") == "me"
                    if k == "dmg": r.append(("damage_all" if o == "all" else "self_dmg" if own else "damage", n))
                    elif k in ("destroy", "bottom"): r.append(("self_dmg" if own else "destroy", 1))
                    elif k == "bounce": r.append(("bounce_hand", 1))
                    elif k == "rest": r.append(("rest", 1)) if not own else None
                    elif k == "active": r.append(("set_active", 1))
                    elif k == "heal": r.append(("recover", n))
                    elif k == "mod":
                        if "ap" in a: v = a["ap"] if isinstance(a["ap"], int) else 2 if "neg" not in a["ap"] else -2; r.append(("buff", v) if v > 0 else ("debuff_ap", -v))
                        if "kw" in a: r.append(("grant_flag", 1))
                    elif k == "aim": r.append(("aim", 1))
                    elif k in ("immune", "dr", "guard", "redirect"): r.append(("protect", 1))
                    elif k in ("grant", "grant_st", "slay"): r.append(("grant_flag", 1))
                    elif k == "freeze": r.append(("rest", 1))
                    elif k in ("duel", "duel2"): r.append(("damage", 3))
                    elif k == "copy": r.append(("deploy_token", 2))
            elif o == "draw": r.append(("draw", s["n"]))
            elif o == "discard": r.append(("discard", s["n"]))
            elif o in ("op_discard", "op_choose"): r.append(("op_loss", s.get("n", 1)))
            elif o == "token": r.append(("deploy_token", (s["k"]["ap"] + s["k"]["hp"]) * s["n"] / 2))
            elif o in ("ex", "res_rested", "res_active"): r.append(("ex_resource", s["n"]))
            elif o == "trash": r.append(("revive" if s["to"] == "field" else "trash_hand", 1))
            elif o in ("dig", "look"): r.append(("dig" if o == "dig" else "scry", s["n"]))
            elif o in ("mill",): r.append(("mill", s["n"]))
            elif o in ("hand_deploy", "hand_pair"): r.append(("revive", 1))
            elif o in ("break_area", "area_dmg"): r.append(("shield_damage", s["n"]))
            elif o == "duel_each": r.append(("damage", 3))
            elif o in ("self_hand", "self_deploy", "shield_hand"): r.append(({"self_hand": "to_hand", "self_deploy": "deploy_self", "shield_hand": "shield_to_hand"}[o], 1))
            elif o == "self_main": r.append(("activate_self_main", 1))
            elif o in ("area_immune",): r.append(("protect", 1))
    go(e.get("do", []))
    return r


REMOVAL = {"destroy", "damage", "damage_all", "bounce_hand"}


def removal(e):
    return any(k in REMOVAL for k, _ in (e.get("kinds") or ()))
