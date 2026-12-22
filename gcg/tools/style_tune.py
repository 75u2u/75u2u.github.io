"""スタイル別に、探索AIの判断基準（評価の重み）を少しずつ変えては対戦させ、上回った変更だけ残す。
python3 style_tune.py 回数"""
import sys, json, random, time, multiprocessing as mp
import style_train as S
KEYS = ["w_clock", "w_dur", "w_odur", "w_board", "w_hand", "w_threat"]
if __name__ == "__main__":
    rounds = int(sys.argv[1]); out = "data/style_models.json"
    log = open("/tmp/style_train.log", "a"); P = lambda *a: print(*a, file=log, flush=True)
    S.init(); rng = random.Random(23); st = json.load(open(out)); models = st["models"]
    with mp.Pool(2, initializer=S.init) as ex:
        for r in range(1, rounds + 1):
            for s in S.DECKS:
                t0 = time.time(); seed = 50000000 + 100000 * r + 1000 * list(S.DECKS).index(s)
                cur = dict(models.get(s) or {}); pm = dict(cur.get("pm") or {})
                base = S.evaluate(ex, s, "L", models, {}, 6, seed); best = None
                for _ in range(4):
                    q = dict(pm)
                    for k in rng.sample(KEYS, rng.choice([1, 2])):
                        if k == "w_threat": q[k] = round(max(0.0, q.get(k, 0.0) + rng.choice([-0.3, 0.3, 0.6])), 2)   # 元が0の重みは足し算で動かす
                        else: q[k] = round(q.get(k, 1.0) * rng.choice([0.6, 0.8, 1.25, 1.6]), 3)
                    c = dict(models); c[s] = dict(cur, pm=q)
                    v = S.evaluate(ex, s, "C", models, c, 6, seed)
                    if best is None or v > best[0]: best = (v, c, q)
                rec = {"tune": r, "style": s, "base": round(base, 4), "cand": round(best[0], 4), "pm": best[2], "adopted": False}
                if best[0] >= base + 0.015:
                    b2 = S.evaluate(ex, s, "L", models, {}, 10, seed + 500); c2 = S.evaluate(ex, s, "C", models, best[1], 10, seed + 500)
                    rec.update(base2=round(b2, 4), cand2=round(c2, 4))
                    if c2 > b2 + 0.005: models = best[1]; rec["adopted"] = True
                P(json.dumps(rec, ensure_ascii=False) + f" ({time.time()-t0:.0f}s)"); st["hist"].append(rec)
                st["models"] = models; json.dump(st, open(out, "w"))
    P("調整終了")
