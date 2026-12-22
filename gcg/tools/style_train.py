"""スタイル別（アグロ・ミッドレンジ・コントロール）の評価モデルを、自己対戦で世代を重ねて改善する。
  1世代 = 自己対戦（現行モデル）→ スタイルごとに学習 → 現行と同じ乱数で対戦させて比較 → 再確認でも上回れば置き換え
python3 style_train.py 世代数 [出力json]"""
import sys, os, json, random, time, multiprocessing as mp
import numpy as np
STYLE = {"aggro2": "aggro", "default": "mid", "mf": "mid", "trade": "mid", "g_def": "control", "g_def_kd": "control", "trade_kd": "control"}
DECKS = {  # スタイル: [(デッキ, AIの性格)]
    "aggro": [("gp_v9r", "aggro2"), ("d10_nu_tomaru46", "aggro2"), ("bp_fast_sb_1211", "aggro2"), ("d10_gp_seya", "aggro2"), ("d10_rp_mao", "aggro2")],
    "mid": [("d10_sf_nora", "default"), ("n30_sf_ikeda", "default"), ("d10_mf_102", "mf"), ("n30_mf_ebikatsu", "mf"), ("d10_br_hyosetsu", "default")],
    "control": [("g2_zz_bonkura", "g_def_kd"), ("g2_zz_yunyun", "trade_kd"), ("t_rw_control_gencon", "g_def_kd"), ("t_sf_control_melbourne", "g_def_kd")],
}
FIELD = dict(json.load(open("field_dec.json")), g2_zz_bonkura=4, g2_zz_yunyun=4)
_cur = {"v": None}
def init():
    global sim, engine, make_ai, ai_learn
    import sim, engine, ai_search, ai_learn
    from ai import make_ai
    sim._init(["data/cards_gcg.json"])
def expand(models):   # スタイル別 → 性格別
    return {b: models[s] for b, s in STYLE.items() if models.get(s)}
def setm(models, cand):
    key = json.dumps([models, cand], sort_keys=True)
    if _cur["v"] != key:
        ai_learn.set_models(expand(models), False); ai_learn.set_models(expand(cand), True); _cur["v"] = key
def oai(o):
    sim.load_deck(f"decks/{o}.txt"); a = sim.DECK_AI.get(o, "default")
    b = a[:-2] if a.endswith("_s") else a
    return (b if b in STYLE else "default")
def deck(d): return [sim._POOL[x] for x in sim.expand(dict(sim.load_deck(f"decks/{d}.txt")[1]))]
def play(j):
    """kind=sp: 記録つき自己対戦 / kind=ev: 勝敗だけ。suf は自分側AIの接尾辞（L=現行, C=候補, s=初期）"""
    kind, d, base, suf, o, seed, models, cand, osuf = j
    setm(models, cand)
    ob = oai(o); ais = [make_ai(f"{base}_{suf}"), make_ai(f"{ob}_{osuf}")]
    g = engine.Game(deck(d), deck(o), ais[0], ais[1], seed=seed, first=seed % 2)
    if kind == "ev":
        g.run(); return (d, o, 1 if g.winner == 0 else 0)
    g.setup(); rec = []
    while g.winner is None and g.turn < g.cfg["max_turns"]:
        g.turn += 1; p = g.players[g.active]; g.start_phase(p)
        if g.winner is None: ais[p.idx].main_phase(g, p)
        if g.winner is None:
            g.end_phase(p)
            if g.winner is None:
                a = ais[p.idx]; rec.append((p.idx, ai_learn.feats(g, p.idx, a.hand_eval(g, p.idx))))
        g.active = 1 - g.active
    if g.winner is None: return None
    st = [STYLE[base], STYLE[ob]]
    return [(st[w], x, 1 if w == g.winner else 0) for w, x in rec]
def train(X, Y, W, alpha):
    X = np.array(X); Y = np.array(Y, float); W = np.array(W, float); W = W / W.sum()
    mu = (X * W[:, None]).sum(0); sd = np.maximum(np.sqrt((((X - mu) ** 2) * W[:, None]).sum(0)), 0.2)
    Z = np.clip((X - mu) / sd, -4, 4); w = np.zeros(X.shape[1]); b = 0.0
    for _ in range(300):
        e = (1 / (1 + np.exp(-(Z @ w + b))) - Y) * W; w -= 0.3 * (Z.T @ e + 0.02 * w); b -= 0.3 * e.sum()
    return {"mu": [round(float(v), 4) for v in mu], "sd": [round(float(v), 4) for v in sd], "w": [round(float(v), 4) for v in w], "b": round(float(b), 4), "clip": 4, "alpha": alpha}
def wr(res, style):
    """スタイルのデッキ平均の、環境での多さで加重した勝率"""
    tot = 0
    for d, _ in DECKS[style]:
        s = sum(FIELD[o] * np.mean([w for dd, oo, w in res if dd == d and oo == o]) for o in FIELD)
        tot += s / sum(FIELD.values())
    return tot / len(DECKS[style])
def evaluate(ex, style, suf, models, cand, n, seed, osuf="L"):
    jobs = [("ev", d, b, suf, o, seed + i, models, cand, osuf) for d, b in DECKS[style] for o in FIELD for i in range(n)]
    return wr(list(ex.imap_unordered(play, jobs, chunksize=8)), style)
if __name__ == "__main__":
    gens = int(sys.argv[1]); out = sys.argv[2] if len(sys.argv) > 2 else "data/style_models.json"
    log = open("/tmp/style_train.log", "a"); P = lambda *a: print(*a, file=log, flush=True)
    init(); rng = random.Random(11)
    st = json.load(open(out)) if os.path.exists(out) else {"models": {}, "gen": 0, "hist": []}
    models = st["models"]; data = {s: [] for s in DECKS}   # スタイル → [(世代, X, Y)]
    allo = list(FIELD) ; ow = [FIELD[o] for o in allo]
    with mp.Pool(2, initializer=init) as ex:
        for _ in range(gens):
            st["gen"] += 1; G = st["gen"]; t0 = time.time(); seed = 1000000 * G
            jobs = []
            for s in DECKS:
                for k in range(500):
                    d, b = rng.choice(DECKS[s]); jobs.append(("sp", d, b, "L", rng.choices(allo, ow)[0], seed + len(jobs), models, {}, "L"))
            new = {s: ([], []) for s in DECKS}
            for r in ex.imap_unordered(play, jobs, chunksize=8):
                for s, x, y in (r or []): new[s][0].append(x); new[s][1].append(y)
            for s in DECKS: data[s].append((G, new[s][0], new[s][1])); data[s] = data[s][-4:]
            P(f"第{G}世代 自己対戦 {len(jobs)}試合 局面数 " + " ".join(f"{s}:{len(new[s][1])}" for s in DECKS) + f" ({time.time()-t0:.0f}s)")
            for s in DECKS:
                X, Y, W = [], [], []
                for s2 in DECKS:
                    for g_, x, y in data[s2]:
                        X += x; Y += y; W += [(1.0 if s2 == s else 0.25) * (0.6 ** (G - g_))] * len(y)   # 自スタイル重視・新しい世代重視
                best = None; s1 = seed + 500000
                base = evaluate(ex, s, "L", models, {}, 5, s1)
                for alpha in (1.0, 0.5):
                    c = dict(models); c[s] = train(X, Y, W, alpha)
                    v = evaluate(ex, s, "C", models, c, 5, s1)
                    if best is None or v > best[0]: best = (v, c[s], alpha)
                rec = {"gen": G, "style": s, "base": round(base, 4), "cand": round(best[0], 4), "alpha": best[2], "adopted": False}
                if best[0] >= base + 0.015:
                    s2_ = seed + 700000; c = dict(models); c[s] = best[1]
                    b2 = evaluate(ex, s, "L", models, {}, 8, s2_); c2 = evaluate(ex, s, "C", models, c, 8, s2_)
                    rec.update(base2=round(b2, 4), cand2=round(c2, 4))
                    if c2 > b2 + 0.005:
                        models = c; rec["adopted"] = True
                P(json.dumps(rec, ensure_ascii=False)); st["hist"].append(rec)
            st["models"] = models; json.dump(st, open(out, "w"))
            P(f"第{G}世代 完了 ({time.time()-t0:.0f}s)")
    P("終了")
