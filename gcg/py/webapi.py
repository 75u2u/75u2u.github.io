"""ブラウザ（Pyodide）から呼ぶ入口。引数と戻り値はすべて JSON 文字列。"""
import json
import sim, engine
from ai import make_ai, PROFILES
import ai_learn
import ai_nn
import deck_nn

_ready = False


def init():
    global _ready
    if not _ready:
        sim._init(["data/cards_gcg.json"])
        _ready = True
    return json.dumps({"cards": len(sim._POOL), "profiles": sorted(PROFILES)})


def _ai(name):
    return name if name in PROFILES else "default"


def validate(deck_json):
    d = {k: int(v) for k, v in json.loads(deck_json).items() if int(v) > 0}
    return json.dumps(sim.validate(d, sim._POOL), ensure_ascii=False)


def batch(deck_json, ai, opp_json, opp_ai, n, seed0):
    """自分のデッキを P0 として n 戦。先攻後攻は交互。"""
    A = [sim._POOL[x] for x in sim.expand(json.loads(deck_json))]
    B = [sim._POOL[x] for x in sim.expand(json.loads(opp_json))]
    ai, opp_ai = _ai(ai), _ai(opp_ai)
    w = fw = fn = 0
    turns, played = [], []
    for i in range(int(n)):
        first = (int(seed0) + i) % 2
        g = engine.Game(list(A), list(B), make_ai(ai), make_ai(opp_ai), seed=int(seed0) + i, first=first)
        g.run()
        win = 1 if g.winner == 0 else 0
        w += win
        if first == 0:
            fn += 1; fw += win
        turns.append([(g.turn + 1) // 2, win])
        played.append(sorted(g.players[0].played))
    return json.dumps({"w": w, "n": int(n), "fw": fw, "fn": fn, "turns": turns, "played": played})


def replay(deck_json, ai, opp_json, opp_ai, seed, names_json):
    """1試合の注釈つき棋譜を返す。"""
    names = json.loads(names_json)
    A = [sim._POOL[x] for x in sim.expand(json.loads(deck_json))]
    B = [sim._POOL[x] for x in sim.expand(json.loads(opp_json))]
    ais = [make_ai(_ai(ai)), make_ai(_ai(opp_ai))]
    seed = int(seed)
    g = engine.Game(A, B, ais[0], ais[1], seed=seed, first=seed % 2, verbose=True)

    def board(q):
        if not q.units:
            return "なし"
        return " / ".join(
            f"{u.card.name}{'+' + u.pilot.name if u.pilot else ''}({u.ap}/{u.hp}{',R' if u.rested else ''}{',LINK' if u.is_link else ''})"
            for u in q.units)

    def wrap(a):
        om = a.main_phase

        def mp(gg, p, om=om):
            if gg is g:
                o = gg.opp(p)
                base = lambda q: (f"ベース {q.base.card.name}(HP{q.base.hp})" if q.base else "ベースなし")
                g.log(f"────── ターン{(g.turn + 1) // 2}：{names[p.idx]}の番 ──────")
                g.log(f"  自分: シールド{len(p.shields)} {base(p)} / レベル{p.level} / 手札{len(p.hand)}枚: {', '.join(c.name for c in p.hand)}")
                g.log(f"  自分の盤面: {board(p)}")
                g.log(f"  相手: シールド{len(o.shields)} {base(o)} / 手札{len(o.hand)}枚 / 盤面: {board(o)}")
            om(gg, p)
        a.main_phase = mp
    for a in ais:
        wrap(a)
    w = g.run()
    L = [f"{names[0]}（AI: {ai}） 対 {names[1]}（AI: {opp_ai}）　先攻: {names[seed % 2]}",
         "表記: ユニット名(AP/HP, R=レスト, LINK=リンク中)", ""]
    L += [str(l).replace("P0:", names[0] + ":").replace("P1:", names[1] + ":") for l in g.logs]
    L += ["", f"勝者: {names[w] if w is not None else '引き分け'}（{(g.turn + 1) // 2}ターン目）"]
    return json.dumps({"log": "\n".join(L), "winner": w}, ensure_ascii=False)


def set_nn(js):
    """専用NN（対戦AI）を読み込む"""
    return json.dumps(ai_nn.load(json.loads(js)))


def set_deck_nn(js):
    """デッキ構築用NNを読み込む"""
    return deck_nn.load(json.loads(js))


def propose(js):
    """デッキ構築用NNによる入れ替え案"""
    m = json.loads(js)
    return json.dumps(deck_nn.propose(m["deck"], m["ai"], m["opps"], m["pool"], m.get("style") or None, m["sizes"], int(m["steps"]), int(m["seed"])))


def set_models(js, cand):
    return json.dumps(ai_learn.set_models(js, bool(cand)))


def selfplay(deck_json, ai, opp_json, opp_ai, n, seed0):
    """AI同士の対戦を記録する。各ターン終了時の局面の特徴量と、その手番側が最終的に勝ったか。"""
    A = [sim._POOL[x] for x in sim.expand(json.loads(deck_json))]
    B = [sim._POOL[x] for x in sim.expand(json.loads(opp_json))]
    names = [_ai(ai), _ai(opp_ai)]
    out, wins = {}, 0
    for i in range(int(n)):
        ais = [make_ai(names[0]), make_ai(names[1])]
        g = engine.Game(list(A), list(B), ais[0], ais[1], seed=int(seed0) + i, first=(int(seed0) + i) % 2)
        g.setup()
        rec = []
        while g.winner is None and g.turn < g.cfg["max_turns"]:
            g.turn += 1
            p = g.players[g.active]
            g.start_phase(p)
            if g.winner is None:
                ais[p.idx].main_phase(g, p)
            if g.winner is None:
                g.end_phase(p)
                if g.winner is None:
                    a = ais[p.idx]
                    he = a.hand_eval(g, p.idx) if hasattr(a, "hand_eval") else (a.s_eval(g, p.idx) if hasattr(a, "s_eval") else 0.0)
                    rec.append((p.idx, ai_learn.feats(g, p.idx, he)))
            g.active = 1 - g.active
        if g.winner is None:
            continue
        wins += g.winner == 0
        for who, x in rec:
            b = ai_learn.base_of(names[who])
            d = out.setdefault(b, {"X": [], "Y": []})
            d["X"].append([round(v, 3) for v in x]); d["Y"].append(1 if who == g.winner else 0)
    return json.dumps({"data": out, "w": wins, "n": int(n)})
