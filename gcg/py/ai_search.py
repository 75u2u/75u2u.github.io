"""ターン内探索AI（ロールアウト型）。

自分のメインフェイズで「次の1手」の候補（配備・ペア・コマンド・起動・攻撃・ターン終了）を並べ、
各候補についてゲームを複製 → その手を実行 → 残りのターンを基本AIで最後までプレイ
→ 相手の次ターンの攻撃を再現 → 局面を評価、して一番良い手を選ぶ。これをターン終了まで繰り返す。

・攻撃も候補に入るので「先に攻撃してリソースを起こしてから展開」「必殺技→攻撃」などの順番を拾える。
・複製では山札をシャッフルし、相手の手札は相手の見えないカードから引き直す（未来の情報を使わない）。
・探索の仕組みは共通。評価の重み（w_*）だけデッキごとに変えられる。
"""
from __future__ import annotations

import copy
import math
import random

import ai as _ai
from ai import PROFILES, HeuristicAI, _QuietAI, make_ai
from engine import Game, Player, Unit, link_ok


class _RolloutOpp(HeuristicAI):
    """複製内の相手: ブロック・アクションは普通に判断。メインフェイズは攻撃だけ。"""
    def __init__(self):
        super().__init__(name="ro_opp")
    def mulligan(self, g, p): return False
    def main_phase(self, g, p):
        self._attack_phase(g, p)


def _sm_fuel(p: Player):
    return sum(1 for c in p.trash if c.type == "command" and "Special Move" in c.traits)


class _SearchMixin:
    search = True
    s_width = 4          # 配備などのプレイ候補数
    s_atk = 5            # 攻撃候補数
    s_samples = 2        # 1候補あたりのロールアウト回数（検証で 1 より良い）
    use_value = False    # True なら学習した評価関数を使う
    s_opp_dur = -1       # 自分の耐久がこの値以下なら、相手の次ターンの攻撃まで読む
    s_opp_turn = False   # 相手の次ターンの攻撃まで読む（検証では読まない方が良かった）
    s_crn = False        # 候補の比較に共通の乱数を使う
    s_eps = 0.0          # 学習用: この確率で最善でない手を選ぶ（悪い手の結果も学ばせる）
    s_mix = 1.0          # 深い読みの評価の割合（残りは自分のターン終了時点の評価）
    s_depth = 0          # 深い先読み: 自分のターンの後、何手番ぶん実際に進めてから評価するか（1=相手のターン、2=さらに自分の次のターン）
    # 評価の重み
    w_win = 1000.0
    w_clock = 2.5        # レース差（相手が勝つまでのターン − 自分が勝つまでのターン）
    w_dur = 1.2          # 自分の耐久1つ
    w_odur = 1.4         # 相手の耐久1つ（減らすほど得）
    w_board = 0.6        # ユニットの価値
    w_hand = 0.6         # 手札1枚
    w_fuel = 0.0         # 捨て札の必殺技1枚（マスターの燃料、上限 fuel_cap）
    fuel_cap = 2
    w_threat = 0.0       # 相手ユニットの合計AP（次のターンに飛んでくる打点）
    w_maxlink = 0.0      # 自分のリンクユニット1体（MFの主力が立っている）

    # ------------------------------------------------ 評価
    def s_eval(self, h: Game, me: int):
        p, o = h.players[me], h.players[1 - me]
        if h.winner is not None:
            return self.w_win if h.winner == me else -self.w_win
        if self.use_value:                      # 学習した評価関数（勝率の予測）
            import ai_value
            return (ai_value.predict(h, me) - 0.5) * 200.0
        def dur(q):
            return len(q.shields) + (math.ceil(q.base.hp / 3) if q.base else 0)
        def power(q, foe):
            ap = sorted((u.ap for u in q.units if u.ap > 0 and not u.kw("no_face")), reverse=True)
            if not ap:
                return 0.0
            blk = sum(1 for u in foe.units if u.kw("blocker"))
            return max(0.3, len(ap) - 0.7 * blk)
        mp, op = power(p, o), power(o, p)
        my_clock = (dur(o) + 1) / mp if mp else 20.0
        op_clock = (dur(p) + 1) / op if op else 20.0
        race = max(-8.0, min(8.0, op_clock - my_clock))
        board = sum(u.value() for u in p.units) - sum(u.value() for u in o.units)
        fuel = min(self.fuel_cap, _sm_fuel(p))
        return (self.w_clock * race + self.w_dur * dur(p) - self.w_odur * dur(o)
                + self.w_board * board + self.w_hand * len(p.hand) + self.w_fuel * fuel
                - self.w_threat * sum(u.ap for u in o.units)
                + self.w_maxlink * sum(1 for u in p.units if u.is_link))

    # ------------------------------------------------ 複製（不完全情報化）
    def _s_clone(self, g: Game, me: int, rng: random.Random):
        import fastclone
        h = fastclone.clone(g)          # deepcopy の約13倍速。EXベースの判定も元のゲームと一致する
        h.logs, h.verbose = [], False
        h.rng = random.Random(rng.random())
        p, o = h.players[me], h.players[1 - me]
        h.rng.shuffle(p.deck)
        pool = o.hand + o.deck            # 相手の手札は見えないので引き直す
        h.rng.shuffle(pool)
        n = len(o.hand)
        o.hand, o.deck = pool[:n], pool[n:]
        h.ais = [None, None]
        h.ais[me] = self._rollout_ai()
        h.ais[1 - me] = _RolloutOpp()
        return h

    def _rollout_ai(self):
        if getattr(self, "_ro", None) is None:
            self._ro = make_ai(self.rollout_profile)
        return self._ro

    # ------------------------------------------------ 候補
    def _s_cands(self, g: Game, p: Player):
        out = []
        for pl in HeuristicAI._best_plays(self, g, p, self.s_width):
            if hasattr(self, "_mf_fix"):
                pl = self._mf_fix(g, p, pl)
            kind, c, u = pl
            if kind == "activate":
                au, ac, ai_, ae = c
                out.append(("activate", (p.units.index(au) if au in p.units else -1, ac.id, ai_), None))
            else:
                out.append((kind, c.id, p.units.index(u) if u is not None else None))
        opp = g.opp(p)
        atks = []
        filt = getattr(self, "keep_blockers", False)   # コントロール: 攻撃は温存ルールが許すものだけ
        for i, u in enumerate(p.units):
            if not g.can_attack(u):
                continue
            if filt:
                continue        # コントロール: 攻撃はルール（_attack_phase）に任せる
            if not u.kw("no_face"):
                atks.append((1.0 + u.ap, ("attack", i, None)))
            for j, t in enumerate(opp.units):
                if (t.rested or g.can_target_active(u, t)) and not g.untargetable(t, opp):
                    kills = self.atk_ap(u) >= t.hp
                    atks.append((t.value() * (1.5 if kills else 0.3), ("attack", i, j)))
        atks.sort(key=lambda x: -x[0])
        out += [a for _, a in atks[:self.s_atk]]
        out.append(("end", None, None))
        return out

    @staticmethod
    def _s_apply(h: Game, p: Player, act):
        kind, a, b = act
        try:
            if kind == "end":
                return True
            if kind == "attack":
                opp = h.opp(p)
                u = p.units[a]
                t = opp.units[b] if b is not None else None
                if not h.can_attack(u):
                    return False
                h.attack(p, u, t)
            elif kind == "activate":
                ui, cid, ei = a
                u = p.units[ui] if ui >= 0 else p.base
                if u is None or not any(x[0] is u and x[1].id == cid and x[2] == ei for x in h.list_activations(p, "activate_main")):
                    return False
                src = u.card if u.card.id == cid else (u.pilot if u.pilot is not None and u.pilot.id == cid else None)
                if src is None:
                    return False
                h.activate(p, u, src.effects[ei], src, ei)
            else:
                c = next(x for x in p.hand if x.id == a)
                if not h.can_pay(p, c, p.units[b] if kind == "pilot" else None):
                    return False
                if kind == "unit":
                    h.play_unit(p, c)
                elif kind == "base":
                    h.play_base(p, c)
                elif kind == "command":
                    h.play_command(p, c)
                elif kind == "pilot":
                    h.pair_pilot(p, c, p.units[b])
            return True
        except (StopIteration, ValueError, IndexError, KeyError):
            return False

    def _s_rollout(self, g: Game, me: int, act, rng):
        h = self._s_clone(g, me, rng)
        hp, ho = h.players[me], h.players[1 - me]
        if not self._s_apply(h, hp, act):
            return None
        try:
            if h.winner is None and act[0] != "end":
                h.ais[me].main_phase(h, hp)          # 残りのターンは基本AIで
            if h.winner is None:
                h.end_phase(hp)
            if h.winner is None and (self.s_opp_turn or len(hp.shields) + (1 if hp.base else 0) <= self.s_opp_dur):
                h.active = ho.idx
                h.turn += 1
                h.start_phase(ho)
                if h.winner is None:
                    h.ais[ho.idx].main_phase(h, ho)  # 相手は攻撃だけ
            elif h.winner is None and self.s_depth > 0:
                v0 = self.s_eval(h, me) if self.s_mix < 1.0 else 0.0   # 自分のターン終了時点の評価（浅い読み）
                # 深い先読み: 相手のターン（配備・攻撃をすべて行う）→ 自分の次のターン … を s_depth 手番ぶん実際に進める
                h.ais[ho.idx] = self._opp_model(g, ho.idx)
                side = ho.idx
                for _k in range(self.s_depth):
                    if h.winner is not None or h.turn >= h.cfg["max_turns"]:
                        break
                    q = h.players[side]
                    h.active = side
                    h.turn += 1
                    h.start_phase(q)
                    if h.winner is None:
                        h.ais[side].main_phase(h, q)
                    if h.winner is None:
                        h.end_phase(q)
                    side = 1 - side
                return self.s_mix * self.s_eval(h, me) + (1.0 - self.s_mix) * v0   # 深い読みと浅い読みを混ぜる
        except Exception:   # noqa: BLE001  複製内の想定外は候補ごと捨てる
            return None
        return self.s_eval(h, me)

    def _opp_model(self, g, oi):
        """先読みの中で相手役をするAI。相手の性格がわかればそれを、わからなければ標準のものを使う。"""
        if getattr(self, "_om", None) is None:
            real = g.ais[oi]
            nm = getattr(real, "rollout_profile", None) or getattr(real, "name", "") or "default"
            if nm not in PROFILES or getattr(PROFILES[nm], "search", False):
                nm = "default"
            self._om = make_ai(nm)
        return self._om

    # ------------------------------------------------ メインフェイズ
    def main_phase(self, g: Game, p: Player):
        if not hasattr(self, "_srng"):
            self._srng = random.Random(1234 + p.idx)
        if getattr(self, "keep_blockers", False):
            # コントロール: 配備などを探索 → ルールで攻撃 → 残りのリソースでもう一度探索
            self._s_search_plays(g, p)
            if g.winner is None:
                self._attack_phase(g, p)
            if g.winner is None:
                self._s_search_plays(g, p)
            return
        self._s_search_plays(g, p)

    def _s_search_plays(self, g: Game, p: Player):
        for _ in range(30):
            if g.winner is not None:
                return
            forced = self._s_forced(g, p) if hasattr(self, "_s_forced") else None
            if forced is not None:
                if self._s_apply(g, p, forced):
                    continue
            cands = self._s_cands(g, p)
            if len(cands) == 1:
                return
            memo, mi = getattr(self, "_memo", None), getattr(self, "_mi", 0)   # 人との対戦: 同じ局面をやり直すとき、考えた結果を使い回す
            if memo is not None and mi < len(memo):
                best, st = memo[mi]
                self._mi = mi + 1
                self._srng.setstate(st)
                if best is None or best[0] == "end" or not self._s_apply(g, p, best):
                    return
                continue
            best, best_s = None, None
            seeds = [self._srng.random() for _ in range(self.s_samples)]
            for act in cands:
                # s_crn: どの候補も同じ乱数（同じ山札の並び・同じ相手の手札）で比べ、運の差を消す
                vals = [self._s_rollout(g, p.idx, act, random.Random(sd) if self.s_crn else self._srng) for sd in seeds]
                vals = [v for v in vals if v is not None]
                if not vals:
                    continue
                s = sum(vals) / len(vals)
                if best_s is None or s > best_s:
                    best, best_s = act, s
            if self.s_eps and self._srng.random() < self.s_eps:
                best = self._srng.choice(cands)
            if memo is not None:
                memo.append((best, self._srng.getstate()))
                self._mi = mi + 1
            if best is None or best[0] == "end":
                return
            if not self._s_apply(g, p, best):
                return


def _searchify(base_name, nm, **defaults):
    base = PROFILES[base_name]
    base_cls = base if isinstance(base, type) else None

    if base_cls is None:          # lambda で作られたプロファイル（aggro2 など）
        inst_kw = {}
        probe = base()
        base_cls = type(probe)
        # lambda が渡していた既定値を拾う
        if base_name == "aggro2":
            inst_kw = {"face_trade_min": 4.0}
    else:
        inst_kw = {}

    class S(_SearchMixin, base_cls):
        rollout_profile = base_name
        def __init__(self, **kw):
            for k, v in defaults.items():
                setattr(self, k, v)
            for k in list(kw):
                if k.startswith(("w_", "s_", "mf_")) or k == "fuel_cap":
                    setattr(self, k, kw.pop(k))
            kw = {**inst_kw, **kw}
            kw.setdefault("name", nm)
            super().__init__(**kw)
    S.__name__ = "Search" + base_cls.__name__
    PROFILES[nm] = S
    return S


_searchify("mf_t", "mf_s", w_fuel=0.8, s_opp_dur=2)
_searchify("aggro2", "aggro2_s")
_searchify("trade", "trade_s")
_searchify("default", "default_s")
_searchify("g_def", "g_def_s")
_searchify("g_def_kd", "g_def_kd_s", s_opp_turn=True)
_searchify("trade_kd", "trade_kd_s", s_opp_turn=True)


# ---- 学習した評価関数を使う版（_v）: 読みは自分のターン終了時まで
for _b in ["mf_t", "default", "aggro2", "trade", "g_def", "g_def_kd", "trade_kd"]:
    _searchify(_b, ("mf" if _b == "mf_t" else _b) + "_v", use_value=True, s_opp_turn=False, s_opp_dur=-1)
