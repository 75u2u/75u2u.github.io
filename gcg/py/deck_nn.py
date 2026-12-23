"""デッキ構築用の専用ニューラルネット（推論側・numpy 不要）。学習は tools/nn/deck_train.py。

2つのデッキを読み、どちらが勝つかを予測する:  P(Aが勝つ) = σ( f(A,B) − f(B,A) )
その予測を使い、次の点数が最大になるデッキを「焼きなまし」で探す（1案あたり1ミリ秒以下なので数千案を試せる）。
  報酬: 優勝デッキ全体への予測勝率（使用数で重みづけ）
  罰  : 苦手な相手が残る（デッキ種別ごとの勝率のばらつき）／ 3つのネットの意見が割れる（未知の構築）／
        元のデッキから離れすぎる（未検証の入れ替え枚数）
"""
import json, math, random
from math import sumprod
import sim
from engine import link_ok
from ai_nn import static

AI = ["aggro2", "default", "mf", "trade", "g_def", "g_def_kd", "trade_kd"]
R_SPREAD, R_DOUBT, R_FAR = 0.25, 1.0, 0.0015     # 罰の重さ
NETS = []
_st, _lk = {}, {}


def load(d):
    NETS.clear()
    NETS.extend(d or [])
    for n in NETS:
        n["c"] = {}
    return len(NETS)


def _s(i):
    r = _st.get(i)
    if r is None:
        r = _st[i] = static(sim._POOL[i])
    return r


def _link(a, b):
    r = _lk.get((a, b))
    if r is None:
        r = _lk[(a, b)] = bool(sim._POOL[a].link) and link_ok(sim._POOL[a], sim._POOL[b])
    return r


def stats(d):
    """デッキ全体の数値（Lvごとのユニット枚数・種類別枚数・リンクの組・重さ・ブロッカー数など）"""
    P = sim._POOL
    un = [(i, n) for i, n in d.items() if P[i].type == "unit"]
    pi = [(i, n) for i, n in d.items() if P[i].type == "pilot"]
    f = [float(sum(n for i, n in un if P[i].level == k)) for k in range(1, 7)] + [float(sum(n for i, n in un if P[i].level >= 7))]
    f += [float(sum(n for i, n in d.items() if P[i].type == t)) for t in ("unit", "pilot", "command", "base")]
    pu = {p: sum(m for u, m in un if _link(u, p)) for p, _ in pi}
    f.append(sum(min(n, 4) * min(pu[p], 8) for p, n in pi) / 8)
    f.append(sum(n * pu[p] for p, n in pi) / 16)
    f += [sum(n * P[i].level / 8 for i, n in un) / 3, sum(n * P[i].cost / 8 for i, n in d.items()) / 3,
          float(sum(n for i, n in d.items() if P[i].keywords.get("blocker"))),
          sum(n * P[i].ap / 6 for i, n in un), sum(n * P[i].hp / 6 for i, n in un), float(len(d))]
    return [x / 10 for x in f]


def enc(net, d, st, ai):
    t = [0.0] * len(net["E"])
    for i, n in d.items():
        v = net["c"].get(i)
        if v is None:
            s = _s(i); own = net["I"].get(i)
            v = [sumprod(w, s) for w in net["E"]]
            v = net["c"][i] = [a + b for a, b in zip(v, own)] if own else v
        t = [a + n * b for a, b in zip(t, v)]
    return [x / 10 for x in t] + [(x - a) * b for x, a, b in zip(st, net["sh"], net["sc"])] + [1.0 if a == ai else 0.0 for a in AI]


def _split(net, x):
    """1層目を「自分側に置いたとき」「相手側に置いたとき」に分けて先に計算しておく"""
    k = len(x)
    return [sumprod(w[:k], x) for w in net["A"]], [sumprod(w[k:], x) for w in net["A"]]


def _top(net, u, v):
    h = [max(0.0, a + b + c) for a, b, c in zip(u, v, net["a"])]
    h = [max(0.0, sumprod(w, h) + b) for w, b in zip(net["B"], net["b"])]
    return sumprod(net["W"][0], h)


class Judge:
    """opps = [{"cards","ai","weight","arch"}] に対する勝率の予測器"""
    def __init__(self, opps):
        self.o = [(o.get("weight", 1), o.get("arch", ""), [_split(n, enc(n, o["cards"], stats(o["cards"]), o["ai"])) for n in NETS]) for o in opps]
        self.tw = sum(o[0] for o in self.o)

    def rate(self, d, ai):
        """→ (平均勝率, 種別ごとのばらつき, ネット間の意見の割れ)"""
        st = stats(d); per = []; ar = {}
        for k, n in enumerate(NETS):
            a, b = _split(n, enc(n, d, st, ai)); t = 0.0
            for w, arch, sp in self.o:
                p = 1 / (1 + math.exp(-max(-20, min(20, _top(n, a, sp[k][1]) - _top(n, sp[k][0], b)))))
                t += w * p
                q = ar.setdefault(arch, [0.0, 0.0]); q[0] += w * p; q[1] += w
            per.append(t / self.tw)
        m = sum(per) / len(per)
        sd = math.sqrt(sum((x - m) ** 2 for x in per) / len(per))
        v = [a / b for a, b in ar.values()]
        spread = math.sqrt(sum((x - m) ** 2 for x in v) / len(v))
        return m, spread, sd


def style_ok(style, d):
    P = sim._POOL; n = sum(d.values())
    lv = sum(P[i].level * k for i, k in d.items()) / n; co = sum(P[i].cost * k for i, k in d.items()) / n
    blk = sum(k for i, k in d.items() if P[i].type == "unit" and P[i].keywords.get("blocker"))
    return lv < 3.2 if style == "aggro" else lv >= 3.2 if style == "mid" else (co >= 2.2 and blk >= 10) if style == "control" else True


def propose(deck, ai, opps, pool, style=None, sizes=(4, 8, 14), steps=1200, seed=1):
    """元のデッキから最大 sizes 枚まで入れ替えた案を、大きさごとに1つずつ返す"""
    J = Judge(opps); rng = random.Random(seed); out = []
    m0, s0, d0 = J.rate(deck, ai)
    base = m0 - R_SPREAD * s0
    pool = [i for i in pool if i in sim._POOL]
    for mx in sizes:
        cur, cs = dict(deck), base; best, bs = None, base
        for t in range(steps):
            T = 0.012 * (1 - t / steps) + 0.0005
            e = dict(cur)
            for _ in range(rng.choice((1, 1, 2))):
                far = [i for i in e if e[i] > deck.get(i, 0)]
                o = rng.choice(far) if far and rng.random() < 0.3 else rng.choice(list(e))
                back = [i for i in deck if e.get(i, 0) < deck[i]]
                i = rng.choice(back) if back and rng.random() < 0.3 else rng.choice(pool)
                k = min(e.get(o, 0), rng.choice((1, 1, 2, 4)), 4 - e.get(i, 0))
                if o == i or k <= 0: continue
                e[o] -= k
                if not e[o]: del e[o]
                e[i] = e.get(i, 0) + k
            n = sum(max(0, e.get(i, 0) - deck.get(i, 0)) for i in e)
            if not n or n > mx or not style_ok(style, e): continue
            m, s, d = J.rate(e, ai)
            v = m - R_SPREAD * s - R_DOUBT * max(0.0, d - d0) - R_FAR * n
            if (v > cs or rng.random() < math.exp((v - cs) / T)) and not sim.validate(e, sim._POOL):
                cur, cs = e, v
                if v > bs: best, bs = dict(e), v
        if best: out.append({"d": best, "gain": bs - base, "wr": J.rate(best, ai)[0], "wr0": m0})
    return out
