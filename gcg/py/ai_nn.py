"""対戦用の専用ニューラルネット（numpy 不要・ブラウザでも動く推論側）。学習は tools/nn_train.py。

構造（場のユニットと手札を1枚ずつ読み、足し合わせてから判断する）
  手札の各カード      → 共有の層 H  → 合計 ┐
  自分の各ユニット    → 共有の層 U  → 合計 ├→ 層1 → 層2 → ① 勝つ確率  ② これから得る報酬
  相手の各ユニット    → 共有の層 U  → 合計 │
  局面の数値（61+3個） → 標準化 ─────────── ┘
カードは番号でなく性能（Lv・コスト・AP/HP・キーワード・効果の種類）で読むので、新弾のカードにもそのまま使える。
"""
import math
import random
from math import sumprod
import ai_learn
import ai_value_feat as _F
from ai import PROFILES
from ai_learn import BASES
from engine import link_ok

ACTS = ["damage", "damage_all", "destroy", "bounce_hand", "rest", "debuff_ap", "buff", "grant_flag", "aim", "protect", "set_active", "recover",
        "draw", "discard", "dig", "scry", "mill", "trash_hand", "revive", "deploy_token", "ex_resource", "op_loss", "shield_damage",
        "shield_to_hand", "to_hand", "deploy_self", "self_dmg", "activate_self_main"]
TRIGS = ["burst", "deploy", "main", "attack", "paired", "linked", "destroyed", "activate_main", "activate_action", "eot", "ev"]
STS = ["ap", "hp", "kw", "aim", "guard", "aura", "cost"]
KWS = ["action", "blocker", "action_only", "breach", "repair", "support", "suppression", "high_maneuver", "first_strike"]
NS = 10 + len(KWS) + len(ACTS) + len(TRIGS) + len(STS) + 1
ND = 8


def static(c):
    """カード1枚の性能ベクトル"""
    v = [1.0 if c.type == t else 0.0 for t in ("unit", "pilot", "command", "base")]
    v += [(c.level or 0) / 8, (c.cost or 0) / 8, (c.ap or 0) / 6, (c.hp or 0) / 6, (c.pilot_ap or 0) / 3, (c.pilot_hp or 0) / 3]
    v += [1.0 if c.keywords.get(k) else 0.0 for k in KWS]
    a = {}
    for e in c.effects:
        for k, m in e.get("kinds") or ():
            a[k] = a.get(k, 0.0) + min(4, max(1, m)) / 2
        a["t:" + str(e.get("trigger")).split(":")[0]] = 1.0
    for s in c.static:
        w = s["who"]
        q = "cost" if w == "cost" else "aura" if w != "self" else "ap" if "ap" in s else "hp" if "hp" in s else "kw" if "kw" in s else "aim" if "aim" in s else "guard"
        a["s:" + q] = a.get("s:" + q, 0.0) + 1.0
    v += [min(3.0, a.get(k, 0.0)) for k in ACTS] + [a.get("t:" + t, 0.0) for t in TRIGS] + [min(2.0, a.get("s:" + t, 0.0)) for t in STS]
    v.append(1.0)
    return v


def dyn(u):
    return [u.ap / 6, u.hp / 6, u.damage / 6, 1.0 if u.rested else 0.0, 1.0 if u.is_link else 0.0, 1.0 if u.pilot is not None else 0.0,
            1.0 if u.kw("blocker") else 0.0, 1.0]


def glob(g, me, hand_eval):
    v = list(_F.feat_dict(g, me).values())
    p, o = g.players[me], g.players[1 - me]
    v += [max(-150.0, min(150.0, hand_eval)), p.avail, o.avail, 1.0 if g.first == me else 0.0]
    return v


class Net:
    """重み: H[hs][NS] U[us][NS] P[us][NS] D[us][ND] / A[h1][..] a / B[h2][h1] b / W[2][h2] w"""
    def __init__(self, d):
        self.d = d
        self.st = None
        for k, v in d.items():
            setattr(self, k, v)
        self.isd = [1.0 / s for s in self.sd]
        self.ch, self.cu, self.cp = {}, {}, {}
        self.nu = len(self.U)

    def _c(self, cache, W, c, relu):
        k = (c.id, c.ap, c.hp, c.type)      # トークンは同名でも性能が違うことがある
        r = cache.get(k)
        if r is None:
            s = self._vec(c)
            y = [sumprod(w, s) for w in W]
            r = cache[k] = [x if x > 0 else 0.0 for x in y] if relu else y
        return r

    def _vec(self, c):
        """カードの性能ベクトル。旧版のネットは、当時のカード表現（st）を自分で持つ"""
        if self.st is None:
            return static(c)
        n = len(self.H[0])
        return self.st.get(c.id) or static(c)[:10 + len(KWS)] + [0.0] * (n - 11 - len(KWS)) + [1.0]

    def _side(self, us):
        t = [0.0] * self.nu
        for u in us:
            y = self._c(self.cu, self.U, u.card, False)
            d = dyn(u)
            if u.pilot is not None:
                q = self._c(self.cp, self.P, u.pilot, False)
                for i, w in enumerate(self.D):
                    z = y[i] + q[i] + sumprod(w, d)
                    if z > 0: t[i] += z
            else:
                for i, w in enumerate(self.D):
                    z = y[i] + sumprod(w, d)
                    if z > 0: t[i] += z
        return t

    def run(self, g, me, hand_eval):
        c = self.clip
        x = [max(-c, min(c, (v - m) * s)) for v, m, s in zip(glob(g, me, hand_eval), self.mu, self.isd)]
        p, o = g.players[me], g.players[1 - me]
        t = [0.0] * len(self.H)
        for cd in p.hand:
            t = [a + b for a, b in zip(t, self._c(self.ch, self.H, cd, True))]
        x += t; x += self._side(p.units); x += self._side(o.units)
        h = [max(0.0, sumprod(w, x) + b) for w, b in zip(self.A, self.a)]
        h = [max(0.0, sumprod(w, h) + b) for w, b in zip(self.B, self.b)]
        z, r = (sumprod(w, h) + b for w, b in zip(self.W, self.w))
        return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z)))), r


class Pair:
    """別々の棋譜で学んだ2つのネットの合議（平均）。片方の読み違いを打ち消す"""
    def __init__(self, a, b):
        self.a, self.b = a, b

    def run(self, g, me, hand_eval):
        (p, r), (q, s) = self.a.run(g, me, hand_eval), self.b.run(g, me, hand_eval)
        return (p + q) / 2, (r + s) / 2


def mull_feat(hand, first, deck):
    """最初の手札の数値: Lvごとの枚数・リンクできる組・重さ・デッキ平均との差（deck=50枚のカード）"""
    u = [c for c in hand if c.type == "unit"]
    f = [float(sum(1 for c in u if c.level == k)) for k in (1, 2, 3, 4, 5)] + [float(sum(1 for c in u if c.level >= 6))]
    f += [float(sum(1 for c in hand if c.type == t)) for t in ("pilot", "command", "base")]
    pairs = sum(1 for a in u if any(b.type == "pilot" and link_ok(a, b) for b in hand))
    f += [float(pairs > 0), min(3.0, float(pairs))]
    low = [c for c in u if c.level <= 3]
    lv = sum(c.level for c in hand) / 5
    f += [float(not low), float(len(low) >= 2), float(len(low) >= 3), lv, len({c.id for c in hand}) / 5]
    al = sum(c.level for c in deck) / len(deck)
    lo = sum(1 for c in deck if c.type == "unit" and c.level <= 3) / len(deck)
    return f + [al, lo, lv - al, len(low) / 5 - lo, float(first), float(lo > .35), float(lo < .25)]


def mull_adv(m, x):
    """残したときと引き直したときの、勝ちやすさの差（＋なら残す）。4つの小さなネットの平均"""
    z = [max(-4.0, min(4.0, (v - a) / s)) for v, a, s in zip(x, m["mu"], m["sd"])]
    t = 0.0
    for n in m["nets"]:
        h = [max(0.0, sumprod(w, z) + b) for w, b in zip(n["A"], n["a"])]
        o = [sumprod(w, h) + b for w, b in zip(n["B"], n["b"])]
        t += o[0] - o[1]
    return t / len(m["nets"])


MULL = {}
NETS = {}     # "N": 最強（深い先読み）, "K": 標準（同じネットで浅い先読み）, "X": 検証用 → (Net, 設定)


def set_net(slot, d):
    """d = {"net": 重み, "pm": {評価の混ぜ方・探索の設定}}"""
    if not d:
        NETS.pop(slot, None); MULL.pop(slot, None)
    else:
        NETS[slot] = (Net(d["net"]) if not d.get("net2") else Pair(Net(d["net"]), Net(d["net2"])), d.get("pm") or {})
        MULL[slot] = d.get("mull")


def load(d):
    """配布用ファイル data/ai_nn.json を読む。d = {"net", "mull", "pm": 最強の設定, "pm_std": 標準の設定}"""
    set_net("N", d)
    set_net("K", {**d, "pm": d.get("pm_std") or {}} if d else None)
    if d:
        n = NETS["N"][0]
        NETS["K"] = (n.a if isinstance(n, Pair) else n, NETS["K"][1])     # 重みは共有。標準は速さを優先して1つだけ使う
    return bool(d)


def _nnify(base, slot):
    S = PROFILES[base + "_s"]

    class N(S):
        nn_win, nn_rew, nn_hand = 1.0, 0.0, 0.0     # 勝率・報酬・手作り評価の混ぜ方

        def __init__(self, **kw):
            super().__init__(**kw)
            self._net, pm = NETS.get(slot) or (None, {})
            for k, v in {**pm, **((pm.get("by") or {}).get(base) or {})}.items():
                if k != "by":
                    setattr(self, k, v)

        def mulligan(self, g, p):
            m = MULL.get(slot)
            if m and len(p.hand) == 5:
                return mull_adv(m, mull_feat(p.hand, g.first == p.idx, p.hand + p.deck)) < 0
            return S.mulligan(self, g, p)

        def hand_eval(self, h, me):
            return S.s_eval(self, h, me)

        def s_eval(self, h, me):
            v = S.s_eval(self, h, me)
            if self._net is None or h.winner is not None:
                return v
            w, r = self._net.run(h, me, v)
            return self.nn_win * (w - 0.5) * 200.0 + self.nn_rew * r * 100.0 + self.nn_hand * v
        # ブロックの判断: 「受ける」「誰でブロックするか」を実際に進め、相手の残りの攻撃と自分の次のターンまで見て決める
        nn_block = 0          # 1候補あたりの試行回数（0=従来のルール）
        nn_block_margin = 3.0 # 従来のルールの判断より、この点数以上良いときだけ変える

        def choose_blocker(self, g, p, attacker, target, cands):
            std = S.choose_blocker(self, g, p, attacker, target, cands)
            if self._net is None or not self.nn_block or attacker not in g.players[1 - p.idx].units:
                return std
            o = g.players[1 - p.idx]
            ai, ti = o.units.index(attacker), (p.units.index(target) if target in p.units else None)
            if not hasattr(self, "_brng"):
                self._brng = random.Random(77 + p.idx)
            seeds = [self._brng.random() for _ in range(self.nn_block)]
            opts = sorted(cands, key=lambda u: u.value())[:3]
            if std is not None and std not in opts:
                opts.append(std)
            val = {}
            for b in [None] + opts:
                bi = p.units.index(b) if b is not None else None
                v = [self._block_try(g, p.idx, ai, ti, bi, sd) for sd in seeds]
                v = [x for x in v if x is not None]
                if v:
                    val[bi] = sum(v) / len(v)
            si = p.units.index(std) if std is not None else None
            if si not in val:
                return std
            bi = max(val, key=val.get)
            if val[bi] < val[si] + self.nn_block_margin:
                return std
            return p.units[bi] if bi is not None else None

        def _block_try(self, g, me, ai, ti, bi, seed):
            h = self._s_clone(g, me, random.Random(seed))
            p, o = h.players[me], h.players[1 - me]
            u, t = o.units[ai], (p.units[bi] if bi is not None else p.units[ti] if ti is not None else None)
            try:
                if bi is not None:
                    t.rested = True
                if t is None:
                    h.hit_shield_area(p, u.ap, suppression=bool(u.kw("suppression")), from_attack=True, attacker=(o, u))
                else:
                    h.battle(o, u, p, t)
                if h.winner is None: h.ais[o.idx].main_phase(h, o)      # 相手の残りの攻撃
                if h.winner is None: h.end_phase(o)
                if h.winner is None:
                    h.active = me; h.turn += 1; h.start_phase(p)
                if h.winner is None: h.ais[me].main_phase(h, p)         # 自分の次のターン
                if h.winner is None: h.end_phase(p)
            except Exception:   # noqa: BLE001
                return None
            return self.s_eval(h, me)
    N.__name__ = "NN" + slot + S.__name__
    PROFILES[base + "_" + slot] = N


for _b in BASES:
    if _b + "_s" in PROFILES:
        for _sl in ("N", "K", "X"):
            _nnify(_b, _sl)
ai_learn.attach("_N")       # この端末での追加学習は、最強AI（_N）の上に積む
