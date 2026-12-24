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
        self.skip = -1       # このターンは【アクション】を聞かない

    def _ask(self, g, q):
        if self.pos < len(self.queue):
            self.pos += 1
            return self.queue[self.pos - 1]
        q["view"] = view(g, self.sess)
        q["frames"] = self.sess._frames(g)
        q["log"] = self.sess._fmt(g.logs[self.sess.sent:])   # 質問までの経過（確定前なので既読位置は進めない）
        raise Need(q)

    def mulligan(self, g, p):
        return bool(self._ask(g, {"kind": "mulligan", "text": "最初の手札です。引き直しますか？",
                                  "options": [{"v": False, "label": "この手札で始める"}, {"v": True, "label": "引き直す"}]}))

    def main_phase(self, g, p):      # 人のメインフェイズは Session 側で1手ずつ進める
        return

    def choose_blocker(self, g, p, attacker, target, cands):
        opts = [{"v": None, "label": "ブロックしない"}] + [{"v": p.units.index(b), "label": f"{b.card.name}（{b.ap}/{b.hp}）でブロック", "ref": _ref(g, b)} for b in cands]
        tgt = "プレイヤー" if target is None else f"{target.card.name}（{target.ap}/{target.hp}）"
        v = self._ask(g, {"kind": "block", "text": f"相手の {attacker.card.name}（{attacker.ap}/{attacker.hp}）が {tgt} にアタック。ブロックしますか？", "options": opts})
        return None if v is None else p.units[v]

    def choose_discard(self, g, p, prefer_sm=False, pool=None):
        opts = [{"v": i, "label": c.name, "card": c.id, "hand": i} for i, c in enumerate(p.hand) if pool is None or any(c is y for y in pool)]
        v = self._ask(g, {"kind": "discard", "text": "捨てるカードを1枚選んでください。", "options": opts})
        return p.hand[v]

    def ask_yes(self, g, p, c, text, yes, no):
        return bool(self._ask(g, {"kind": "optional", "text": f"{c.name}：{text}", "src": c.id, "options": [{"v": True, "label": yes}, {"v": False, "label": no}]}))

    def use_burst(self, g, p, c):
        if not any(e.get("trigger") == "burst" for e in c.effects):
            return True
        return self.ask_yes(g, p, c, "シールドから【バースト】が出ました。使いますか？", "バーストを使う", "使わない")

    # ---- アクションステップ（アタック中・ターン終了前）。使うかどうかは必ず人に聞く
    def _action(self, g, p, text):
        if self.skip == g.turn:
            return None
        L = []
        for i, c in enumerate(p.hand):
            if g.is_action(c) and g.can_pay(p, c) and _usable(g, p, c):
                L.append((c, {"hand": i, "id": c.id, "label": c.name}))
        for a in g.list_activations(p, "activate_action"):
            u, c, i, e = a
            L.append((("activate", *a), {"ref": _ref(g, u), "id": c.id, "label": f"{c.name} の起動効果"}))
        if not L:
            return None
        v = self._ask(g, {"kind": "action", "text": text, "options": [dict(o, v=k) for k, (_, o) in enumerate(L)] +
                          [{"v": None, "label": "使わない"}, {"v": "skip", "label": "このターンは使わない"}]})
        if v == "skip":
            self.skip = g.turn
        return L[v][0] if isinstance(v, int) else None

    def choose_action(self, g, p, attacker=None, target=None):
        if attacker is None:
            return self.choose_end_action(g, p)
        mine, f = attacker.owner is p, lambda u: f"{u.card.name}（{u.ap}/{u.hp}）"
        tgt = ("相手プレイヤー" if mine else "あなた") if target is None else f(target)
        return self._action(g, p, f"{'あなた' if mine else '相手'}の {f(attacker)} が {tgt} にアタック中です。【アクション】を使いますか？")

    def choose_end_action(self, g, p):
        return self._action(g, p, f"{'あなた' if g.active == p.idx else '相手'}のターンが終わる前です。【アクション】を使いますか？")

    def fx_optional(self, g, p, c, st):
        return bool(self._ask(g, {"kind": "optional", "text": f"{c.name}：効果を使いますか？", "src": c.id, "options": [{"v": True, "label": "使う"}, {"v": False, "label": "使わない"}]}))

    def fx_choose(self, g, p, c, L, n, text, opt):
        """効果の対象を選ぶ（n 個まで1つずつ聞く）"""
        out, rest = [], list(range(len(L)))
        for k in range(n):
            if not rest:
                break
            opts, seen = [], set()
            for i in rest:
                x = L[i]
                if isinstance(x, engine.Unit):
                    opts.append({"v": i, "label": ("自分" if x.owner is p else "相手") + f"：{x.card.name}（{x.ap}/{x.hp}）", "ref": _ref(g, x)})
                elif x.id not in seen:       # 同じカードが何枚あっても、候補には1つだけ出す
                    seen.add(x.id)
                    opts.append({"v": i, "label": x.name, "card": x.id})
            if opt:
                opts.append({"v": None, "label": "選ばない" if not out else "ここまで"})
            v = self._ask(g, {"kind": "target", "text": f"{c.name}：{text}を選んでください" + (f"（{k + 1}/{n}）" if n > 1 else "") + "。", "src": c.id, "options": opts})
            if v is None:
                break
            out.append(L[v])
            rest.remove(v)
        return out

    def fx_mode(self, g, p, c, modes):
        import fx
        nm = {"damage": "ダメージ", "destroy": "破壊", "rest": "レスト", "bounce_hand": "手札に戻す", "draw": "ドロー", "ex_resource": "リソース", "trash_hand": "トラッシュから回収", "recover": "回復", "buff": "AP上昇", "debuff_ap": "AP低下", "deploy_token": "トークン配備", "protect": "ダメージ軽減", "grant_flag": "能力付与"}
        def lab(S):
            t = next((s for s in S if s["op"] == "token"), None)
            return f"{t['k']['name']}（{t['k']['ap']}/{t['k']['hp']}）を出す" if t else "・".join(dict.fromkeys(nm.get(k, k) for k, _ in fx.kinds({"do": S}))) or "効果"
        return self._ask(g, {"kind": "mode", "text": f"{c.name}：使う効果を選んでください。", "src": c.id, "options": [{"v": i, "label": f"{i + 1}. {lab(S)}"} for i, S in enumerate(modes)]})

    def accept_optional(self, g, p, kind, target, cost):
        what = {"bounce": f"手札を{cost}枚捨てて {target.card.name if target is not None else '対象'} を手札に戻す", "pay_then": "追加コストを払って効果を使う"}.get(kind, "任意の効果を使う")
        return bool(self._ask(g, {"kind": "optional", "text": what + "？", "options": [{"v": True, "label": "使う"}, {"v": False, "label": "使わない"}]}))


def _usable(g, p, c):
    """いま使って何か起きる【アクション】か（対象がいないときは聞かない）"""
    import fx
    x = fx.X(g, p, None, c)
    for e in c.effects:
        if e.get("trigger") == "main" and fx.ok(x, e.get("if", ())):
            if not e.get("do") or any(fx.feasible(x, st) for st in e["do"]):
                return True
    return False


def _ref(g, u):
    """盤面のどのカードか {"s": 側, "i": ユニットの番号 or "b"（ベース）}"""
    for p in g.players:
        if u is p.base:
            return {"s": p.idx, "i": "b"}
        for i, x in enumerate(p.units):
            if x is u:
                return {"s": p.idx, "i": i}
    return None


def _card(c):
    return {"id": c.id, "name": c.name, "type": c.type, "lv": c.level, "cost": c.cost, "ap": c.ap, "hp": c.hp, "color": c.color}


def _unit(g, u):
    kws = [k for k in ("blocker", "breach", "repair", "first_strike", "high_maneuver", "support", "suppression") if u.kw(k)]
    return {"id": u.card.id, "name": u.card.name, "color": u.card.color, "lv": u.card.level, "ap": u.ap, "hp": u.hp, "rested": bool(u.rested), "link": bool(u.is_link),
            "pilot": u.pilot.name if u.pilot is not None else None, "pilot_id": u.pilot.id if u.pilot is not None else None,
            "dmg": u.damage, "kwv": {k: int(u.kw(k)) for k in kws}, "token": bool(u.card.keywords.get("token")), "kw": kws, "new": u.deployed_turn == g.turn}


def view(g, sess):
    me = sess.me if sess else 0
    out = {"turn": (g.turn + 1) // 2, "active": g.active, "me": me, "winner": g.winner, "sides": []}
    for p in g.players:
        s = {"shields": len(p.shields), "base": ({"name": p.base.card.name, "hp": p.base.hp, "id": p.base.card.id, "dmg": p.base.damage, "rested": bool(p.base.rested)} if p.base else None),
             "level": p.level, "avail": p.avail, "hand_n": len(p.hand), "deck": len(p.deck), "trash": len(p.trash),
             "units": [_unit(g, u) for u in p.units],
             "res": [p.res_active, p.res_rested, p.ex_res, p.ex_rest], "trash_ids": [c.id for c in p.trash]}
        if p.idx == me:
            s["hand"] = [dict(_card(c), pay=bool(g.can_pay(p, c))) for c in p.hand]
        out["sides"].append(s)
    a = getattr(g, "_attacker", None)
    if getattr(g, "_batt_on", False) and a is not None:
        r = _ref(g, a)
        if r:
            t = getattr(g, "_battling", None)
            out["atk"] = {"from": r, "to": _ref(g, t) if t is not None else None}
    return out


def enc(g, me, ev):
    """学習用に記録する局面: [数値, 手札, 自分の場, 相手の場]（tools/nn/gen.py の enc と同じ形）"""
    import ai_nn
    p, o = g.players[me], g.players[1 - me]
    f = lambda us: [[u.card.id, u.pilot.id if u.pilot else None, [round(x, 3) for x in ai_nn.dyn(u)],
                     None if u.card.id in sim._POOL else [round(x, 3) for x in ai_nn.static(u.card)]] for u in us]
    return [[round(x, 3) for x in ai_nn.glob(g, me, ev.s_eval(g, me))], [c.id for c in p.hand], f(p.units), f(o.units)]


ALT_AIS = ("aggro2", "default", "trade", "g_def")


def alternatives(g0, me, ev, human, opp_ai):
    """人のターン開始時の局面から AI に同じターンを指させ、違う結果になったターン終了時の局面を集める。
    「人が選んだ終わり方 ＞ AI の終わり方」という比べ方の教材にする"""
    out, seen = [], {json.dumps(human)}
    for nm in ALT_AIS:
        try:
            h = fastclone.clone(g0)
            h.logs, h.verbose, h._fr = [], False, None
            ais = [None, None]; ais[me], ais[1 - me] = make_ai(nm), make_ai(opp_ai)
            h.ais = ais
            p = h.players[me]
            ais[me].main_phase(h, p)
            if h.winner is None: h.end_phase(p)
            if h.winner is not None: continue
            e = enc(h, me, ev); k = json.dumps(e)
        except Exception:   # noqa: BLE001  教材作りの失敗で対戦を止めない
            continue
        if k not in seen:
            seen.add(k); out.append(e)
    return out


class Session:
    def __init__(self, deck, opp, opp_ai, seed, first, my_ai="default"):
        base = lambda n: n.rsplit("_", 1)[0] if n.rsplit("_", 1)[-1] in ("s", "N", "K", "X", "L", "C") else n
        self.ev = make_ai((base(my_ai) if base(my_ai) + "_s" in PROFILES else "default") + "_s")     # 局面の数値化に使う評価
        self.opp_base = base(opp_ai) if base(opp_ai) in PROFILES else "default"
        self.rec, self._new, self.turn0 = [], [], None        # 棋譜（学習用）: 確定分・この区間の分・人のターン開始時の局面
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
        self.skip = -1         # 確定した「このターンは使わない」
        self.memo = []         # いま進めている区間で、相手の AI が考えた結果（やり直しで考え直さない）

    def _prep(self, ai):
        self.human.queue, self.human.pos, self.human.skip = list(self.answers), 0, self.skip
        ai._memo, ai._mi = self.memo, 0
        return ai

    # ---- 局面の保存と復元
    def _fork(self):
        h = fastclone.clone(self.g)
        h.logs = list(self.g.logs); h.verbose = True; self._film(h)
        self.g.ais[1]._memo = None
        h.ais = [self.human, self._prep(copy.deepcopy(self.g.ais[1]))]
        return h

    def _film(self, h):
        """できごとごとの盤面を残し、画面で1手ずつ見せられるようにする"""
        self.film = {}
        def shot(g):
            self.film[len(g.logs) - 1] = view(g, self)
        h._fr = shot

    def _frames(self, g):
        return [{"l": self._fmt([g.logs[i]])[0], "v": self.film[i]} for i in range(self.sent, len(g.logs)) if i in self.film]

    def _run(self, kind, act):
        """1区間を進める。人の判断が要るなら質問を返し、局面は元のまま。"""
        self.pending, self._new = (kind, act), []
        try:
            if kind == "setup":
                h = Game(list(self.A), list(self.B), self.human, self._prep(make_ai(self.opp_ai)), seed=self.seed, first=self.first, verbose=True)
                self._film(h)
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
                h.end_phase(p); self._note(h, self.me); h.active = 1 - h.active
                if h.winner is None:
                    self._opp_turn(h)
                if h.winner is None:
                    self._my_start(h)
        except Need as n:
            return {"ask": n.q}
        for t in self._new:
            if t["who"] == self.me and self.turn0 is not None:
                t["alt"] = alternatives(self.turn0, self.me, self.ev, t["s"], self.opp_base)
        self.rec += self._new
        if kind != "act":
            self.turn0 = fastclone.clone(h) if h.winner is None else None
        self.g, self.pending, self.answers, self.memo, self.skip = h, None, [], [], self.human.skip
        return self._state()

    def _note(self, h, who):
        """ターン終了時の局面を、両者の側から記録する"""
        if h.winner is None:
            self._new.append({"t": h.turn, "who": who, "s": enc(h, self.me, self.ev), "o": enc(h, 1 - self.me, self.ev)})

    def _kifu(self, g):
        if g.winner is None or not self.rec:
            return None
        n = lambda L: {i: k for i, k in __import__("collections").Counter(c.id for c in L).items()}
        return {"v": 1, "win": int(g.winner == self.me), "first": int(g.first == self.me), "turn": (g.turn + 1) // 2, "opp_ai": self.opp_ai, "deck": n(self.A), "opp": n(self.B), "turns": self.rec}

    def _opp_turn(self, h):
        h.turn += 1
        q = h.players[1 - self.me]
        h.log(f"────── ターン{(h.turn + 1) // 2}：相手の番 ──────")
        h.start_phase(q)
        if h.winner is None:
            h.ais[q.idx].main_phase(h, q)
        if h.winner is None:
            h.end_phase(q)
        self._note(h, q.idx)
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
                    if u.pilot is None and not u.kw("no_pair") and g.can_pay(p, c, u):
                        link = engine.link_ok(u.card, c)
                        out.append({"kind": "pilot", "hand": i, "unit": j, "link": bool(link), "label": f"{u.card.name} にセット" + ("（リンク）" if link else "")})
        for j, u in enumerate(p.units):
            if not g.can_attack(u):
                continue
            if not u.kw("no_face") and not g.rush_only(u):
                out.append({"kind": "attack", "unit": j, "target": None, "label": "相手プレイヤーにアタック"})
            for k, t in enumerate(o.units):
                if (t.rested or g.can_target_active(u, t)) and not g.untargetable(t, o):
                    out.append({"kind": "attack", "unit": j, "target": k, "label": f"{t.card.name}（{t.ap}/{t.hp}）にアタック"})
        for j, u in enumerate(p.units):
            if u.kw("support") and not u.rested:
                for k, t in enumerate(p.units):
                    if t is not u:
                        out.append({"kind": "support", "unit": j, "to": k, "label": f"援護：{t.card.name} をAP+{u.kw('support')}"})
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
        elif k == "support":
            h.support(p, p.units[a["unit"]], p.units[a["to"]])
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
        self.answers, self.memo = [], []
        return self._run("setup", None)

    def act(self, i):
        acts = self.actions()
        if not (0 <= i < len(acts)):
            return self._state()
        self.answers, self.memo = [], []
        return self._run("act", acts[i])

    def end_turn(self):
        self.answers, self.memo = [], []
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
        fr = self._frames(g)
        return {"frames": fr, "view": view(g, self), "actions": [] if over else self.actions(), "log": self._newlog(g),
                "over": over, "result": (None if g.winner is None else ("win" if g.winner == self.me else "lose")),
                "kifu": self._kifu(g) if over else None,
                "played": sorted(g.players[self.me].played) if over else None}


_S = None


def new_game(deck_json, opp_json, opp_ai, seed, first, my_ai="default"):
    global _S
    _S = Session(json.loads(deck_json), json.loads(opp_json), opp_ai, seed, first, my_ai or "default")
    return json.dumps(_S.start(), ensure_ascii=False)


def do(kind, arg_json):
    arg = json.loads(arg_json)
    r = _S.act(arg) if kind == "act" else _S.end_turn() if kind == "end" else _S.answer(arg)
    return json.dumps(r, ensure_ascii=False)
