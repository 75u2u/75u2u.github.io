"""人が操作して AI と対戦するための進行役。

エンジンは「AI に判断を尋ねる」作りなので、人の判断が必要な所では Need 例外で一度中断し、
答えが届いたら直前の保存局面からやり直す（同じ乱数で同じ進行になる）。
"""
import copy, json, random
import sim, engine, fastclone
from engine import Game
from ai import make_ai, PROFILES, HeuristicAI

END = {"kind": "end"}


class Need(Exception):
    def __init__(self, q):
        self.q = q


class HumanAI(HeuristicAI):
    """人の判断を queue から順に取り出す。足りなくなったら Need を投げる。"""

    def __init__(self):
        super().__init__(name="human")
        self.queue, self.pos, self.sess = [], 0, None

    def _ask(self, g, q):
        if self.pos < len(self.queue):
            self.pos += 1
            return self.queue[self.pos - 1]
        q["view"] = view(g, self.sess)
        q["log"] = self.sess._fmt(g.logs[self.sess.sent:])   # 質問までの経過（確定前なので既読位置は進めない）
        raise Need(q)

    def mulligan(self, g, p):
        return bool(self._ask(g, {"kind": "mulligan", "text": "最初の手札です。引き直しますか？",
                                  "options": [{"v": False, "label": "この手札で始める"}, {"v": True, "label": "引き直す"}]}))

    def main_phase(self, g, p):      # 人のメインフェイズは Session 側で1手ずつ進める
        return

    def choose_blocker(self, g, p, attacker, target, cands):
        opts = [{"v": None, "label": "ブロックしない"}] + [{"v": p.units.index(b), "label": f"{b.card.name}（{b.ap}/{b.hp}）でブロック"} for b in cands]
        tgt = "プレイヤー" if target is None else f"{target.card.name}（{target.ap}/{target.hp}）"
        v = self._ask(g, {"kind": "block", "text": f"相手の {attacker.card.name}（{attacker.ap}/{attacker.hp}）が {tgt} を攻撃。", "options": opts})
        return None if v is None else p.units[v]

    def choose_discard(self, g, p, prefer_sm=False):
        opts = [{"v": i, "label": c.name} for i, c in enumerate(p.hand)]
        v = self._ask(g, {"kind": "discard", "text": "捨てるカードを1枚選んでください。", "options": opts})
        return p.hand[v]

    def accept_optional(self, g, p, kind, target, cost):
        what = {"bounce": f"手札を{cost}枚捨てて {target.card.name if target is not None else '対象'} を手札に戻す", "pay_then": "追加コストを払って効果を使う"}.get(kind, "任意の効果を使う")
        return bool(self._ask(g, {"kind": "optional", "text": what + "？", "options": [{"v": True, "label": "使う"}, {"v": False, "label": "使わない"}]}))


def _card(c):
    return {"id": c.id, "name": c.name, "type": c.type, "lv": c.level, "cost": c.cost, "ap": c.ap, "hp": c.hp, "color": c.color}


def _unit(g, u):
    kws = [k for k in ("blocker", "breach", "repair", "first_strike", "high_maneuver", "support", "suppression") if u.kw(k)]
    return {"id": u.card.id, "name": u.card.name, "color": u.card.color, "lv": u.card.level, "ap": u.ap, "hp": u.hp, "rested": bool(u.rested), "link": bool(u.is_link),
            "pilot": u.pilot.name if u.pilot is not None else None, "pilot_id": u.pilot.id if u.pilot is not None else None,
            "kw": kws, "new": u.deployed_turn == g.turn}


def view(g, sess):
    me = sess.me if sess else 0
    out = {"turn": (g.turn + 1) // 2, "active": g.active, "me": me, "winner": g.winner, "sides": []}
    for p in g.players:
        s = {"shields": len(p.shields), "base": ({"name": p.base.card.name, "hp": p.base.hp, "id": p.base.card.id} if p.base else None),
             "level": p.level, "avail": p.avail, "hand_n": len(p.hand), "deck": len(p.deck), "trash": len(p.trash),
             "units": [_unit(g, u) for u in p.units]}
        if p.idx == me:
            s["hand"] = [dict(_card(c), pay=bool(g.can_pay(p, c))) for c in p.hand]
        out["sides"].append(s)
    return out


class Session:
    def __init__(self, deck, opp, opp_ai, seed, first):
        self.me = 0
        self.A = [sim._POOL[x] for x in sim.expand(deck)]
        self.B = [sim._POOL[x] for x in sim.expand(opp)]
        self.opp_ai = opp_ai if opp_ai in PROFILES else "default"
        self.seed, self.first = int(seed), int(first)
        self.human = HumanAI(); self.human.sess = self
        self.g = None          # 確定した局面（人のメインフェイズ、行動待ち）
        self.pending = None    # やり直し用: (種類, 行動)
        self.answers = []      # いま進めている区間での人の答え
        self.setup_answers = []
        self.sent = 0

    # ---- 局面の保存と復元
    def _fork(self):
        h = fastclone.clone(self.g)
        h.logs = list(self.g.logs); h.verbose = True
        self.human.queue, self.human.pos = list(self.answers), 0
        h.ais = [self.human, copy.deepcopy(self.g.ais[1])]
        return h

    def _run(self, kind, act):
        """1区間を進める。人の判断が要るなら質問を返し、局面は元のまま。"""
        self.pending = (kind, act)
        try:
            if kind == "setup":
                h = Game(list(self.A), list(self.B), self.human, make_ai(self.opp_ai), seed=self.seed, first=self.first, verbose=True)
                self.human.queue, self.human.pos = list(self.answers), 0
                h.setup()
                if h.active != self.me:
                    self._opp_turn(h)
                self._my_start(h)
            elif kind == "act":
                h = self._fork()
                self._apply(h, act)
            else:   # end
                h = self._fork()
                p = h.players[self.me]
                h.end_phase(p); h.active = 1 - h.active
                if h.winner is None:
                    self._opp_turn(h)
                if h.winner is None:
                    self._my_start(h)
        except Need as n:
            return {"ask": n.q}
        self.g, self.pending, self.answers = h, None, []
        return self._state()

    def _opp_turn(self, h):
        h.turn += 1
        q = h.players[1 - self.me]
        h.log(f"────── ターン{(h.turn + 1) // 2}：相手の番 ──────")
        h.start_phase(q)
        if h.winner is None:
            h.ais[q.idx].main_phase(h, q)
        if h.winner is None:
            h.end_phase(q)
        h.active = 1 - h.active

    def _my_start(self, h):
        if h.winner is not None or h.turn >= h.cfg["max_turns"]:
            return
        h.turn += 1
        h.log(f"────── ターン{(h.turn + 1) // 2}：あなたの番 ──────")
        h.start_phase(h.players[self.me])

    # ---- 行動
    def actions(self):
        g = self.g
        if g is None or g.winner is not None:
            return []
        p, o = g.players[self.me], g.players[1 - self.me]
        out = []
        for i, c in enumerate(p.hand):
            if not g.can_pay(p, c):
                continue
            if c.type == "unit" and len(p.units) < g.cfg["max_units"]:
                out.append({"kind": "unit", "hand": i, "label": "配備"})
            elif c.type == "base":
                out.append({"kind": "base", "hand": i, "label": "ベースを配備"})
            elif c.type == "command" and not c.keywords.get("action_only"):
                out.append({"kind": "command", "hand": i, "label": "コマンドを使う"})
            if c.type == "pilot" or c.pilot_name:
                for j, u in enumerate(p.units):
                    if u.pilot is None and not u.kw("no_pair") and not u.kw("no_pilot"):
                        link = engine.link_ok(u.card, c)
                        out.append({"kind": "pilot", "hand": i, "unit": j, "label": f"{u.card.name} にペアリング" + ("（リンク）" if link else "")})
        for j, u in enumerate(p.units):
            if not g.can_attack(u):
                continue
            out.append({"kind": "attack", "unit": j, "target": None, "label": "プレイヤーを攻撃"})
            for k, t in enumerate(o.units):
                if (t.rested or g.can_target_active(u, t)) and not g.untargetable(t, o):
                    out.append({"kind": "attack", "unit": j, "target": k, "label": f"{t.card.name}（{t.ap}/{t.hp}）を攻撃"})
        for (u, c, idx, e) in g.list_activations(p, "activate_main"):
            a = {"kind": "activate", "card": c.id, "idx": idx, "label": f"起動効果を使う（{c.name}）"}
            if u in p.units:
                a["unit"] = p.units.index(u)
            else:
                a["base"] = True
            out.append(a)
        return out

    def _apply(self, h, a):
        p, o = h.players[self.me], h.players[1 - self.me]
        k = a["kind"]
        if k == "attack":
            h.attack(p, p.units[a["unit"]], o.units[a["target"]] if a.get("target") is not None else None)
        elif k == "activate":
            for (u, c, idx, e) in h.list_activations(p, "activate_main"):
                same = (p.units.index(u) == a.get("unit")) if u in p.units else bool(a.get("base"))
                if c.id == a["card"] and idx == a["idx"] and same:
                    h.activate(p, u, e, c, idx)
                    break
        else:
            c = p.hand[a["hand"]]
            if k == "unit": h.play_unit(p, c)
            elif k == "base": h.play_base(p, c)
            elif k == "command": h.play_command(p, c)
            elif k == "pilot": h.pair_pilot(p, c, p.units[a["unit"]])

    # ---- 外から呼ぶ
    def start(self):
        self.answers = []
        return self._run("setup", None)

    def act(self, i):
        acts = self.actions()
        if not (0 <= i < len(acts)):
            return self._state()
        self.answers = []
        return self._run("act", acts[i])

    def end_turn(self):
        self.answers = []
        return self._run("end", None)

    def answer(self, v):
        if self.pending is None:
            return self._state()
        self.answers.append(v)
        return self._run(*self.pending)

    def _fmt(self, lines):
        return [str(x).replace("P%d:" % self.me, "あなた:").replace("P%d:" % (1 - self.me), "相手:") for x in lines]

    def _newlog(self, g):
        new = self._fmt(g.logs[self.sent:])
        self.sent = len(g.logs)
        return new

    def _state(self):
        g = self.g
        over = g.winner is not None or g.turn >= g.cfg["max_turns"]
        return {"view": view(g, self), "actions": [] if over else self.actions(), "log": self._newlog(g),
                "over": over, "result": (None if g.winner is None else ("win" if g.winner == self.me else "lose")),
                "played": sorted(g.players[self.me].played) if over else None}


_S = None


def new_game(deck_json, opp_json, opp_ai, seed, first):
    global _S
    _S = Session(json.loads(deck_json), json.loads(opp_json), opp_ai, seed, first)
    return json.dumps(_S.start(), ensure_ascii=False)


def do(kind, arg_json):
    arg = json.loads(arg_json)
    r = _S.act(arg) if kind == "act" else _S.end_turn() if kind == "end" else _S.answer(arg)
    return json.dumps(r, ensure_ascii=False)
