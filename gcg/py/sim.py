"""GCG シミュレータ CLI.

  python sim.py match   decks/barbatos_sf.txt decks/other.txt -n 2000
  python sim.py analyze decks/a.json --vs decks/b.json decks/c.json -n 2000
  python sim.py optimize decks/a.json --vs decks/b.json decks/c.json --iters 300 -n 200
  python sim.py log     decks/a.json decks/b.json --seed 3
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import random
import re
import time
from collections import Counter

from ai import HeuristicAI, make_ai
from engine import DEFAULT_CFG, Game, load_pool as _load_one


_HAS_TEXT: set = set()   # 効果テキストがあるカードID（「効果なし」の判定用）


def load_pool(paths):
    pool = {}
    for p in ([paths] if isinstance(paths, str) else paths):
        pool.update(_load_one(p))
        try:
            with open(p, encoding="utf-8") as f:
                for c in json.load(f)["cards"]:
                    if (c.get("text") or "-").strip() not in ("", "-"):
                        _HAS_TEXT.add(c["id"])
        except (OSError, KeyError, ValueError):
            pass
    return pool


# ------------------------------------------------------------ 禁止・制限（大会用レギュレーション）
_HERE = os.path.dirname(os.path.abspath(__file__))
BANLIST_PATH = next((q for q in (os.path.join(_HERE, "data", "banlist.json"), os.path.join(_HERE, "..", "data", "banlist.json"))
                     if os.path.exists(q)), os.path.join(_HERE, "data", "banlist.json"))
USE_BANLIST = True
_BANLIST = None


def banlist():
    global _BANLIST
    if _BANLIST is None:
        # 見つからないまま「制限なし」で動くと違反デッキを作ってしまうので、読めなければ止める
        with open(BANLIST_PATH, encoding="utf-8") as f:
            _BANLIST = json.load(f)
        if not _BANLIST.get("restricted") and not _BANLIST.get("banned"):
            raise ValueError("禁止・制限リストが空です")
    return _BANLIST


def is_vanilla_group(c, bl=None):
    """公式禁止ペア「Lv.2・コスト1・AP2・HP2・効果なしのユニット」に該当するか。"""
    vg = (bl or banlist()).get("vanilla_group")
    if not vg or c.type != "unit":
        return False
    if (c.level, c.cost, c.ap, c.hp) != (vg["level"], vg["cost"], vg["ap"], vg["hp"]):
        return False
    return (c.id in vg.get("listed", []) or
            (not c.effects and not [k for k in c.keywords if k != "token"] and c.id not in _HAS_TEXT))


def banlist_errors(counts, pool):
    bl = banlist()
    if not bl:
        return []
    errs = []
    for cid in bl.get("banned", []):
        if counts.get(cid):
            errs.append(f"禁止カード {cid} {pool[cid].name if cid in pool else ''}")
    for cid, lim in bl.get("restricted", {}).items():
        if counts.get(cid, 0) > lim:
            errs.append(f"制限カード {cid} は{lim}枚まで（{counts[cid]}枚）")
    for a, b in bl.get("banned_pairs", []):
        if counts.get(a) and counts.get(b):
            errs.append(f"禁止ペア {a} {pool[a].name if a in pool else ''} ＋ {b} {pool[b].name if b in pool else ''}")
    grp = sorted(cid for cid in counts if counts[cid] and cid in pool and is_vanilla_group(pool[cid], bl))
    if len(grp) >= 2:
        errs.append("禁止ペア（Lv2・コスト1・AP2・HP2・効果なし）を2種以上: " +
                    ", ".join(f"{cid} {pool[cid].name}" for cid in grp))
    return errs

POOL_PATHS = ["data/cards_gcg.json"]
_POOL = None


# ------------------------------------------------------------ デッキ入出力
DECK_LINE = re.compile(r"^\s*(\d+)\s*[xX]?\s+([A-Za-z0-9]+-[A-Za-z0-9]+)\b\s*(.*)$")


def parse_decklist(text):
    """『4 ST05-004 Graze Custom』形式（1行1種、#以降はコメント）を読む。"""
    counts, names = {}, {}
    for ln, line in enumerate(text.splitlines(), 1):
        line = line.split("#")[0].strip()
        if not line:
            continue
        m = DECK_LINE.match(line)
        if not m:
            raise ValueError(f"{ln}行目を解釈できません: {line!r}")
        n, cid, name = int(m.group(1)), m.group(2).upper(), m.group(3).strip()
        counts[cid] = counts.get(cid, 0) + n
        names[cid] = name
    return counts, names


DECK_AI: dict = {}   # デッキ名 -> AIの性格（デッキファイルの「# ai: aggro」行で指定）
DECK_LABEL: dict = {}  # デッキ名 -> 表示名（「# label: 青紫ストフリ」行、なければ先頭コメント）
AI_OVERRIDE: dict = {}


def load_deck(path):
    name = os.path.splitext(os.path.basename(path))[0]
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"^#\s*ai:\s*(\w+)", text, re.M)
    DECK_AI[name] = AI_OVERRIDE.get(name) or (m.group(1) if m else "default")
    lm = re.search(r"^#\s*label:\s*(.+)$", text, re.M)
    if lm:
        DECK_LABEL[name] = lm.group(1).strip()
    else:
        first = next((l[1:].strip() for l in text.splitlines() if l.startswith("#") and not re.match(r"#\s*(ai|label):", l)), "")
        DECK_LABEL[name] = re.split(r"[（(]", first)[0].strip()[:20] or name
    if path.endswith(".json"):
        d = json.loads(text)
        return d.get("name", name), dict(d["cards"])
    return name, parse_decklist(text)[0]


def save_deck(path, name, counts, meta=None, pool=None):
    if path.endswith(".json"):
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"name": name, "cards": dict(sorted(counts.items())), **(meta or {})},
                      f, ensure_ascii=False, indent=1)
        return
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# label: {name}\n")
        for k, v in (meta or {}).items():
            f.write(f"# {k}: {v}\n")
        for cid, n in sorted(counts.items(), key=lambda kv: (pool[kv[0]].type, pool[kv[0]].level) if pool else kv[0]):
            f.write(f"{n} {cid} {pool[cid].name if pool else ''}\n")


def deck_colors(counts, pool):
    return {pool[c].color for c in counts}


def validate(counts, pool, cfg=DEFAULT_CFG):
    errs = []
    if sum(counts.values()) != cfg["deck_size"]:
        errs.append(f"枚数 {sum(counts.values())} != {cfg['deck_size']}")
    for c, n in counts.items():
        if c not in pool:
            errs.append(f"未知のカード {c}")
        elif n > cfg["max_copies"]:
            errs.append(f"{c} が {n} 枚")
    cols = {pool[c].color for c in counts if c in pool}
    if len(cols) > cfg["max_colors"]:
        errs.append(f"色数 {len(cols)}: {cols}")
    if USE_BANLIST:
        errs += banlist_errors(counts, pool)
    return errs


def expand(counts):
    return [cid for cid, n in sorted(counts.items()) for _ in range(n)]


# ------------------------------------------------------------ 並列対戦
def _init(pool_paths):
    global _POOL
    _POOL = load_pool(pool_paths)


def _play(args):
    ids0, ids1, seed, first, prof0, prof1 = args
    g = Game([_POOL[i] for i in ids0], [_POOL[i] for i in ids1],
             make_ai(prof0), make_ai(prof1), seed=seed, first=first)
    w = g.run()
    return w, g.turn, first, tuple(g.players[0].seen), tuple(g.players[0].played)


def run_matches(pool_exec, counts, opp_counts, n, seed_base, prof_a="default", prof_b="default"):
    """counts 側を P0 として n 戦。先攻後攻は交互。同一 seed 集合を使えば比較がブレにくい(共通乱数法)。"""
    a, b = expand(counts), expand(opp_counts)
    jobs = [(a, b, seed_base + k, k % 2, prof_a, prof_b) for k in range(n)]
    return pool_exec.map(_play, jobs, chunksize=max(1, n // (os.cpu_count() or 1) // 4))


def summarize(results):
    w = sum(1 for r in results if r[0] == 0)
    l = sum(1 for r in results if r[0] == 1)
    d = len(results) - w - l
    return w, l, d


def wilson(w, n, z=1.96):
    if n == 0:
        return 0, 0
    p = w / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return c - h, c + h


def score(results):
    """引き分けは0.5勝扱い。"""
    w, l, d = summarize(results)
    return (w + 0.5 * d) / max(1, len(results))


WEIGHTS: dict = {}


def evaluate(pool_exec, counts, gauntlet, n, seed_base, my_prof=None):
    """相手ごとの勝率を、WEIGHTS（環境使用率など）で重み付け平均する。未指定は均等。"""
    allr, per = [], {}
    for i, (name, oc) in enumerate(gauntlet):
        r = run_matches(pool_exec, counts, oc, n, seed_base + i * 1_000_003,
                        my_prof or "default", DECK_AI.get(name, "default"))
        per[name] = score(r)
        allr.extend(r)
    ws = {k: WEIGHTS.get(k, 1.0) for k in per}
    total = sum(per[k] * ws[k] for k in per) / sum(ws.values())
    return total, per, allr


# ------------------------------------------------------------ コマンド
def cmd_match(args, ex, pool):
    na, a = load_deck(args.deck)
    nb, b = load_deck(args.opp)
    t = time.time()
    r = run_matches(ex, a, b, args.n, args.seed, DECK_AI[na], DECK_AI[nb])
    w, l, d = summarize(r)
    lo, hi = wilson(w, len(r))
    fw = sum(1 for x in r if x[2] == 0 and x[0] == 0) / max(1, sum(1 for x in r if x[2] == 0))
    sw = sum(1 for x in r if x[2] == 1 and x[0] == 0) / max(1, sum(1 for x in r if x[2] == 1))
    turns = sum(x[1] for x in r) / len(r)
    print(f"{na} vs {nb}: {w}勝 {l}敗 {d}分  勝率 {w/len(r):.1%} (95%CI {lo:.1%}-{hi:.1%})")
    print(f"  先攻時 {fw:.1%} / 後攻時 {sw:.1%}  平均ターン {turns:.1f}  [{time.time()-t:.1f}s]")


def cmd_analyze(args, ex, pool):
    name, a = load_deck(args.deck)
    myp = DECK_AI[name]
    gauntlet = [load_deck(p) for p in args.vs]
    total, per, r = evaluate(ex, a, gauntlet, args.n, args.seed, myp)
    print(f"{name}: 総合 {total:.1%}  " + "  ".join(f"vs {k} {v:.1%}" for k, v in per.items()))
    # カード別: 手札に来た試合の勝率 / 来なかった試合の勝率 (GIH/GNS 的指標)
    print(f"\n{'card':<10}{'name':<14}{'枚':>3}{'引いた時':>9}{'引かず':>8}{'差':>7}{'使用率':>8}")
    rows = []
    for cid, cnt in a.items():
        seen = [x for x in r if cid in x[3]]
        nots = [x for x in r if cid not in x[3]]
        played = sum(1 for x in seen if cid in x[4])
        s1, s0 = score(seen) if seen else float("nan"), score(nots) if nots else float("nan")
        rows.append((s1 - s0 if seen and nots else 0, cid, cnt, s1, s0, played / max(1, len(seen))))
    for diff, cid, cnt, s1, s0, pr in sorted(rows, reverse=True):
        print(f"{cid:<10}{pool[cid].name:<14}{cnt:>3}{s1:>9.1%}{s0:>8.1%}{diff:>+7.1%}{pr:>8.0%}")
    print("\n※『引いた時』はそのカードが手札に来た試合の勝率。長期戦ほど多く引くため相関≠因果に注意。")


def mutate(counts, pool, rng, colors, cfg=DEFAULT_CFG, swaps=1):
    c = dict(counts)
    for _ in range(swaps):
        rem = rng.choice([k for k, v in c.items() if v > 0])
        c[rem] -= 1
        if c[rem] == 0:
            del c[rem]
        adds = [cid for cid, cd in pool.items()
                if cd.color in colors and c.get(cid, 0) < cfg["max_copies"] and cid != rem]
        add = rng.choice(adds)
        c[add] = c.get(add, 0) + 1
    return c


def diff_str(a, b):
    out = []
    for k in sorted(set(a) | set(b)):
        d = b.get(k, 0) - a.get(k, 0)
        if d:
            out.append(f"{'+' if d > 0 else ''}{d} {k}")
    return ", ".join(out)


def cmd_optimize(args, ex, pool):
    name, start = load_deck(args.deck)
    myp = DECK_AI[name]
    errs = validate(start, pool)
    if errs:
        raise SystemExit("デッキ不正: " + "; ".join(errs))
    gauntlet = [load_deck(p) for p in args.vs]
    colors = set(args.colors.split(",")) if args.colors else deck_colors(start, pool)
    rng = random.Random(args.seed)
    seed_base = args.seed * 7919

    cur = start
    cur_s, _, _ = evaluate(ex, cur, gauntlet, args.n, seed_base, myp)
    best, best_s = cur, cur_s
    print(f"開始 {name}: {cur_s:.1%} (色 {sorted(colors)}, {args.n}戦×{len(gauntlet)}相手/評価)")
    t0 = time.time()
    for it in range(1, args.iters + 1):
        # 同じ seed 集合に過学習しないよう定期的に seed を入れ替え、現デッキも再評価
        if it % args.reseed == 0:
            seed_base = rng.randrange(10**9)
            cur_s, _, _ = evaluate(ex, cur, gauntlet, args.n, seed_base, myp)
            best_s, _, _ = evaluate(ex, best, gauntlet, args.n, seed_base, myp)
        temp = args.t0 * (1 - it / args.iters)
        cand = mutate(cur, pool, rng, colors, swaps=1 if rng.random() < 0.7 else 2)
        s, _, _ = evaluate(ex, cand, gauntlet, args.n, seed_base, myp)
        delta = s - cur_s
        if delta > 0 and args.confirm:
            # 二段階確認: 独立シードで両者を再評価し、合算でも上回るときだけ採用（ノイズへの過学習を防ぐ）
            sb = rng.randrange(10**9)
            s2, _, _ = evaluate(ex, cand, gauntlet, args.n, sb, myp)
            c2, _, _ = evaluate(ex, cur, gauntlet, args.n, sb, myp)
            if (s + s2) / 2 - (cur_s + c2) / 2 <= args.margin:
                continue
            s = (s + s2) / 2
            cur_s = (cur_s + c2) / 2
            delta = s - cur_s
        if delta > 0 or (temp > 0 and rng.random() < math.exp(delta / temp)):
            print(f"[{it:4d}] {cur_s:.1%} -> {s:.1%}  {diff_str(cur, cand)}", flush=True)
            cur, cur_s = cand, s
            if args.confirm or s > best_s:
                best, best_s = cand, s
    print(f"\n探索終了 [{time.time()-t0:.0f}s]。新しい seed で検証中 ({args.verify}戦×{len(gauntlet)}) ...")
    vseed = rng.randrange(10**9)
    s0, per0, r0 = evaluate(ex, start, gauntlet, args.verify, vseed, myp)
    s1, per1, r1 = evaluate(ex, best, gauntlet, args.verify, vseed, myp)
    for label, s, per, r in (("開始", s0, per0, r0), ("最良", s1, per1, r1)):
        w, l, d = summarize(r)
        lo, hi = wilson(w + d / 2, len(r))
        print(f"  {label}: {s:.1%} (95%CI {lo:.1%}-{hi:.1%})  " + "  ".join(f"vs {k} {v:.1%}" for k, v in per.items()))
    print(f"  変更点: {diff_str(start, best) or 'なし'}")
    ext = os.path.splitext(args.deck)[1] or ".txt"
    out = args.out or os.path.join(os.path.dirname(args.deck) or ".", f"{name}_opt{ext}")
    save_deck(out, os.path.splitext(os.path.basename(out))[0], best, {"verified_score": round(s1, 4), "baseline_score": round(s0, 4)}, pool)
    print(f"  保存: {out}")


# ------------------------------------------------------------ スマート最適化（相性を判別して調整）
def batch_eval(pool_exec, decks, gauntlet, n, seed_base, my_prof="default"):
    """複数デッキ × 仮想敵を1回の並列実行でまとめて評価する（共通乱数: 全デッキ同じ seed 集合）。
    戻り値: [ {相手名: 試合結果リスト} ]"""
    jobs, index = [], []
    exp_opp = [(on, expand(oc), DECK_AI.get(on, "default")) for on, oc in gauntlet]
    for di, d in enumerate(decks):
        a = expand(d)
        for oi, (on, b, op) in enumerate(exp_opp):
            for k in range(n):
                jobs.append((a, b, seed_base + oi * 1_000_003 + k, k % 2, my_prof, op))
                index.append((di, on))
    res = pool_exec.map(_play, jobs, chunksize=max(1, len(jobs) // ((os.cpu_count() or 1) * 8)))
    out = [{on: [] for on, _ in gauntlet} for _ in decks]
    for (di, on), r in zip(index, res):
        out[di][on].append(r)
    return out


FOCUS_TH = 0.5


def _focus_weights(per, base_w, focus):
    """苦手な相手ほど重くする: w = 使用率 × (1 + focus × 4 × max(0, 基準 - 勝率))。基準の既定は50%。"""
    return {on: base_w[on] * (1 + focus * 4 * max(0.0, FOCUS_TH - wr)) for on, wr in per.items()}


def _wavg(per, w):
    return sum(per[k] * w[k] for k in per) / sum(w[k] for k in per)


def _label(wr):
    return "有利" if wr >= 0.55 else ("不利" if wr <= 0.45 else "互角")


def cmd_tune(args, ex, pool):
    name, start = load_deck(args.deck)
    myp = DECK_AI[name]
    gauntlet = [load_deck(p) for p in args.vs]
    colors = set(args.colors.split(",")) if args.colors else deck_colors(start, pool)
    base_w = {on: WEIGHTS.get(on, 1.0) for on, _ in gauntlet}
    args.schedule = [tuple(int(x) for x in st.split(":")) for st in args.schedule.split(",")]
    global FOCUS_TH
    FOCUS_TH = args.focus_th
    rng = random.Random(args.seed)
    # 候補カード: 同じ色・効果を変換しきれたもの（手作業カードは常に可）
    with open(args.pool[0], encoding="utf-8") as f:
        raw = {c["id"]: c for c in json.load(f)["cards"]}
    def usable(cid):
        r = raw.get(cid, {})
        return args.allow_partial or not r.get("auto") or not (r.get("unparsed") or r.get("approx"))
    cand_ids = sorted(cid for cid, c in pool.items() if c.color in colors and c.type in ("unit", "pilot", "command", "base")
                      and not cid.startswith("TOKEN") and usable(cid))
    print(f"スマート最適化 {name}  色 {sorted(colors)}  候補カード {len(cand_ids)} 種  仮想敵 {len(gauntlet)}")
    cur = dict(start)
    history = []
    for rnd in range(1, args.rounds + 1):
        t0 = time.time()
        sb = rng.randrange(10**9)
        res = batch_eval(ex, [cur], gauntlet, args.n * 2, sb, myp)[0]   # 相性判定はやや多めの試合数で
        per = {on: score(r) for on, r in res.items()}
        w = _focus_weights(per, base_w, args.focus)
        obj = _wavg(per, w)
        print(f"\n=== ラウンド {rnd}  現在: 使用率加重 {_wavg(per, base_w):.1%} / 重点評価 {obj:.1%}")
        for on, wr in sorted(per.items(), key=lambda kv: kv[1]):
            print(f"  vs {on:<24} {wr:6.1%}  [{_label(wr)}]  重み {base_w[on]:.1f} → {w[on]:.1f}")
        # --- カード別の貢献度（相手別の 引いた時 − 引かなかった時 を重点重みで平均）
        impact, detail = {}, {}
        for cid in cur:
            tot, ws, det = 0.0, 0.0, {}
            for on, r in res.items():
                seen = [x for x in r if cid in x[3]]
                nots = [x for x in r if cid not in x[3]]
                if len(seen) >= 5 and len(nots) >= 5:
                    d = score(seen) - score(nots)
                    det[on] = d
                    tot += d * w[on]
                    ws += w[on]
            impact[cid] = tot / ws if ws else 0.0
            detail[cid] = det
        worst = sorted(cur, key=lambda c: impact[c])[:args.remove_k]
        print("  貢献の低いカード（参考）: " + ", ".join(f"{pool[c].name}({impact[c]:+.1%})" for c in worst))

        def swap(d0, rm, ad, k):
            if rm == ad or d0.get(rm, 0) < k or d0.get(ad, 0) + k > 4:
                return None
            d = dict(d0)
            d[rm] -= k
            if d[rm] == 0:
                del d[rm]
            d[ad] = d.get(ad, 0) + k
            return None if validate(d, pool) else d

        def halving(moves, seed):
            """逐次半減: 少試合で全候補 → 上位だけ試合数を増やして再評価。戻り値 [(gain, key, per_diff)]"""
            alive = moves
            ranked = []
            for games, keep in args.schedule:
                rr = batch_eval(ex, [cur] + [d for _, d in alive], gauntlet, games, seed + games, myp)
                b = {on: score(r) for on, r in rr[0].items()}
                ranked = sorted(((_wavg({on: score(r) for on, r in x.items()}, w) - _wavg(b, w), key,
                                  {on: score(r) - b[on] for on, r in x.items()})
                                 for (key, _), x in zip(alive, rr[1:])), key=lambda t: -t[0])
                keys = {k for _, k, _ in ranked[:keep]}
                alive = [(k, d) for k, d in alive if k in keys]
            return ranked[:len(alive)]

        # (1) 入れる候補: 最も貢献の低いカードを外し、候補を2枚（1枚しか入らなければ1枚）入れる
        rm0 = worst[0]
        k0 = 2 if cur[rm0] >= 2 else 1
        add_moves = []
        for cid in cand_ids:
            d = swap(cur, rm0, cid, k0) or swap(cur, rm0, cid, 1)
            if d:
                add_moves.append((cid, d))
        adds = halving(add_moves, sb + 101)
        print(f"  入れる候補 {len(add_moves)} 種を段階評価 → " + ", ".join(
            f"{pool[c].name}({g:+.1%})" for g, c, _ in adds[:4]))
        best_add = adds[0][1]
        # (2) 外す候補: デッキ内の各カードを外して best_add を入れる
        rm_moves = []
        for cid in cur:
            d = swap(cur, cid, best_add, 2) or swap(cur, cid, best_add, 1)
            if d:
                rm_moves.append((cid, d))
        rms = halving(rm_moves, sb + 202)
        print(f"  外す候補 {len(rm_moves)} 種を段階評価 → " + ", ".join(
            f"{pool[c].name}({g:+.1%})" for g, c, _ in rms[:4]))
        # (3) 上位の組み合わせ（1枚/2枚）を本評価
        moves = []
        for _, rm, _ in rms[:2]:
            for _, ad, _ in adds[:2]:
                for k in (1, 2):
                    d = swap(cur, rm, ad, k)
                    if d:
                        moves.append(((rm, ad, k), d))
        if not moves:
            print("  試す入れ替えがありません。終了します。")
            break
        sb2 = rng.randrange(10**9)
        mres = batch_eval(ex, [cur] + [d for _, d in moves], gauntlet, args.n, sb2, myp)
        cur_per2 = {on: score(r) for on, r in mres[0].items()}
        scored = sorted(((_wavg({on: score(r) for on, r in rr.items()}, w), i) for i, rr in enumerate(mres[1:])),
                        reverse=True)
        best_s, bi = scored[0]
        (rm, ad, k), bd = moves[bi]
        gain1 = best_s - _wavg(cur_per2, w)
        # --- 二段階確認（独立 seed で再評価）
        sb3 = rng.randrange(10**9)
        cres = batch_eval(ex, [cur, bd], gauntlet, args.n * 2, sb3, myp)
        p_cur = {on: score(r) for on, r in cres[0].items()}
        p_new = {on: score(r) for on, r in cres[1].items()}
        gain2 = _wavg(p_new, w) - _wavg(p_cur, w)
        print(f"  最良の入れ替え: -{k} {pool[rm].name} / +{k} {pool[ad].name}  "
              f"本評価 {gain1:+.1%}, 確認 {gain2:+.1%}  [{time.time()-t0:.0f}s]")
        if gain1 > 0 and gain2 > args.margin and (gain1 + gain2) / 2 > args.margin:
            fixes = [on for on in per if per[on] <= 0.45 and p_new[on] > p_cur[on]]
            reason = (f"貢献度 {impact[rm]:+.1%}（" + ", ".join(f"対{on} {v:+.0%}" for on, v in sorted(
                detail[rm].items(), key=lambda kv: kv[1])[:2]) + "）のカードを、"
                + ("不利な " + "・".join(fixes) + " への勝率が上がる" if fixes else "総合で勝率が上がる") + "カードへ")
            history.append((rnd, rm, ad, k, gain2, reason, {on: p_new[on] - p_cur[on] for on in per}))
            cur = bd
            print("  → 採用: " + reason)
            print("     相手別の変化: " + "  ".join(f"{on} {p_new[on]-p_cur[on]:+.1%}" for on in per))
        else:
            print("  → 確認で改善が見られないため不採用。")
            if rnd >= 2 and all(h[0] != rnd - 1 for h in history):
                print("  2ラウンド続けて改善がないため終了します。")
                break
    # --- 最終検証
    print(f"\n最終検証（新しい seed、{args.verify}戦×{len(gauntlet)}相手）...")
    vs = rng.randrange(10**9)
    vr = batch_eval(ex, [start, cur], gauntlet, args.verify, vs, myp)
    p0 = {on: score(r) for on, r in vr[0].items()}
    p1 = {on: score(r) for on, r in vr[1].items()}
    print(f"{'相手':<26}{'開始':>8}{'調整後':>9}{'差':>8}   判定")
    for on, _ in gauntlet:
        print(f"  {on:<24}{p0[on]:>8.1%}{p1[on]:>9.1%}{p1[on]-p0[on]:>+8.1%}   {_label(p0[on])} → {_label(p1[on])}")
    print(f"  {'使用率加重平均':<18}{_wavg(p0, base_w):>8.1%}{_wavg(p1, base_w):>9.1%}{_wavg(p1, base_w)-_wavg(p0, base_w):>+8.1%}")
    print("\n採用した変更:")
    for rnd, rm, ad, k, g, reason, _ in history:
        print(f"  R{rnd}: -{k} {pool[rm].name} / +{k} {pool[ad].name}  ({g:+.1%})  {reason}")
    if not history:
        print("  なし")
    print(f"  合計: {diff_str(start, cur) or 'なし'}")
    err = 1.96 * math.sqrt(0.5 / (args.verify * len(gauntlet)))
    diff = _wavg(p1, base_w) - _wavg(p0, base_w)
    print(f"  （誤差の目安 ±{err:.1%}。" + ("誤差の範囲内の差です）" if abs(diff) < err else "誤差を超える差です）"))
    final = cur
    if history and diff <= 0:
        print("\n※最終検証で改善を確認できませんでした（探索中の改善はノイズだった可能性）。元のデッキのまま保存します。")
        final = start
    ext = os.path.splitext(args.deck)[1] or ".txt"
    out = args.out or os.path.join(os.path.dirname(args.deck) or ".", f"{name}_tuned{ext}")
    save_deck(out, DECK_LABEL.get(name, name) + "（調整）", final,
              {"ai": myp, "verified_score": round(_wavg(p1, base_w), 4), "baseline_score": round(_wavg(p0, base_w), 4)},
              pool)
    print(f"  保存: {out}")


def cmd_table(args, ex, pool):
    """総当たり相性表（行=自分, 列=相手の勝率）。"""
    decks = [load_deck(p) for p in args.decks]
    print("AI: " + ", ".join(f"{n}={DECK_AI[n]}" for n, _ in decks))
    names = [n for n, _ in decks]
    w = max(len(n) for n in names) + 2
    print(" " * w + "".join(f"{n[:12]:>14}" for n in names) + f"{'平均':>8}")
    M, F, T = [], [], []
    for i, (na, a) in enumerate(decks):
        row, vals = [], []
        M.append([]); F.append([]); T.append([])
        for j, (nb, b) in enumerate(decks):
            r = run_matches(ex, a, b, args.n, args.seed + 1009 * i + 17 * j, DECK_AI[na], DECK_AI[nb])
            s_ = score(r)
            M[i].append(s_)
            F[i].append((score([x for x in r if x[2] == 0]), score([x for x in r if x[2] == 1])))
            T[i].append(sum(x[1] for x in r) / len(r))
            row.append(f"{s_:>14.1%}")
            if i != j:
                vals.append(s_)
        print(f"{na:<{w}}" + "".join(row) + f"{sum(vals)/len(vals):>8.1%}", flush=True)
    lo, hi = wilson(args.n // 2, args.n)
    print(f"\n※各セル {args.n} 戦（先後交互）。50%付近の95%信頼区間は ±{(hi-lo)/2:.1%} 程度。")
    if args.json or args.pdf:
        data = {"names": [[n, DECK_LABEL.get(n, n)] for n in names], "N": args.n, "M": M, "F": F, "T": T,
                "AI": [DECK_AI[n] for n in names], "weights": WEIGHTS or None}
        jpath = args.json or os.path.splitext(args.pdf)[0] + ".json"
        with open(jpath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        print(f"保存: {jpath}")
        if args.pdf:
            try:
                from make_report import main as build_pdf
                build_pdf(jpath, args.pdf)
                print(f"PDF保存: {args.pdf}")
            except ImportError as e:
                print(f"PDFを作れません（reportlab 未インストール?）: {e}")


def cmd_log(args, ex, pool):
    na, a = load_deck(args.deck)
    nb, b = load_deck(args.opp)
    g = Game([pool[i] for i in expand(a)], [pool[i] for i in expand(b)],
             make_ai(DECK_AI[na]), make_ai(DECK_AI[nb]), seed=args.seed, first=args.first, verbose=True)
    w = g.run()
    print("\n".join(g.logs))
    print(f"勝者: P{w}" if w is not None else "引き分け")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", nargs="+", default=POOL_PATHS, help="カードデータJSON(複数可)")
    ap.add_argument("--procs", type=int, default=os.cpu_count())
    ap.add_argument("--no-banlist", action="store_true", help="禁止・制限リストを適用しない（フリー対戦用）")
    ap.add_argument("--ai", nargs="*", default=[], help="AIの性格を上書き 例: green_purple_zeon=aggro barbatos_sf=control")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("match"); m.add_argument("deck"); m.add_argument("opp")
    m.add_argument("-n", type=int, default=1000); m.add_argument("--seed", type=int, default=1)
    a = sub.add_parser("analyze"); a.add_argument("deck"); a.add_argument("--vs", nargs="+", required=True)
    a.add_argument("-n", type=int, default=1000); a.add_argument("--seed", type=int, default=1)
    o = sub.add_parser("optimize"); o.add_argument("deck"); o.add_argument("--vs", nargs="+", required=True)
    o.add_argument("-n", type=int, default=200, help="1評価あたり・相手1デッキあたりの試合数")
    o.add_argument("--iters", type=int, default=200)
    o.add_argument("--verify", type=int, default=2000)
    o.add_argument("--reseed", type=int, default=25)
    o.add_argument("--t0", type=float, default=0.01, help="焼きなまし初期温度(勝率差の単位)")
    o.add_argument("--confirm", action="store_true", help="改善候補を独立シードで再評価してから採用")
    o.add_argument("--margin", type=float, default=0.0, help="--confirm 時の採用に必要な最小改善幅")
    o.add_argument("--colors", help="使用可能色をカンマ区切りで指定 (例 blue,red)")
    o.add_argument("--out"); o.add_argument("--seed", type=int, default=1)
    o.add_argument("--weights", nargs="*", default=[], help="相手の重み 例: barbatos_sf=20.1 red_white_mf=18.5")
    tu = sub.add_parser("tune", help="相性を判別して不利な相手を重点的に改善する最適化")
    tu.add_argument("deck"); tu.add_argument("--vs", nargs="+", required=True)
    tu.add_argument("--weights", nargs="*", default=[])
    tu.add_argument("--rounds", type=int, default=4, help="入れ替えラウンド数")
    tu.add_argument("-n", type=int, default=150, help="本評価の試合数（相手1デッキあたり）")
    tu.add_argument("--screen", type=int, default=30, help="ふるい（全候補の試し入れ）の試合数")
    tu.add_argument("--verify", type=int, default=800)
    tu.add_argument("--focus", type=float, default=1.0, help="不利な相手を重視する強さ（0=使用率のみ）")
    tu.add_argument("--focus-th", type=float, default=0.5, help="この勝率を下回る相手を重視する（既定0.5。強いデッキは0.6前後に）")
    tu.add_argument("--remove-k", type=int, default=4)
    tu.add_argument("--schedule", default="20:24,60:8,150:3",
                    help="逐次半減の段階 試合数:残す数 をカンマ区切り")
    tu.add_argument("--margin", type=float, default=0.01, help="採用に必要な最小改善幅（確認評価）")
    tu.add_argument("--colors"); tu.add_argument("--allow-partial", action="store_true",
                                                   help="効果を変換しきれていない自動カードも候補にする")
    tu.add_argument("--out"); tu.add_argument("--seed", type=int, default=1)
    tb = sub.add_parser("table"); tb.add_argument("decks", nargs="+")
    tb.add_argument("-n", type=int, default=100); tb.add_argument("--seed", type=int, default=1)
    tb.add_argument("--json"); tb.add_argument("--pdf")
    tb.add_argument("--weights", nargs="*", default=[])
    lg = sub.add_parser("log"); lg.add_argument("deck"); lg.add_argument("opp")
    lg.add_argument("--seed", type=int, default=1); lg.add_argument("--first", type=int, default=0)
    args = ap.parse_args(argv)

    global USE_BANLIST
    if args.no_banlist:
        USE_BANLIST = False
    for kv in args.ai:
        k, v = kv.split("=")
        AI_OVERRIDE[k] = v
    for kv in getattr(args, "weights", []) or []:
        k, v = kv.split("=")
        WEIGHTS[k] = float(v)
    pool = load_pool(args.pool)
    paths = [p for p in [getattr(args, "deck", None), getattr(args, "opp", None),
                         *(getattr(args, "vs", None) or []), *(getattr(args, "decks", None) or [])] if p]
    missing = [p for p in paths if not os.path.exists(p)]
    if missing:
        have = ", ".join(os.path.splitext(f)[0] for f in sorted(os.listdir("decks"))
                         if f.endswith(".txt")) if os.path.isdir("decks") else "(decks フォルダがありません)"
        raise SystemExit("デッキファイルが見つかりません:\n  " + "\n  ".join(missing)
                         + "\n（削除・改名した可能性があります）\n使えるデッキ: " + have)
    for path in paths:
        errs = validate(load_deck(path)[1], pool)
        if errs:
            raise SystemExit(f"{path}: " + "; ".join(errs))
    fn = {"match": cmd_match, "analyze": cmd_analyze, "optimize": cmd_optimize, "log": cmd_log,
          "table": cmd_table, "tune": cmd_tune}[args.cmd]
    if args.cmd == "log":
        fn(args, None, pool)
        return
    with mp.Pool(args.procs, initializer=_init, initargs=(args.pool,)) as ex:
        fn(args, ex, pool)


if __name__ == "__main__":
    mp.freeze_support()
    main()
