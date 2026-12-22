"""ルールベースの対戦AI。パラメータで性格（攻撃性・ブロック方針）を変えられる。

勝率はAIの質に強く依存するので、まずここを改善・差し替えしていくのが本筋。
"""
from __future__ import annotations
import os

import copy
import math

from engine import link_ok, EX_BASE, CardDef, Game, Player, Unit, trash_fuel


class HeuristicAI:
    def __init__(self, hold_blockers_at=2, chump_at=2, respect_blockers=True, name="heuristic",
                 hold_actions=True, reserve_threshold=6.0, action_main_min=1.5, trade_ratio=1.0,
                 hold_removal=False, removal_min_value=5.0, lookahead=False, lookahead_width=3,
                 w_race=2.0, w_answers=1.5, w_quality=1.5,
                 prio_activate=2.5, prio_action=1.0, prio_link=16.0, action_min=0.8,
                 link_deploy=2.0, nonlink_penalty=2.0, activate_min=1.0, link_mulligan=False, prio_keyword=1.0,
                 defend_when_lethal=True, lethal_margin=0):
        self.lethal_margin = lethal_margin
        self.defend_when_lethal = defend_when_lethal  # 次の相手ターンに負けるなら盤面除去を優先する
        self.prio_keyword = prio_keyword            # キーワード効果を活かす行動を優先する強さ（0で無効）
        self.link_mulligan = link_mulligan          # リンクの組（パイロット＋そのリンク先）が無い手札は引き直す
        self.activate_min = activate_min            # 起動効果を使う最低価値（コスト差し引き後）
        self.link_deploy = link_deploy              # リンク先ユニットを優先して配備する強さ（0で無効）
        self.nonlink_penalty = nonlink_penalty      # リンク先以外へのペアを避ける強さ（0で無効）
        self.prio_activate = prio_activate          # 【起動･メイン】を他のプレイより優先するボーナス
        self.prio_action = prio_action              # 【アクション】/【起動･アクション】を使うボーナス
        self.prio_link = prio_link                  # リンクできるペアのボーナス（リンク効果の価値は別に加算）
        self.action_min = action_min                # アクションステップで使う最低価値（以前は1.5）
        self.hold_actions = hold_actions            # 【アクション】用にリソースを残す
        self.reserve_threshold = reserve_threshold  # これ以上の価値のプレイならリソースを使い切る
        self.action_main_min = action_main_min      # 【アクション】カードをメインで撃つ最低価値
        self.hold_blockers_at = hold_blockers_at   # 自分の残り耐久がこれ以下ならブロッカーは攻撃しない
        self.chump_at = chump_at                   # 残りシールドがこれ以下なら相打ち覚悟でブロック
        self.respect_blockers = respect_blockers   # 不利なブロックが見えていたら殴らない
        self.trade_ratio = trade_ratio             # 相打ちを許容する基準（1.0=相手の方が価値が高いときだけ）
        self.w_race = w_race                       # レース差（あと何ターンで勝つ/負ける）の重み
        self.w_answers = w_answers                 # 手札の除去・ブロッカーの重み
        self.w_quality = w_quality                 # 盤面の質の重み
        self.lookahead = lookahead                 # 1ターン先読み（相手の次の攻撃まで）を使う
        self.lookahead_width = lookahead_width     # 先読みで比較する候補数
        self.hold_removal = hold_removal           # 除去を良い対象が出るまで温存する
        self.removal_min_value = removal_min_value # 除去を撃つのに必要な対象の価値
        self.name = name

    # ------------------------------------------------ マリガン・捨て札
    def has_link_pair(self, p: Player):
        return any(c.type == "unit" and any(x.pilot_name and link_ok(c, x) for x in p.hand) for c in p.hand)

    ctl_mull = False      # コントロール型のマリガン基準を使うか

    def _ctl_mulligan(self, p: Player):
        """コントロール: パイロット以外で、低レベル(Lv3以下)で使えるカードが手札にあればキープ。"""
        return not any(c.type != "pilot" and c.level <= 3 for c in p.hand)

    def mulligan(self, g: Game, p: Player):
        if self.ctl_mull and os.environ.get("CTL_MULL", "1") != "0":
            return self._ctl_mulligan(p)
        if self.link_mulligan and not self.has_link_pair(p):
            return True
        return not any(c.type == "unit" and c.level <= 3 for c in p.hand)

    def choose_discard(self, g: Game, p: Player, prefer_sm=False) -> CardDef:
        if prefer_sm:
            sm = [c for c in p.hand if c.type == "command" and "Special Move" in c.traits]
            if sm:
                return max(sm, key=lambda c: c.cost)
        return min(p.hand, key=lambda c: self.keep_value(g, p, c))

    def keep_value(self, g: Game, p: Player, c: CardDef):
        """手札に残す価値。低いものから捨てる。"""
        v = c.cost * 1.5 + (c.ap + c.hp) * 0.5 + (c.pilot_ap + c.pilot_hp) * 0.5 + len(c.effects) * 0.5
        others = [x for x in p.hand if x is not c]
        if c.type == "pilot" and any(x.type == "unit" and link_ok(x, c) for x in others):
            v += 3
        if c.type == "unit" and any(x.type == "pilot" and link_ok(c, x) for x in others):
            v += 3
        if c.type == "unit" and c.level + 1 < p.level and c.cost <= 1:
            v -= 2                       # 終盤の小型は価値が下がる
        if c.type == "base" and p.base is not None and p.base.card.id != "EX-BASE":
            v -= 2
        return v

    # ------------------------------------------------ メインフェイズ
    def main_phase(self, g: Game, p: Player):
        for _ in range(40):
            if g.winner is not None:
                return
            play = self.choose_play(g, p)
            if play is None:
                break
            kind, c, u = play
            if kind == "unit":
                g.play_unit(p, c)
            elif kind == "pilot":
                g.pair_pilot(p, c, u)
            elif kind == "command":
                g.play_command(p, c)
            elif kind == "base":
                g.play_base(p, c)
            elif kind == "activate":
                au, ac, ai_, ae = c
                g.activate(p, au, ae, ac, ai_)
        if g.winner is None:
            self._support(g, p)
            self._attack_phase(g, p)

    def removal_hold(self, g: Game, p: Player, c: CardDef):
        """除去カードを今撃つべきか。良い対象がいなければ温存する（コントロールの基本）。
        戻り値 True = 温存（今は撃たない）。"""
        if not self.hold_removal:
            return False
        opp = g.opp(p)
        kinds = {"destroy", "damage", "bounce_hand", "damage_all", "wipe"}
        rem = [e for e in c.effects if e.get("action") in kinds and e.get("trigger") == "main"]
        if not rem:
            return False
        best = 0.0
        for e in rem:
            lim = e.get("max_level", 99)
            amt = e.get("amount", 99) if e.get("action") == "damage" else 99
            for t in opp.units:
                if t.card.level > lim or (e.get("action") == "damage" and t.hp > amt):
                    continue
                best = max(best, t.value() + t.ap * 0.5 + (2.0 if t.is_link else 0))
        if self._durability(p) <= 2:      # 決着間近なら温存しない
            return False
        return best < self.removal_min_value

    # ------------------------------------------------ 1ターン先読み（軽量）
    def _lookahead_score(self, g: Game, p: Player, play):
        """候補のプレイを適用し、相手の次の攻撃だけを再現して盤面を評価する。
        全体の先読み（PlannerAI）と違い、相手の1ターン分・攻撃のみなので計算量は数分の一。"""
        ais, logs, verbose = g.ais, g.logs, g.verbose
        g.ais, g.logs, g.verbose = None, [], False
        try:
            h = copy.deepcopy(g)
        finally:
            g.ais, g.logs, g.verbose = ais, logs, verbose
        h.logs, h.verbose = [], False
        quiet = _QuietAI()
        h.ais = [quiet, quiet]
        hp, ho = h.players[p.idx], h.players[1 - p.idx]
        try:
            kind, c, u = play
            if kind == "unit":
                h.play_unit(hp, next(x for x in hp.hand if x.id == c.id))
            elif kind == "base":
                h.play_base(hp, next(x for x in hp.hand if x.id == c.id))
            elif kind == "command":
                h.play_command(hp, next(x for x in hp.hand if x.id == c.id))
            elif kind == "pilot":
                idx = p.units.index(u)
                h.pair_pilot(hp, next(x for x in hp.hand if x.id == c.id), hp.units[idx])
            else:
                return None
        except (StopIteration, ValueError, IndexError):
            return None
        # 相手の次のターン（アクティブ化 → 攻撃）だけを再現する
        h.active = ho.idx
        try:
            h.start_phase(ho)
            _Attacker(self).attack_only(h, ho)
        except Exception:      # noqa: BLE001
            return None
        if h.winner == ho.idx:
            return -500.0
        if h.winner == hp.idx:
            return 500.0
        return self.board_eval(h, hp, ho)

    def board_eval(self, g: Game, p: Player, opp: Player):
        """盤面評価。単純な数の足し算ではなく「あと何ターン耐えられるか／殴り切れるか」で見る。
        追加のシミュレーションを伴わないので、先読みの計算量は増えない。"""
        # 1) レース：互いに相手を落とすのに必要なターン数
        my_hits = sum(1 for u in p.units if u.ap > 0)
        op_hits = sum(1 for u in opp.units if u.ap > 0)
        blockers = sum(1 for u in p.units if u.kw("blocker"))
        my_dur = len(p.shields) + (max(1, math.ceil(p.base.hp / 3)) if p.base else 0) + blockers
        op_dur = len(opp.shields) + (max(1, math.ceil(opp.base.hp / 3)) if opp.base else 0) \
            + sum(1 for u in opp.units if u.kw("blocker"))
        my_clock = 99.0 if my_hits == 0 else op_dur / my_hits      # 自分が勝つまでのターン数
        op_clock = 99.0 if op_hits == 0 else my_dur / op_hits      # 自分が負けるまでのターン数
        race = max(-6.0, min(6.0, op_clock - my_clock)) * self.w_race   # 大きいほど自分有利

        # 2) 手札の「答え」：相手の盤面に触れる除去・ブロッカーを数える
        answers = 0.0
        for c in p.hand:
            if not (c.level <= p.level):
                continue
            if c.type == "command":
                for e in c.effects:
                    if e.get("action") in ("destroy", "damage", "damage_all", "bounce_hand", "wipe"):
                        lim = e.get("max_level", 99)
                        amt = e.get("amount", 99) if e.get("action") == "damage" else 99
                        if any(t.card.level <= lim and t.hp <= amt for t in opp.units):
                            answers += 1.2
                        else:
                            answers += 0.4      # 将来使える可能性
                        break
            elif c.type == "unit" and c.keywords.get("blocker"):
                answers += 0.8

        # 3) 盤面の質：AP/HPだけでなく、相手を戦闘で倒せるユニットを高く見る
        quality = 0.0
        for u in p.units:
            quality += u.value() * 0.6
            if opp.units and any(u.ap >= t.hp and t.ap < u.hp for t in opp.units):
                quality += 1.5                  # 一方的に倒せる
        for t in opp.units:
            quality -= t.value() * 0.5
        return race + answers * self.w_answers + quality * self.w_quality + len(p.hand) * 0.3

    def _best_plays(self, g: Game, p: Player, n=3):
        """評価の高い順に最大n件の候補を返す（先読み用）。"""
        out = []
        for _ in range(n):
            skip = {id(x[1]) for x in out}
            pl = self._best_play(g, p, skip=skip)
            if pl is None:
                break
            out.append(pl)
        return out

    def choose_play(self, g: Game, p: Player):
        """実際に行うプレイ。lookahead が有効なら、相手の次の攻撃まで読んで選ぶ。"""
        if not self.lookahead:
            return self._best_play(g, p)
        cands = self._best_plays(g, p, self.lookahead_width)
        if len(cands) <= 1:
            return cands[0] if cands else None
        best, best_s = cands[0], None
        for pl in cands:
            s = self._lookahead_score(g, p, pl)
            if s is not None and (best_s is None or s > best_s):
                best, best_s = pl, s
        return best

    def _best_play(self, g: Game, p: Player, skip=frozenset()):
        best, best_key = None, None
        reserve = self._reserve(p) if self.hold_actions else 0
        full = len(p.units) >= g.cfg["max_units"]
        pilots_in_hand = [c for c in p.hand if c.type == "pilot"]
        for c in set(p.hand):
            if not g.can_pay(p, c) or id(c) in skip:
                continue
            if c.type == "unit":
                if full:
                    continue
                s = c.ap + c.hp + c.cost + 1.5 * len(c.keywords) + 1
                links = [pc for pc in p.hand if pc.pilot_name and link_ok(c, pc) and pc is not c]
                if links and self.link_deploy:
                    s += (3 + self.link_effect_value(g, p, c, links[0])) * self.link_deploy
                    # 同じターンにリンクまでできる（配備したターンに攻撃できる）なら最優先
                    if any(p.level >= pc.level and p.avail - c.cost >= pc.cost for pc in links):
                        s += self.prio_link * self.link_deploy
                s += self.effects_value(g, p, c, "deploy")
                cand = [(s, ("unit", c, None))]
            elif c.type == "pilot" or (c.type == "command" and c.pilot_name):
                cand = []
                for u in p.units:
                    if u.pilot is not None or u.kw("no_pair"):
                        continue
                    s = c.pilot_ap + c.pilot_hp + 0.5
                    will_link = link_ok(u.card, c)
                    if will_link:
                        s += self.prio_link + self.link_effect_value(g, p, u.card, c)
                        if u.deployed_turn == g.turn and not u.rested:
                            s += 3   # リンクで配備したターンに攻撃できる
                    if g.can_attack(u):
                        s += 1
                    s += u.card.cost * 0.3 + self.effects_value(g, p, c, "pair", u, c) \
                        + self.effects_value(g, p, c, "paired", u, c) \
                        + self.effects_value(g, p, u.card, "paired", u, c)
                    if not will_link:
                        # リンク先ユニットが場か手札にあるなら、リンク先以外にはペアしない方向に強く寄せる
                        if any(x is not u and x.pilot is None and link_ok(x.card, c) for x in p.units):
                            s -= self.prio_link * self.nonlink_penalty
                        elif any(x.type == "unit" and link_ok(x, c) and x.level <= p.level + 2 for x in p.hand):
                            s -= self.prio_link / 2 * self.nonlink_penalty
                    cand.append((s, ("pilot", c, u)))
                if c.type == "command" and not c.keywords.get("action_only"):
                    cand.append((self.command_value(g, p, c), ("command", c, None)))
            elif c.type == "command":
                if c.keywords.get("action_only"):
                    continue
                cand = [(self.command_value(g, p, c), ("command", c, None))]
            elif c.type == "base":
                cur = 0 if p.base is None else (p.base.hp if p.base.card is EX_BASE else p.base.hp + 3)
                s = c.hp - cur + 1 + self.effects_value(g, p, c, "deploy")
                # 相手が速いほどベースの壁としての価値が上がる
                threat = sum(x.ap for x in g.opp(p).units)
                s += min(3.0, threat * 0.25)
                cand = [(s, ("base", c, None))]
            else:
                cand = []
            for s, play in cand:
                if (reserve and play[1].cost > 0 and p.avail - play[1].cost < reserve
                        and not g.is_action(play[1]) and s < self.reserve_threshold):
                    continue   # 【アクション】用のリソースを残す
                if g.is_action(play[1]) and s < self.action_main_min and not self._action_now(g, p, play[1], s):
                    continue   # 弱い使い道ならメインでは撃たず相手ターンまで温存
                if play[0] == "command" and self.removal_hold(g, p, play[1]):
                    continue   # 良い対象がいないので除去は温存
                key = (s, play[1].cost)
                if s > 0 and (best_key is None or key > best_key):
                    best, best_key = play, key
        for u, c, i, e in g.list_activations(p, "activate_main"):
            if e["action"] == "exile_trash_damage" and len(trash_fuel(p, e)) < e.get("exile", 3):
                continue
            if e["action"] == "exile_trash_damage":
                v = self.effect_value(g, p, {**e, "action": "damage", "amount": e.get("amount", 2)}) \
                    - 0.3 * e.get("exile", 3)
            else:
                v = self.activation_value(g, p, u, e)
            if v < self.activate_min:
                continue          # 実質的な価値がない起動（削るだけ・コストに見合わない）は使わない
            v += self.prio_activate
            if best_key is None or (v, 0) > best_key:
                best, best_key = ("activate", (u, c, i, e), None), (v, 0)
        return best

    def link_effect_value(self, g: Game, p: Player, unit_card: CardDef, pilot: CardDef):
        """リンクで得られる効果の価値: 【リンク時】と、【リンク中】の効果（ユニット側・パイロット側）。"""
        v = 0.0
        for card in (unit_card, pilot):
            for e in card.effects:
                if e.get("trigger") == "linked" and (not e.get("if_unit_trait")
                                                     or set(e["if_unit_trait"]) & set(unit_card.traits)):
                    v += max(1.5, self.effect_value(g, p, e))
                elif e.get("if_link"):
                    v += 1.5 if e.get("trigger") in ("attack", "activate_main", "activate_action") else 0.8
        return v

    def _cost_penalty(self, g: Game, p: Player, u: Unit, e: dict):
        pen = e.get("cost", 0) * 0.6 + e.get("discard", 0) * 1.5 + e.get("exile_trash", 0) * 0.3
        if e.get("rest_self") and u in p.units and g.can_attack(u):
            pen += 1.0 + u.ap * 0.5          # 攻撃の機会を失う
        pen += e.get("rest_units", 0) * 1.0
        if e.get("destroy_self"):
            pen += u.value()
        return pen

    def activation_value(self, g: Game, p: Player, u: Unit, e: dict):
        steps = e.get("steps") if e.get("action") == "multi" else [e]
        v = 0.0
        for st in steps:
            if st["action"] == "set_active":
                t = u if st.get("target") == "self" else None
                v += (1.5 if (t is None or t.kw("blocker")) else 0.5) + (0 if st.get("no_attack") else 1.0)
            elif st["action"] == "pair_from_trash":
                if u.pilot is None:
                    tr, lim = set(st.get("traits", [])), st.get("max_level", 99)
                    cand = [x for x in p.trash if x.type == "pilot" and x.level <= lim and (not tr or tr & set(x.traits))]
                    if cand:
                        best = max(cand, key=lambda x: (link_ok(u.card, x), x.pilot_ap + x.pilot_hp))
                        v += best.pilot_ap + best.pilot_hp + (self.prio_link if link_ok(u.card, best) else 0)
            elif st["action"] in ("buff",):
                v += 0.5 * st.get("amount", 1) if any(g.can_attack(x) for x in p.units) else 0
            else:
                v += self.effect_value(g, p, st)
        return v - self._cost_penalty(g, p, u, e)

    def _action_now(self, g: Game, p: Player, c: CardDef, s: float):
        """【アクション】でも、メインで撃った方がよい場面か。
        ・使用後に別の使い道がある（トラッシュからパイロットとしてペアできる 等）
        ・手札が増える効果（温存しても腐る）
        ・リソースが余っていて、他に出せるものが無い"""
        if s <= 0:
            return False
        if c.keywords.get("pilot_from_trash"):
            return True
        if any(e.get("action") in ("draw", "draw_discard", "discard_draw") for e in c.effects
               if e.get("trigger") == "main"
               and not ("if_named_unit" in e and not any(e["if_named_unit"] in x.card.name for x in p.units))):
            rem = [e for e in c.effects if e.get("trigger") == "main" and e.get("action") == "damage"]
            if not rem or any(self.effect_value(g, p, e) >= 1.0 for e in rem):
                return True
        others = [x for x in p.hand if x is not c and g.can_pay(p, x)
                  and (x.type != "pilot" or any(u.pilot is None and not u.kw("no_pair") for u in p.units))]
        return p.avail - c.cost >= 1 and not others

    def command_value(self, g: Game, p: Player, c: CardDef):
        v = self.effects_value(g, p, c, "main")
        if "Special Move" in c.traits and p.sm_turn != g.turn:
            # 〔必殺技〕を使うと起動する味方の効果（マスターアジアのリンク攻撃、スーパーモードの制圧）
            for u in p.units:
                if not g.can_attack(u):
                    continue
                if u.pilot is not None and u.is_link and any(e.get("if_sm_used") for e in u.pilot.effects):
                    v += 2.5
                if u.card.keywords.get("sm_suppression"):
                    v += 1.5
        # マスターガンダム用にトラッシュの〔必殺技〕を貯める価値
        if "Special Move" in c.traits and any("Master Gundam" in x.name for x in p.hand + [u.card for u in p.units]):
            v += 0.5
        if c.keywords.get("pilot_from_trash") and any(
                u.pilot is None and not u.kw("no_pair") and c.keywords.get("pair_trait", "") in u.card.traits
                for u in p.units):
            v += c.pilot_ap + c.pilot_hp + 0.5
        return v

    @staticmethod
    def _cond_ok(e: dict, unit: Unit | None = None, pilot: CardDef | None = None):
        """効果の条件（パイロットの特徴・Lv・色、リンク中、ダメージ状態など）を満たすか。"""
        pl = pilot if pilot is not None else (unit.pilot if unit is not None else None)
        if "if_pilot_trait" in e and not (pl is not None and set(e["if_pilot_trait"]) & set(pl.traits)):
            return False
        if "if_pilot_level" in e and not (pl is not None and pl.level >= e["if_pilot_level"]):
            return False
        if "if_pilot_max_level" in e and not (pl is not None and pl.level <= e["if_pilot_max_level"]):
            return False
        if "if_pilot_color" in e and not (pl is not None and pl.color == e["if_pilot_color"]):
            return False
        if e.get("if_paired") and pl is None:
            return False
        if e.get("if_damaged") and not (unit is not None and unit.damage > 0):
            return False
        if e.get("if_link") and not (unit is not None and pl is not None and link_ok(unit.card, pl)):
            return False
        return True

    def effects_value(self, g: Game, p: Player, c: CardDef, trigger: str, unit: Unit | None = None,
                      pilot: CardDef | None = None):
        from engine import _dmg_bonus
        self._self_dmg_bonus = max([e.get("amount", 1) for e in c.effects
                                    if e.get("action") == "trait_dmg_bonus" and e.get("trait") in c.traits] + [0])
        self._board_dmg_bonus = _dmg_bonus(g, p, c)
        try:
            return sum(self.effect_value(g, p, e) for e in c.effects
                       if e.get("trigger") == trigger and self._cond_ok(e, unit, pilot)
                       and not ("if_named_unit" in e and not any(e["if_named_unit"] in x.card.name for x in p.units)))
        finally:
            self._self_dmg_bonus = 0
            self._board_dmg_bonus = 0

    def accept_optional(self, g: Game, p: Player, kind, target, cost):
        """任意コスト効果を使うか。バウンスは相手ユニットの価値が捨てる枚数に見合う時だけ。"""
        if kind == "bounce":
            return target.value() >= 4 * cost - 1 or len(p.hand) >= 5
        return True

    def effect_value(self, g: Game, p: Player, e: dict):
        opp = g.opp(p)
        v = 0.0
        if True:
            a = e["action"]
            ts = opp.units
            if e.get("rested_only"):
                ts = [t for t in ts if t.rested]
            if "max_level" in e:
                ts = [t for t in ts if t.card.level <= e["max_level"]]
            if a == "draw":
                v += 1.5 * e.get("n", 1)
            elif a == "damage":
                amt = e["amount"] + max(getattr(self, "_self_dmg_bonus", 0), getattr(self, "_board_dmg_bonus", 0))
                kill = [t.value() for t in ts if t.hp <= max(0, amt - t.kw("effect_dr"))]
                if kill:
                    v += max(kill)
                elif ts:
                    ready = [x for x in p.units if g.can_attack(x)] if g.active == p.idx else []
                    fin = [t for t in ts if t.rested and any(self.atk_ap(x) >= t.hp - amt for x in ready)]
                    v += 0.3 * amt if fin else 0.0
            elif a == "destroy":
                kill = [t.value() for t in ts if t.hp <= e.get("max_hp", 99)]
                v += max(kill) if kill else 0
            elif a == "rest":
                act = [t for t in ts if not t.rested and t.hp <= e.get("max_hp", 99)]
                ready = [u for u in p.units if g.can_attack(u)]
                killable = [t.value() for t in act if any(self.atk_ap(u) >= t.hp for u in ready)]
                if killable:
                    v += max(killable) * 0.8          # レストさせて攻撃で倒す
                elif act:
                    # 倒せなくても、相手の次のターンの攻撃を1回減らせる（レスト中は攻撃・ブロック不可）
                    v += 0.5 + 0.25 * max(t.ap for t in act)
                elif any(t.kw("blocker") for t in act):
                    v += 3
                elif act:
                    v += 0.5
            elif a == "recover":
                v += min(e["amount"], max([u.damage for u in p.units] + [0]))
            elif a == "buff":
                ready = [u for u in p.units if g.can_attack(u)]
                n = len(ready) if e.get("target") == "all" else min(1, len(ready))
                v += 0.8 * e["amount"] * n
            elif a == "shield_damage":
                v += 2
            elif a == "ping_both":
                if p.units and opp.units:
                    kill = [t.value() for t in opp.units if t.hp <= e.get("amount", 1)]
                    v += (max(kill) if kill else 0.5)
            elif a == "wipe":
                lv = e.get("max_level", 4)
                v += sum(t.value() for t in opp.units if t.card.level <= lv) \
                    - sum(t.value() for t in p.units if t.card.level <= lv) - 4
            elif a == "shield_to_hand":
                n = e.get("n", 1)
                # カード1枚を得る価値（1.2）。シールドが減る不利は、相手の攻め手が多いほど大きい
                threat = sum(1 for x in opp.units if x.ap > 0)
                v += n * (1.2 - (0.5 if len(p.shields) <= 3 else 0.2) * max(1, threat) * 0.5)
            elif a == "damage_all":
                from engine import _enemy_targets
                amt = e.get("amount", 1) + max(getattr(self, "_self_dmg_bonus", 0), getattr(self, "_board_dmg_bonus", 0))
                _, hit = _enemy_targets(g, p, e)
                v += sum(t.value() if t.hp <= amt else 0.4 * amt for t in hit)
                if e.get("both"):          # 自軍も巻き込む効果は、失うユニットの価値を差し引く
                    own = [t for t in p.units if t.card.level <= e.get("max_level", 99)
                           and not (e.get("blocker_only") and not t.kw("blocker"))
                           and not (e.get("exclude_link") and t.is_link)]
                    v -= sum(t.value() for t in own if t.hp <= max(0, amt - t.kw("effect_dr")))
            elif a == "bounce_hand":
                ok = [t.value() for t in ts if t.hp <= e.get("max_hp", 99) and t.card.level <= e.get("max_level", 99)]
                v += sum(sorted(ok, reverse=True)[:e.get("n", 1)]) * 0.7
            elif a == "ping_enemies":
                v += 1.0 * min(len(opp.units), e.get("n", 2))
            elif a == "base_token":
                v += 3.0 if p.avail >= e.get("cost", 2) and len(p.units) < g.cfg["max_units"] else 0
            elif a == "base_buff":
                tr = e.get("need_link_trait")
                ok = not tr or any(x.is_link and tr in x.card.traits for x in p.units)
                ready = [x for x in p.units if g.can_attack(x)]
                v += 2.0 if ok and ready else 0
            elif a == "deploy_token":
                v += e.get("n", 1) * (e["ap"] + e["hp"]) * 0.6
            elif a in ("draw_discard", "discard_draw"):
                v += 1.2
            elif a == "debuff_ap":
                v += 0.8 if opp.units else 0
            elif a == "grant_flag":
                v += 0.5
            elif a == "dig":
                v += 0.8 + 0.15 * e.get("n", 3)
            elif a == "scry":
                v += 0.3
            elif a == "ex_resource":
                v += 1.5
            elif a == "exile_trash_battle":
                v += 2 if opp.units else 0
            elif a == "mark_draw_on_destroy":
                v += 0.5 * sum(1 for u in p.units if g.can_attack(u))
        return v

    # ------------------------------------------------ 攻撃
    def _support(self, g: Game, p: Player):
        """<サポート>持ちで攻撃予定のないユニットをレストして味方を強化。"""
        for s in [u for u in p.units if u.kw("support") and not u.rested]:
            if g.can_attack(s) and s.ap >= 3:
                continue
            ready = [u for u in p.units if u is not s and g.can_attack(u)]
            if ready:
                s.rested = True
                max(ready, key=lambda u: u.ap).temp_ap += s.kw("support")

    def attack_priority(self, g: Game, p: Player, u: Unit, opp: Player):
        """キーワードを活かせるユニットから動かすための優先度。"""
        s = float(u.ap)
        if not self.prio_keyword:
            return s
        k = self.prio_keyword
        if u.kw("high_maneuver") and any(b.kw("blocker") and not b.rested for b in opp.units):
            s += 3 * k          # ブロッカーを無視して通せる
        if u.kw("suppression") and opp.base is None and opp.shields:
            s += 2 * k          # シールドを2枚割れる
        if u.kw("breach") and any(t.rested and self.atk_ap(u) >= t.hp for t in opp.units):
            s += (1 + u.kw("breach")) * k
        if u.kw("first_strike"):
            s += 1 * k
        # 【攻撃時】効果（ダメージを受けているならドロー 等）が発動する状態なら優先
        s += k * sum(self.effect_value(g, p, e) for e in u.card.effects
                     if e.get("trigger") == "attack" and self._cond_ok(e, u))
        return s

    def _attack_phase(self, g: Game, p: Player):
        opp = g.opp(p)
        # 次の相手ターンに負けるなら、勝ち切れる場合を除いて盤面除去を優先する
        self._defend = self.incoming_lethal(g, p, opp) and not self.can_win_now(g, p, opp)
        for _ in range(12):
            if g.winner is not None:
                return
            ready = sorted([u for u in p.units if g.can_attack(u)],
                           key=lambda u: -self.attack_priority(g, p, u, opp))
            if not ready:
                return
            acted = False
            for u in ready:
                tgt = self._pick_unit_target(u, opp, g)
                face = self._should_hit_player(g, p, u, opp)
                if tgt is not None and face and self.prio_keyword:
                    # <制圧>や<高機動>はプレイヤーを殴る方が価値が高い場面がある
                    face_gain = 0.0
                    if u.kw("suppression") and opp.base is None and len(opp.shields) >= 2:
                        face_gain += 2 * self.prio_keyword
                    if u.kw("high_maneuver") and any(b.kw("blocker") and not b.rested for b in opp.units):
                        face_gain += 1 * self.prio_keyword
                    unit_gain = tgt.value() + (u.kw("breach") * 0.6 if self.atk_ap(u) >= tgt.hp else 0)
                    if face_gain > unit_gain:
                        tgt = None
                if tgt is not None:
                    g.attack(p, u, tgt)
                    acted = True
                    break
                if face:
                    g.attack(p, u, None)
                    acted = True
                    break
            if not acted:
                return

    @staticmethod
    def atk_ap(u: Unit):
        """攻撃時に自己強化するユニット(例: Zaku Ⅱ)の実質AP。"""
        return u.ap + sum(e["amount"] for e in u.card.effects
                          if e.get("trigger") == "attack" and e["action"] == "buff" and e.get("target") == "self")

    def _targetable(self, g, u, t):
        return (t.rested or g.can_target_active(u, t)) and not g.untargetable(t, t.owner)

    def _pick_unit_target(self, u: Unit, opp: Player, g=None):
        best, best_s = None, 0
        defend = getattr(self, "_defend", False)
        ap = self.atk_ap(u)
        for t in opp.units:
            if not (t.rested or (g is not None and g.can_target_active(u, t))):
                continue
            if g is not None and g.untargetable(t, opp):
                continue
            kills = ap >= t.hp
            fs = u.kw("first_strike") and not t.kw("first_strike")
            # <リペア>持ちは自ターン終了時に回復するので、失う価値を小さく見る
            loss = u.value() * (0.5 if u.kw("repair") else 1.0)
            if defend:
                loss *= 0.4          # 相打ちしてでも相手の攻撃回数を減らす
            survives = (fs and kills) or t.ap < u.hp
            s = (t.value() if kills else 0) - (0 if survives else loss) + (1 if survives else 0)
            # 相打ちは、相手の方が価値が高いときだけ得（自分の方が高いなら見送る）
            if kills and not survives and t.value() < u.value() * self.trade_ratio:
                continue
            if defend and kills:
                s += 2 + t.ap * 0.5  # 倒せば相手の次ターンの攻撃が1回減る
            if kills and self.prio_keyword:
                s += u.kw("breach") * 0.6 * self.prio_keyword      # 破壊すれば<突破>が誘発
                if fs and not survives:
                    s += 0        # 先制で倒せるなら survives 側で加点済み
            if kills and s > best_s:
                best, best_s = t, s
        return best

    def _durability(self, p: Player):
        return len(p.shields) + (1 if p.base else 0)

    def attacks_to_kill(self, foe: Player, target: Player):
        """foe が target を倒すのに必要な攻撃回数の目安（ベースはHP分を吸う）。"""
        aps = sorted((u.ap for u in foe.units if u.ap > 0), reverse=True)
        if not aps:
            return 99
        need = len(target.shields) + 1        # シールド全部＋本体へ1回
        if target.base is not None:
            avg = sum(aps) / len(aps)
            need += max(1, math.ceil(target.base.hp / max(1, avg)))
        return need

    def incoming_lethal(self, g: Game, p: Player, opp: Player):
        """次の相手ターンに自分が倒される見込みか。ブロックで止められる分は差し引く。
        （7-2: レスト中の敵も相手のターン開始時にアクティブへ戻るので、全ユニットが攻撃可能とみなす）"""
        if not self.defend_when_lethal:
            return False
        hits = sum(1 for u in opp.units if u.ap > 0)
        if hits == 0:
            return False
        # 自分のブロッカーは1体につき1回だけ止められる（攻撃に使うとレストするので残す分のみ）
        blockers = sum(1 for u in p.units if u.kw("blocker"))
        return hits - blockers >= self.attacks_to_kill(opp, p) - self.lethal_margin

    def can_win_now(self, g: Game, p: Player, opp: Player):
        """このターンに勝ち切れるか（攻撃可能なユニット数が相手を倒すのに足りるか）。"""
        ready = sum(1 for u in p.units if g.can_attack(u))
        free_blockers = sum(1 for b in opp.units if not b.rested and b.kw("blocker"))
        return ready - free_blockers >= self.attacks_to_kill(p, opp)

    def _should_hit_player(self, g: Game, p: Player, u: Unit, opp: Player):
        if u.kw("no_face"):
            return False
        if opp.base is None and not opp.shields:
            return True   # リーサル
        if getattr(self, "_defend", False):
            if u.kw("blocker"):
                return False                       # ブロッカーは守りに残す
            if self._pick_unit_target(u, opp, g) is not None:
                return False                       # 倒しに行く敵がいるなら盤面を優先
        threat = sum(x.ap for x in opp.units)
        if u.kw("blocker") and threat > 0 and self._durability(p) <= self.hold_blockers_at:
            return False
        if self.respect_blockers and not u.kw("high_maneuver"):
            for b in opp.units:
                if not b.rested and b.kw("blocker") and b.ap >= u.hp and b.hp > u.ap:
                    return False
        return True

    # ------------------------------------------------ 【アクション】
    def choose_action(self, g: Game, p: Player, attacker: Unit, target):
        """アクションステップで使う【アクション】コマンド／【起動･アクション】を選ぶ。
        p が防御側か攻撃側かで判断を変える。戻り値はカード、または ("activate", unit, card, idx, effect)。"""
        cands = [(c, [e for e in c.effects if e.get("trigger") == "main"], 0.0)
                 for c in p.hand if g.is_action(c) and g.can_pay(p, c)]
        for u, c, i, e in g.list_activations(p, "activate_action"):
            steps = e.get("steps") if e.get("action") == "multi" else [e]
            cands.append((("activate", u, c, i, e), steps, self._cost_penalty(g, p, u, e)))
        if not cands:
            return None
        best, best_v = None, self.action_min
        for choice, effects, pen in cands:
            v = self._action_effects_value(g, p, effects, attacker, target) - pen
            if v > 0:
                v += self.prio_action
            if v > best_v:
                best, best_v = choice, v
        return best

    def _action_effects_value(self, g, p, effects, attacker, target):
        defending = attacker is not None and attacker not in p.units
        opp = g.opp(p)
        v = 0.0
        for e in effects:
            a = e["action"]
            if attacker is None:                          # エンドフェイズ
                v += self.effect_value(g, p, e)
                continue
            if a == "damage":
                amt = e["amount"]
                if defending and attacker.hp <= amt:
                    v += attacker.value() + (3 if target is None else 2)   # 攻撃ユニットを除去 → 攻撃を止める
                elif not defending and target is not None and target.hp <= amt:
                    v += target.value() + 1                                # ブロッカー/攻撃対象を除去
                elif not defending and target is not None and target.hp <= amt + attacker.ap:
                    v += 1.5
                else:
                    v += 0.3 * self.effect_value(g, p, e)
            elif a == "rest":
                # レストは「これから攻撃してくる敵」にしか意味がない（攻撃中の敵は止められない）
                act = [t for t in opp.units if not t.rested and t is not attacker
                       and t.max_hp <= e.get("max_hp", 99)]
                if defending and act:
                    v += 0.3 + 0.35 * max(t.ap for t in act)   # 後続の攻撃を1回減らす
                elif not defending and act:
                    v += 0.2 * max(t.ap for t in act)          # 相手ターンのブロッカーを減らす
            elif a in ("draw", "draw_discard"):
                v += 0.5 * e.get("n", 1)
            elif a == "bounce_hand":
                ok = lambda t: t.hp <= e.get("max_hp", 99) and t.card.level <= e.get("max_level", 99)
                if defending and ok(attacker):
                    v += attacker.value() + 2                 # 攻撃してきたユニットを戻す → 攻撃が止まり、相手は出し直し
                elif not defending and target is not None and ok(target) and target.ap >= attacker.hp and target.hp > attacker.ap:
                    v += 0.6 * attacker.value()               # 自分の攻撃役が一方的に負けるときだけ、相手を戻して守る（攻撃は空振り）
                elif defending:
                    v += 0.8 * sum(1 for t in opp.units if ok(t) and not t.rested)
                # 自分の攻撃中に攻撃対象を戻すと攻撃が空振りするので、それ以外では使わない
            elif a == "buff":
                amt = e.get("amount", 1)
                if not defending and target is not None and attacker.ap < target.hp <= attacker.ap + amt:
                    v += target.value()                    # AP+で倒せるようになる
                elif defending and target is not None and target.ap < attacker.hp <= target.ap + amt:
                    v += attacker.value() * 0.8            # ブロッカー側が相打ち以上に
                else:
                    v += 0.2 * amt
            elif a == "debuff_ap":
                amt = e.get("amount", 1)
                if defending and target is not None and attacker.ap >= target.hp > attacker.ap - amt:
                    v += target.value()                    # 攻撃されたユニットが生き残る
                elif defending:
                    v += 0.4 * amt
            elif a in ("recover", "recover_self"):
                hurt = [x for x in p.units if x.damage > 0]
                v += 0.6 * min(e.get("amount", 1), max((x.damage for x in hurt), default=0))
            elif a == "grant_flag" and not defending and e.get("flag") == "first_strike":
                if target is not None and any(e.get("name_contains", "") in attacker.card.name for _ in [0]):
                    v += 2 if target.ap >= attacker.hp and attacker.ap >= target.hp else 0.5
            else:
                v += 0.3 * self.effect_value(g, p, e)
        return v

    def choose_end_action(self, g: Game, p: Player):
        """エンドフェイズのアクションステップ。相手ターンの終わりは、残ったリソースで【アクション】を積極的に使う
        （次の自分のターンにリソースは回復するので実質タダ）。自分のターンの終わりは、リソースを使わない起動効果だけ。"""
        mine = g.active == p.idx
        cands = []
        if not mine:
            cands += [(c, [e for e in c.effects if e.get("trigger") == "main"], 0.0)
                      for c in p.hand if g.is_action(c) and g.can_pay(p, c)]
        for u, c, i, e in g.list_activations(p, "activate_action"):
            if mine and e.get("cost", 0) > 0:
                continue
            steps = e.get("steps") if e.get("action") == "multi" else [e]
            cands.append((("activate", u, c, i, e), steps, self._cost_penalty(g, p, u, e)))
        best, best_v = None, self.action_min
        for choice, effects, pen in cands:
            v = self._action_effects_value(g, p, effects, None, None) - pen
            if v > 0:
                v += self.prio_action
            if v > best_v:
                best, best_v = choice, v
        return best

    def _reserve(self, p: Player):
        """相手ターン用に残しておきたいリソース量。
        手札の【アクション】コマンドに加えて、相手ターンに動けるパイロット（【ペア時】レスト等）も対象にする。"""
        costs = [c.cost for c in p.hand
                 if c.level <= p.level and (
                     (c.type == "command" and c.keywords.get("action"))
                     or (c.type == "pilot" and any(e.get("trigger") in ("pair", "paired", "attack")
                                                   and e.get("action") in ("rest", "debuff_ap", "damage", "bounce_hand")
                                                   for e in c.effects)))]
        return min(min(costs), 3) if costs else 0

    # ------------------------------------------------ 防御
    def choose_blocker(self, g: Game, p: Player, attacker: Unit, target, cands: list[Unit]):
        survivors = [b for b in cands if attacker.ap < b.hp
                     or (b.kw("first_strike") and not attacker.kw("first_strike") and b.ap >= attacker.hp)]
        killers = [b for b in survivors if b.ap >= attacker.hp]
        if target is not None:   # 自ユニットへの攻撃
            if target.hp <= attacker.ap and survivors:
                return max(survivors, key=lambda b: b.ap)
            return None
        lethal = p.base is None and not p.shields
        if killers:
            return min(killers, key=Unit.value)
        if survivors:
            return min(survivors, key=Unit.value)
        if lethal or (p.base is None and len(p.shields) <= self.chump_at):
            return min(cands, key=Unit.value)
        return None


# ====================================================================== 性格別AI
class _QuietAI(HeuristicAI):
    """先読み中に使う静かなAI（相手の判断だけを担当）。"""
    def __init__(self):
        super().__init__(name="quiet")
    def mulligan(self, g, p): return False
    def main_phase(self, g, p): pass


class _Attacker:
    """相手の攻撃フェイズだけを実行する薄いラッパー。"""
    def __init__(self, owner):
        self.ai = HeuristicAI(name="atk")
    def attack_only(self, g, p):
        self.ai._attack_phase(g, p)


class AggroAI(HeuristicAI):
    """アグロ寄りの操作: 序盤から横に並べ、基本はプレイヤーを殴る。守りはほぼ捨てる。"""

    def __init__(self, face_trade_min=6.0, ignore_blockers_at=3, adapt_race=True, trade_face_min=2.0,
                 race_margin=0.5, **kw):
        kw.setdefault("hold_blockers_at", 0)
        kw.setdefault("chump_at", 0)
        kw.setdefault("name", "aggro")
        super().__init__(**kw)
        self.face_trade_min = face_trade_min          # ユニットを攻撃するのは、これ以上の価値の相手をタダで倒せる時だけ
        self.ignore_blockers_at = ignore_blockers_at  # 相手の残り耐久がこれ以下ならブロッカーを無視して殴る
        self.adapt_race = adapt_race                  # 相手の方が速いときは有利トレードに切り替える
        self.trade_face_min = trade_face_min          # トレードモード時の、ユニットを狙う価値の下限
        self.race_margin = race_margin                # 何ターン分遅れたらトレードモードにするか

    # --- レース（削り合い）の判定
    @staticmethod
    def _clock(attackers, target_durability):
        """相手を倒すのに必要なターン数の目安。攻撃1回でシールド1枚（ベースはHP分）。"""
        hits = sum(1 for u in attackers if u.ap > 0)
        return 99.0 if hits == 0 else max(1.0, target_durability / hits)

    def _losing_race(self, g: Game, p: Player, opp: Player):
        """自分が相手を倒すより先に自分が倒される見込みなら True。"""
        if not self.adapt_race:
            return False
        my_clock = self._clock(p.units, self._durability(opp) + (opp.base.hp / 2 if opp.base else 0))
        opp_clock = self._clock(opp.units, self._durability(p) + (p.base.hp / 2 if p.base else 0))
        return opp_clock + self.race_margin < my_clock

    def _trade_mode(self, g: Game, p: Player):
        return self._losing_race(g, p, g.opp(p))

    def mulligan(self, g, p):
        if self.ctl_mull and os.environ.get("CTL_MULL", "1") != "0":
            return self._ctl_mulligan(p)
        early = [c for c in p.hand if c.type == "unit" and c.level <= 3]
        if self.link_mulligan and not self.has_link_pair(p):
            return True
        return len(early) < 2

    def _best_play(self, g, p, skip=frozenset()):
        play = super()._best_play(g, p, skip=skip)
        # 盤面を並べる方を優先: 同じリソースで出せる軽量ユニットがあれば、ドロー系コマンドより先に出す
        if play and play[0] == "command":
            c = play[1]
            if all(e["action"] in ("draw", "draw_discard", "discard_draw") for e in c.effects if e.get("trigger") == "main"):
                cheap = [u for u in p.hand if u.type == "unit" and g.can_pay(p, u)
                         and len(p.units) < g.cfg["max_units"]]
                if cheap:
                    return ("unit", max(cheap, key=lambda u: (u.ap, u.cost)), None)
        return play

    def _pick_unit_target(self, u, opp, g=None):
        # トレードモード／防御モードでは、相打ち上等で相手の攻め手を減らす
        trade = getattr(self, "_mode_trade", False) or getattr(self, "_defend", False)
        floor = self.trade_face_min if trade else self.face_trade_min
        best, best_s = None, 0
        ap = self.atk_ap(u)
        for t in opp.units:
            if not (t.rested or (g is not None and g.can_target_active(u, t))):
                continue
            if g is not None and g.untargetable(t, opp):
                continue
            kills = ap >= t.hp
            fs = u.kw("first_strike") and not t.kw("first_strike")
            survives = (fs and kills) or t.ap < u.hp
            if not kills:
                continue
            if survives and t.value() >= floor:
                s = t.value() + 2          # タダ取りを優先
            elif trade and t.value() >= u.value() - 1:
                s = t.value()              # 相打ちでも、相手の方が価値が高ければ実行
            else:
                continue
            if s > best_s:
                best, best_s = t, s
        return best

    def _should_hit_player(self, g, p, u, opp):
        if u.kw("no_face"):
            return False
        if opp.base is None and not opp.shields:
            return True
        # 実際に攻撃するユニット対象があるときだけ顔を控える（対象を見送って何もしない手番を防ぐ）
        if getattr(self, "_defend", False):
            if self._pick_unit_target(u, opp, g) is not None:
                return False
        if getattr(self, "_mode_trade", False):
            # 自分の方が遅いなら、盤面を削ってからでないとレースに勝てない
            if self._pick_unit_target(u, opp, g) is not None:
                return False
            return super()._should_hit_player(g, p, u, opp)
        if self._durability(opp) <= self.ignore_blockers_at or u.kw("high_maneuver"):
            return True
        for b in opp.units:   # タダで返り討ちにされる時だけ控える
            if not b.rested and b.kw("blocker") and b.ap >= u.hp and b.hp > u.ap and u.value() >= 6:
                return False
        return True

    def _attack_phase(self, g: Game, p: Player):
        self._mode_trade = self._trade_mode(g, p)      # 攻撃の直前にレース状況を判定
        super()._attack_phase(g, p)                    # 防御モードの判定は基底側で行う

    def choose_blocker(self, g, p, attacker, target, cands):
        lethal = target is None and p.base is None and not p.shields
        free = [b for b in cands if attacker.ap < b.hp and b.ap >= attacker.hp]
        if free:
            return min(free, key=Unit.value)
        if lethal:
            return min(cands, key=Unit.value)
        # 相手の方が速いなら、有利な相打ちブロックで攻め手を減らす
        if self._losing_race(g, p, g.opp(p)):
            trades = [b for b in cands if b.ap >= attacker.hp and attacker.value() >= b.value() - 1]
            if trades:
                return min(trades, key=Unit.value)
        return None


class ControlAI(HeuristicAI):
    ctl_mull = True
    """受け寄りの操作: 敵ユニットの除去を最優先し、盤面を空にして時間を稼ぎ、
    リソースが伸びてから高レベルユニットで盤面を制圧する。"""

    def __init__(self, removal_bonus=3.0, heavy_bonus=1.5, keep_blocker_margin=1, board_first=1.0, **kw):
        kw.setdefault("hold_blockers_at", 4)       # ブロッカーを守りに残す（検証で最良）
        kw.setdefault("lookahead", True)           # 1ターン先読み（相手の次の攻撃まで）
        kw.setdefault("lookahead_width", 3)
        kw.setdefault("chump_at", 3)
        kw.setdefault("respect_blockers", True)
        kw.setdefault("action_main_min", 2.5)      # 除去は相手ターンに構える
        kw.setdefault("defend_when_lethal", True)  # 負けが見えたら盤面を止めにいく
        kw.setdefault("name", "control")
        super().__init__(**kw)
        self.removal_bonus = removal_bonus         # 除去効果を優先する強さ
        self.heavy_bonus = heavy_bonus             # 高レベルユニットを出すことへの加点
        self.keep_blocker_margin = keep_blocker_margin
        self.board_first = board_first             # 盤面除去をプレイヤー攻撃より優先する強さ(0=しない)

    # --- 除去を優先する
    def effect_value(self, g: Game, p: Player, e: dict):
        v = super().effect_value(g, p, e)
        if e.get("action") in ("destroy", "damage", "damage_all", "bounce_hand", "wipe",
                               "ping_enemies", "exile_trash_battle"):
            opp = g.opp(p)
            if e.get("action") == "damage":
                from engine import _enemy_targets
                amt = e.get("amount", 0)
                if not [t for t in _enemy_targets(g, p, e)[1] if t.hp <= max(0, amt - t.kw("effect_dr"))]:
                    return v
            if opp.units:
                v += self.removal_bonus * (0.5 + 0.5 * min(1.0, len(opp.units) / 3))
        return v

    def command_value(self, g: Game, p: Player, c: CardDef):
        v = super().command_value(g, p, c)
        # 相手の盤面が育っているほど、除去コマンドの価値を上げる
        if any(e.get("action") in ("destroy", "damage", "damage_all", "bounce_hand", "wipe")
               for e in c.effects):
            v += 0.5 * len(g.opp(p).units)
        return v

    def _best_play(self, g: Game, p: Player, skip=frozenset()):
        play = super()._best_play(g, p, skip=skip)
        if play is None:
            return None
        kind, c, u = play
        # 盤面に敵がいる間は、同じ価値なら除去を先に使う（高レベルの展開は盤面が空いてから）
        if kind == "unit" and c.level >= 5 and g.opp(p).units:
            for x in p.hand:
                if x is c or not g.can_pay(p, x):
                    continue
                if x.type == "command" and not x.keywords.get("action_only") and \
                        any(e.get("action") in ("destroy", "damage", "damage_all", "bounce_hand", "wipe")
                            for e in x.effects) and self.command_value(g, p, x) > 0:
                    return ("command", x, None)
        return play

    def unit_bonus(self, g: Game, p: Player, c: CardDef):
        """盤面が落ち着いていれば、高レベルユニットを優先して出す。"""
        if c.type != "unit":
            return 0.0
        opp = g.opp(p)
        calm = len(opp.units) <= 1
        return self.heavy_bonus * (c.level - 3) * 0.5 if (calm and c.level >= 4) else 0.0

    def _should_hit_player(self, g, p, u, opp):
        # 倒せる敵がいるうちは盤面を優先（board_first=0 で無効）
        if self.board_first and opp.units and not u.kw("high_maneuver"):
            threat = sum(x.ap for x in opp.units)
            if threat * self.board_first >= self._durability(p) and \
                    any(t.rested and self.atk_ap(u) >= t.hp for t in opp.units):
                return False
        threat = sum(x.ap for x in opp.units)
        if threat >= 3 and self._durability(p) <= 3 and not u.kw("high_maneuver"):
            ready_left = [x for x in p.units if not x.rested and x is not u]
            if len(ready_left) <= self.keep_blocker_margin - 1:
                return False
        return super()._should_hit_player(g, p, u, opp)

    def _pick_unit_target(self, u: Unit, opp: Player, g=None):
        """倒せる敵がいれば、多少の損を許してでも除去する。"""
        best, best_s = None, -1.0
        ap = self.atk_ap(u)
        for t in opp.units:
            if not (t.rested or (g is not None and g.can_target_active(u, t))):
                continue
            if g is not None and g.untargetable(t, opp):
                continue
            if ap < t.hp:
                continue
            fs = u.kw("first_strike") and not t.kw("first_strike")
            survives = (fs) or t.ap < u.hp
            s = t.value() + t.ap * 0.6 + (1.5 if survives else -u.value() * 0.5)
            if s > best_s:
                best, best_s = t, s
        return best if best_s > 0 else None


PROFILES = {"default": HeuristicAI, "aggro": AggroAI, "control": ControlAI}


def make_ai(profile="default", **kw):
    return PROFILES.get(profile or "default", HeuristicAI)(**kw)


# ====================================================================== 先読み型AI
class PlannerAI(HeuristicAI):
    """メインフェイズのプレイ順を実際に試して選ぶAI。

    HeuristicAI が「その場で一番価値の高い1枚」を選ぶのに対し、こちらはゲーム状態を複製して
    「この順で出したらターン終了時にどうなるか」を実際に解決し、盤面評価が最大になる手順を採る。
    必殺技コマンドの連鎖やドローからの追加プレイなど、複数枚にまたがる組み立てを扱える。
    """

    def __init__(self, width=4, depth=4, **kw):
        kw.setdefault("name", "planner")
        super().__init__(**kw)
        self.width = width      # 各段で試す候補数
        self.depth = depth      # 1ターンに試すプレイ数の上限

    # --- 盤面の評価（ターン終了時の状態を点数化）
    def board_score(self, g: Game, p: Player):
        opp = g.opp(p)
        if g.winner is not None:
            return 1000.0 if g.winner == p.idx else -1000.0
        mine = sum(u.value() + u.ap * 0.6 for u in p.units)
        theirs = sum(u.value() + u.ap * 0.6 for u in opp.units)
        dur = self._durability(p) * 1.6 + (p.base.hp * 0.8 if p.base else 0)
        odur = self._durability(opp) * 1.6 + (opp.base.hp * 0.8 if opp.base else 0)
        return mine - theirs + dur - odur + len(p.hand) * 0.8 + p.avail * 0.15

    def _clone(self, g: Game):
        ais, logs = g.ais, g.logs
        g.ais, g.logs = None, []
        h = copy.deepcopy(g)
        g.ais, g.logs = ais, logs
        h.ais = [_Silent(), _Silent()]
        h.verbose = False
        h.logs = []
        return h

    def _plays(self, g: Game, p: Player):
        """このターンに実行できる行動の候補（評価値の高い順）。"""
        out = []
        for c in list(p.hand):
            if not g.can_pay(p, c):
                continue
            if c.type == "unit" and len(p.units) < g.cfg["max_units"]:
                out.append((c.ap + c.hp + 1.5 * len(c.keywords) + self.effects_value(g, p, c, "deploy"),
                            ("unit", c.id, None)))
            elif c.type == "base":
                out.append((c.hp * 0.5, ("base", c.id, None)))
            elif c.type == "command" and not c.keywords.get("action_only"):
                out.append((self.command_value(g, p, c), ("command", c.id, None)))
            if c.pilot_name:
                for i, u in enumerate(p.units):
                    if u.pilot is None and not u.kw("no_pair"):
                        out.append((c.pilot_ap + c.pilot_hp + (self.prio_link if link_ok(u.card, c) else 0),
                                    ("pilot", c.id, i)))
        for i, (u, card, idx, e) in enumerate(g.list_activations(p, "activate_main")):
            ui = p.units.index(u) if u in p.units else -1
            out.append((self.activation_value(g, p, u, e), ("activate", (card.id, idx), ui)))
        out.sort(key=lambda t: -t[0])
        return [x[1] for x in out[:self.width * 2]]

    @staticmethod
    def _apply(g: Game, p: Player, act):
        kind, cid, idx = act
        try:
            if kind == "unit":
                c = next(x for x in p.hand if x.id == cid)
                g.play_unit(p, c)
            elif kind == "base":
                c = next(x for x in p.hand if x.id == cid)
                g.play_base(p, c)
            elif kind == "command":
                c = next(x for x in p.hand if x.id == cid)
                g.play_command(p, c)
            elif kind == "pilot":
                c = next(x for x in p.hand if x.id == cid)
                if idx >= len(p.units):
                    return False
                g.pair_pilot(p, c, p.units[idx])
            elif kind == "activate":
                card_id, ei = cid
                if idx < 0 or idx >= len(p.units):
                    return False
                u = p.units[idx]
                src = u.card if u.card.id == card_id else (u.pilot if u.pilot and u.pilot.id == card_id else None)
                if src is None or ei >= len(src.effects):
                    return False
                g.activate(p, u, src.effects[ei], src, ei)
            return True
        except (StopIteration, ValueError, IndexError):
            return False

    def _search(self, g: Game, p: Player, depth: int):
        """(評価値, 最初の行動) を返す。"""
        best = (self.board_score(g, p), None)
        if depth <= 0:
            return best
        for act in self._plays(g, p)[:self.width]:
            h = self._clone(g)
            hp = h.players[p.idx]
            if not self._apply(h, hp, act):
                continue
            score, _ = self._search(h, hp, depth - 1)
            if score > best[0]:
                best = (score, act)
        return best

    def main_phase(self, g: Game, p: Player):
        for _ in range(self.depth):
            if g.winner is not None:
                return
            _, act = self._search(g, p, min(self.depth, 3))
            if act is None:
                break
            if not self._apply(g, p, act):
                break
        if g.winner is None:
            self._support(g, p)
            self._attack_phase(g, p)


class _Silent(HeuristicAI):
    """先読み中に使うダミーAI（相手の行動は評価しない）。"""
    def mulligan(self, g, p): return False
    def main_phase(self, g, p): pass
    def choose_blocker(self, g, p, a, t, c): return None
    def choose_action(self, g, p, attacker=None, target=None): return None
    def choose_end_action(self, g, p): return None


PROFILES["planner"] = PlannerAI


# ====================================================================== 交換重視（再実装）
class TradeAI(AggroAI):
    ctl_mull = True
    """有利トレード型: 相手ユニットを有利交換で減らし、盤面の数でリードしてから顔を殴る。"""

    def __init__(self, lead_face=2, trade_block=True, trade_slack=1.0, **kw):
        kw.setdefault("face_trade_min", 2.0)
        kw.setdefault("trade_face_min", 0.0)
        kw.setdefault("hold_blockers_at", 3)
        kw.setdefault("chump_at", 1)
        kw.setdefault("name", "trade")
        super().__init__(**kw)
        self.lead_face, self.trade_block, self.trade_slack = lead_face, trade_block, trade_slack

    def _trade_target(self, u, opp, g):
        best, best_s = None, 0.0
        ap = self.atk_ap(u)
        for t in opp.units:
            if not (t.rested or g.can_target_active(u, t)) or g.untargetable(t, opp):
                continue
            if ap < t.hp:
                continue
            fs = u.kw("first_strike") and not t.kw("first_strike")
            survives = fs or t.ap < u.hp
            brv = u.kw("breach") * 0.6
            if survives:
                s = t.value() + 2 + brv
            elif t.value() + brv >= u.value() - self.trade_slack:
                s = t.value() + brv
            else:
                continue
            if s > best_s:
                best, best_s = t, s
        return best

    def _pick_unit_target(self, u, opp, g=None):
        if g is None:
            return super()._pick_unit_target(u, opp, g)
        return self._trade_target(u, opp, g)

    def _should_hit_player(self, g, p, u, opp):
        if u.kw("no_face"):
            return False
        if opp.base is None and not opp.shields:
            return True
        if self.can_win_now(g, p, opp):
            return True
        if self._trade_target(u, opp, g) is not None:
            return False
        if len(p.units) - len(opp.units) >= self.lead_face or self._durability(opp) <= 3 or not opp.units:
            return super()._should_hit_player(g, p, u, opp)
        if u.kw("blocker") and self._durability(p) <= self.hold_blockers_at and opp.units:
            return False
        return super()._should_hit_player(g, p, u, opp)

    def choose_blocker(self, g, p, attacker, target, cands):
        b = super().choose_blocker(g, p, attacker, target, cands)
        if b is not None or not self.trade_block or target is not None:
            return b
        trades = [x for x in cands if x.ap >= attacker.hp and attacker.value() >= x.value() - self.trade_slack]
        if trades:
            return min(trades, key=Unit.value)
        if p.base is None and len(p.shields) <= self.chump_at:
            return min(cands, key=Unit.value)
        return None


PROFILES["trade"] = TradeAI
PROFILES["aggro2"] = lambda **kw: AggroAI(**{"face_trade_min": 4.0, **kw})


# ====================================================================== MF（モビルファイター）専用AI
from engine import link_ok


class _MFMixin:
    ctl_mull = True
    mf_base_keep = 4.0
    mf_cyclone_link = 3.0
    mf_race = True

    @staticmethod
    def _has(p, name):
        return any(name in u.card.name for u in p.units)

    def keep_value(self, g, p, c):
        v = super().keep_value(g, p, c)
        if c.type == "base" and (p.base is None or p.base.card.id == "EX-BASE") \
                and sum(1 for x in p.hand if x.type == "base") <= 1:
            v += self.mf_base_keep
        if "Master Gundam" in c.name and p.level <= 4 and sum(1 for x in p.hand if "Master Gundam" in x.name) > 1:
            v -= 2
        if c.type == "command" and "Special Move" in c.traits and not any(
                x.type == "command" and "Special Move" in x.traits for x in p.trash) \
                and sum(1 for x in p.hand if x.type == "command" and "Special Move" in x.traits) >= 2:
            v -= 1.5
        return v

    def command_value(self, g, p, c):
        v = super().command_value(g, p, c)
        if c.keywords.get("pilot_from_trash"):
            tr = c.keywords.get("pair_trait", "")
            hosts = [u for u in p.units if u.pilot is None and not u.kw("no_pair") and tr in u.card.traits]
            if not hosts:
                v = min(v, 0.3)
            elif any(link_ok(u.card, c) for u in hosts):
                v += self.mf_cyclone_link
        if p.level <= 2 and any(e.get("action") in ("draw_discard", "discard_draw") for e in c.effects):
            junk = [x for x in p.hand if x is not c and self.keep_value(g, p, x) < 4.5]
            if not junk:
                v = min(v, 0.5)
        return v

    def _best_play(self, g, p, skip=frozenset()):
        play = super()._best_play(g, p, skip=skip)
        if not p.units and p.level <= 4:
            mx = [c for c in p.hand if c.type == "unit" and "Maxter" in c.name and g.can_pay(p, c)
                  and id(c) not in skip]
            if mx and (play is None or play[0] != "unit"):
                return ("unit", mx[0], None)
        return self._mf_fix(g, p, play)

    def _should_hit_player(self, g, p, u, opp):
        if self.mf_race and self._has(p, "Master Gundam") and self._durability(opp) <= 6:
            return True
        return super()._should_hit_player(g, p, u, opp)

    # ---- 人間の棋譜（2026-11-14, MF）から
    mf_human = True

    @staticmethod
    def _mf_threat(t):
        """相手の主力: リンク中 / ブロックされない攻撃ができる"""
        if t.is_link or t.kw("high_maneuver"):
            return True
        pl = t.pilot
        return pl is not None and any(e.get("flag") == "high_maneuver" for e in pl.effects)

    def _pick_threat(self, g, u, opp):
        best = None
        for t in opp.units:
            if not (t.rested or g.can_target_active(u, t)) or g.untargetable(t, opp):
                continue
            if self.atk_ap(u) < t.hp or not self._mf_threat(t):
                continue
            survives = t.ap < u.hp or u.kw("first_strike")
            if survives or t.value() >= 0.6 * u.value():
                if best is None or t.value() > best.value():
                    best = t
        return best

    def _pick_unit_target(self, u, opp, g=None):
        # リンク中の主力（シャア付きなど）を倒せるなら最優先で倒す
        if self.mf_human and g is not None:
            t = self._pick_threat(g, u, opp)
            if t is not None:
                return t
        return super()._pick_unit_target(u, opp, g)

    def _s_forced(self, g, p):
        """探索AI用: リンク中の主力を倒せる攻撃があれば、探索より先に実行する。"""
        if not self.mf_human:
            return None
        opp = g.opp(p)
        for i, u in enumerate(p.units):
            if not g.can_attack(u):
                continue
            t = _MFMixin._pick_threat(self, g, u, opp)
            if t is not None:
                return ("attack", i, opp.units.index(t))
        # 2局目: 1コストのダメージ必殺技で敵ユニットを倒せるなら、手札入れ替えより先に撃つ
        for c in p.hand:
            if c.type != "command" or not g.can_pay(p, c):
                continue
            dmg = max((e.get("amount", 0) for e in c.effects if e.get("trigger") == "main" and e.get("action") == "damage"), default=0)
            if dmg and any(0 < t.hp <= dmg - t.kw("effect_dr") and not g.untargetable(t, opp) for t in opp.units):
                return ("command", c.id, None)
        # 2局目: 東方不敗が余っているなら Silver Bullet に乗せて 6/6 のブロッカーにする
        asia = [c for c in p.hand if c.type == "pilot" and "Master Asia" in c.name]
        if asia and g.can_pay(p, asia[0]) and len(opp.units) >= 2:
            spare = len(asia) >= 2 or not (self._has(p, "Master Gundam") or any("Master Gundam" in c.name for c in p.hand))
            if spare:
                for i, u in enumerate(p.units):
                    if u.pilot is None and u.kw("blocker") and not u.kw("no_pair"):
                        return ("pilot", asia[0].id, i)
        return None

    def _mf_fix(self, g, p, pl):
        # Cyclone Punch は直接ペアにせず、コマンドとして使ってから捨て札からペアにする（AP-2 が1回多く入る）
        if pl is not None and self.mf_human and pl[0] == "pilot" and pl[1].keywords.get("pilot_from_trash") \
                and g.opp(p).units and g.can_pay(p, pl[1]):
            return ("command", pl[1], None)
        return pl

    def _best_plays(self, g, p, n=3):
        return [self._mf_fix(g, p, pl) for pl in super()._best_plays(g, p, n)]


class MFControlAI(_MFMixin, ControlAI):
    def __init__(self, **kw):
        kw.setdefault("name", "mf")
        super().__init__(**kw)


class MFTradeAI(_MFMixin, TradeAI):
    def __init__(self, **kw):
        kw.setdefault("name", "mf_t")
        super().__init__(**kw)


PROFILES["mf"] = MFControlAI
PROFILES["mf_t"] = MFTradeAI


# ====================================================================== 守り重視（コントロール向け）
class _GuardMixin:
    ctl_mull = True
    guard_until_lv = 6
    guard_lead = 2
    guard_chump_at = 4

    def _guard_on(self, g, p, opp):
        if self.can_win_now(g, p, opp) or self._durability(opp) <= 2 or p.level >= self.guard_until_lv:
            return False
        if len(p.units) - len(opp.units) >= self.guard_lead and sum(u.ap for u in p.units) > sum(u.ap for u in opp.units):
            return False
        return True

    def _should_hit_player(self, g, p, u, opp):
        if opp.base is None and not opp.shields:
            return True
        if self._guard_on(g, p, opp):
            return False
        return super()._should_hit_player(g, p, u, opp)

    def _pick_unit_target(self, u, opp, g=None):
        if g is None or not self._guard_on(g, g.players[g.active], opp):
            return super()._pick_unit_target(u, opp, g)
        ap = self.atk_ap(u)
        best, best_s = None, 0.0
        for t in opp.units:
            if not (t.rested or g.can_target_active(u, t)) or g.untargetable(t, opp) or ap < t.hp:
                continue
            fs = u.kw("first_strike") and not t.kw("first_strike")
            if not (fs or t.ap < u.hp):
                continue
            if u.kw("blocker") and self._durability(g.players[g.active]) <= 5:
                continue
            s = t.value() + t.ap * 0.5
            if s > best_s:
                best, best_s = t, s
        return best

    def choose_blocker(self, g, p, attacker, target, cands):
        survivors = [b for b in cands if attacker.ap < b.hp
                     or (b.kw("first_strike") and not attacker.kw("first_strike") and b.ap >= attacker.hp)]
        if target is not None:
            if target.hp <= attacker.ap and survivors:
                return max(survivors, key=lambda b: b.ap)
            return None
        killers = [b for b in survivors if b.ap >= attacker.hp]
        if killers:
            return min(killers, key=Unit.value)
        if survivors:
            return min(survivors, key=Unit.value)
        trades = [b for b in cands if b.ap >= attacker.hp and attacker.value() >= b.value() - 1.0]
        if trades:
            return min(trades, key=Unit.value)
        if (p.base is None and not p.shields) or (p.base is None and len(p.shields) <= self.guard_chump_at):
            return min(cands, key=Unit.value)
        return None


def _guard(base, nm):
    class G(_GuardMixin, base):
        def __init__(self, guard_until_lv=6, guard_lead=2, guard_chump_at=4, **kw):
            kw.setdefault("name", nm)
            super().__init__(**kw)
            self.guard_until_lv, self.guard_lead, self.guard_chump_at = guard_until_lv, guard_lead, guard_chump_at
    G.__name__ = "Guard" + base.__name__
    return G


PROFILES["g_ctl"] = _guard(ControlAI, "g_ctl")
PROFILES["g_trade"] = _guard(TradeAI, "g_trade")
PROFILES["g_def"] = _guard(HeuristicAI, "g_def")
PROFILES["mf_g"] = _guard(MFTradeAI, "mf_g")


# ====================================================================== シールドを守るブロッカー運用（コントロール共通）
class _KeepBlockersMixin:
    """コントロール: ブロッカーは守りに残す。攻撃に使ってレストすると、相手ターンにブロックできない。
    ・プレイヤー攻撃: このターンに勝てる / 相手の耐久2以下 / 相手の場が空で自分の耐久に余裕 のときだけ
    ・ユニット攻撃: 無傷で倒せて、攻撃後も相手の攻撃回数を受けきれるブロッカーが残るときだけ"""
    keep_blockers = True

    def _threat_after(self, opp, killed=None):
        n = sum(1 for x in opp.units if x.ap > 0 and x is not killed)
        return n + (1 if len(opp.hand) >= 2 else 0)        # 次のターンにリンクで来る1体を見込む

    def _blocker_may_attack(self, g, p, u, opp, target):
        if not (self.keep_blockers and u.kw("blocker")):
            return True
        if self.can_win_now(g, p, opp):
            return True
        others = sum(1 for x in p.units if x is not u and x.kw("blocker") and not x.rested)
        if target is None:
            if self._durability(opp) <= 2:
                return True
            return not opp.units and self._durability(p) >= 3   # 人間の棋譜: 盤面が空なら全員で殴る
        survives = target.ap < u.hp or (u.kw("first_strike") and not target.kw("first_strike"))
        if not (survives and self.atk_ap(u) >= target.hp):
            return False
        if not getattr(self, "keep_strict", False):
            return True          # 無傷で倒せるなら交換する（相手の攻め手が1つ減る）
        return others >= self._threat_after(opp, target) or self._durability(p) >= 6

    def _should_hit_player(self, g, p, u, opp):
        if not self._blocker_may_attack(g, p, u, opp, None):
            return False
        return super()._should_hit_player(g, p, u, opp)

    def _pick_unit_target(self, u, opp, g=None):
        t = super()._pick_unit_target(u, opp, g)
        if t is not None and g is not None and not self._blocker_may_attack(g, g.players[g.active], u, opp, t):
            t = None
        if t is None and g is not None:
            t = self._human_trade(g, u, opp)
        return t

    # ---- 人間の棋譜（2026-11-11）から: 相打ちで取りに行く2つの場面
    @staticmethod
    def _is_threat(t):
        """相手の主力: リンク中 / ブロックされない攻撃ができる / AP5以上"""
        if t.is_link or t.ap >= 5 or t.kw("high_maneuver"):
            return True
        pl = t.pilot
        return pl is not None and any(e.get("flag") == "high_maneuver" for e in pl.effects)

    def _human_trade(self, g, u, opp):
        if not getattr(self, "human_trade", True):
            return None
        weak = u.hp <= 1                       # 残りHP1のブロッカーは守りの役に立たない
        best, best_v = None, -1.0
        for t in opp.units:
            if not (t.rested or g.can_target_active(u, t)) or g.untargetable(t, opp):
                continue
            if self.atk_ap(u) < t.hp or t.ap <= 0:
                continue
            if self._is_threat(t) and t.value() >= 0.6 * u.value():
                v = t.value() + 3
            elif weak:
                v = t.value()
            else:
                continue
            if v > best_v:
                best, best_v = t, v
        return best


def _keep(base, nm):
    class K(_KeepBlockersMixin, base):
        def __init__(self, **kw):
            kw.setdefault("name", nm)
            super().__init__(**kw)
    K.__name__ = "Keep" + base.__name__
    return K


for _nm in ["control", "trade", "mf", "mf_t", "g_ctl", "g_trade", "g_def", "mf_g"]:
    PROFILES[_nm + "_k"] = _keep(PROFILES[_nm], _nm + "_k")
PROFILES["default_k"] = _keep(HeuristicAI, "default_k")


# ====================================================================== 守りのブロック（コントロール用）
class _DefendMixin:
    """シールドを守るブロック判断:
    ・ブロッカーが生き残るなら必ずブロック（タダでシールドを守れる）
    ・倒せるなら相打ちでもブロック（相手の攻め手を減らす）
    ・このターンの残り攻撃で負ける/耐久が残り攻撃数以下 → 安いユニットで身代わり
    ・耐久3以下なら、自分より価値の高い攻撃者には身代わりブロック"""
    def choose_blocker(self, g, p, attacker, target, cands):
        if target is not None:
            return super().choose_blocker(g, p, attacker, target, cands)
        fs = lambda b: b.kw("first_strike") and not attacker.kw("first_strike") and b.ap >= attacker.hp
        surv = [b for b in cands if attacker.ap < b.hp or fs(b)]
        kill_surv = [b for b in surv if b.ap >= attacker.hp]
        if kill_surv: return min(kill_surv, key=Unit.value)
        if surv: return min(surv, key=Unit.value)
        trades = [b for b in cands if b.ap >= attacker.hp and attacker.value() >= b.value() - 1.0]
        if trades: return min(trades, key=Unit.value)
        opp = g.opp(p)
        rest = sum(1 for u in opp.units if u is not attacker and g.can_attack(u))
        dur = self._durability(p)
        cheap = min(cands, key=Unit.value)
        if dur <= rest + 1:              # このターン中に削り切られる
            return cheap
        if dur <= 3 and attacker.value() >= cheap.value():
            return cheap
        return super().choose_blocker(g, p, attacker, target, cands)


def _defend(base, nm):
    class D(_DefendMixin, base):
        def __init__(self, **kw):
            kw.setdefault("name", nm)
            super().__init__(**kw)
    D.__name__ = "Def" + base.__name__
    return D


for _nm in ["control", "trade", "mf", "mf_t", "g_ctl", "g_trade", "g_def", "mf_g"]:
    PROFILES[_nm + "_d"] = _defend(PROFILES[_nm], _nm + "_d")
    PROFILES[_nm + "_kd"] = _defend(PROFILES[_nm + "_k"], _nm + "_kd")


try:
    import ai_search  # noqa: F401,E402  ターン内探索AI（mf_s など）
except Exception as _e:  # noqa: BLE001
    print("ai_search 読み込み失敗:", _e)


# ====================================================================== 人間の棋譜（2026-11-14）: アグロ側
class _KillLinkMixin:
    """相手のリンクユニット（パイロット付きの主力）がレストしていて倒せるなら、相打ちでも落とす。"""
    kill_link = True
    kill_link_ratio = 1.0

    def _pick_unit_target(self, u, opp, g=None):
        t = super()._pick_unit_target(u, opp, g)
        if t is not None or g is None or not self.kill_link:
            return t
        p = g.players[g.active]
        if self.can_win_now(g, p, opp):
            return None
        best = None
        for x in opp.units:
            if not x.is_link or not self._targetable(g, u, x) or self.atk_ap(u) < x.hp:
                continue
            if x.value() >= self.kill_link_ratio * u.value() and (best is None or x.value() > best.value()):
                best = x
        return best


class AggroHAI(_KillLinkMixin, AggroAI):
    def __init__(self, **kw):
        kw.setdefault("face_trade_min", 4.0)
        kw.setdefault("name", "aggro2_h")
        for k in ("kill_link", "kill_link_ratio"):
            if k in kw:
                setattr(self, k, kw.pop(k))
        super().__init__(**kw)


PROFILES["aggro2_h"] = AggroHAI
try:
    ai_search._searchify("aggro2_h", "aggro2_h_s")
except Exception as _e:  # noqa: BLE001
    print("aggro2_h_s 登録失敗:", _e)
try:
    ai_search._searchify("mf_t_kd", "mf_kd_s", w_fuel=0.8, s_opp_turn=True)
except Exception as _e:  # noqa: BLE001
    print("mf_kd_s 登録失敗:", _e)
