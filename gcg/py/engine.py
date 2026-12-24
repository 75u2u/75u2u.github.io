"""ガンダムカードゲーム(GCG) 簡易ルールエンジン。

実装範囲は README 参照。ルール上の解釈が分かれる箇所は DEFAULT_CFG で切り替え可能にしている。
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field

DEFAULT_CFG = {
    "deck_size": 50,
    "resource_deck": 10,
    "hand_start": 5,
    "shields": 6,
    "ex_base_hp": 3,
    "max_units": 6,
    "hand_limit": 10,
    "max_turns": 40,             # 両者合計ターン数の上限（超えたら引き分け）
    "first_player_draws": True,  # 先攻1ターン目にドローするか（公式ルールで要確認）
    "second_player_ex_resource": 1,
    "max_copies": 4,
    "max_colors": 2,
    "max_resources": 15,
}


# ---------------------------------------------------------------- カード定義
@dataclass(eq=False)
class CardDef:
    id: str
    name: str
    type: str            # unit / pilot / command / base
    color: str
    level: int
    cost: int
    ap: int = 0
    hp: int = 0
    keywords: dict = field(default_factory=dict)  # blocker, repair, breach, first_strike, high_maneuver, suppression, support
    traits: list = field(default_factory=list)
    link: list = field(default_factory=list)      # リンク条件（パイロット名 or 特徴）
    also_named: list = field(default_factory=list)  # 別名としても扱う（プルトゥエルブ＝マリーダ・クルス）
    pilot_name: str = ""
    pilot_ap: int = 0
    pilot_hp: int = 0
    effects: list = field(default_factory=list)
    origin: object = None      # 別カードとして場に出たときの元カード（破壊時はこちらがトラッシュへ）
    static: list = field(default_factory=list)      # 常在効果（fx.py が解釈）

    def __post_init__(self):
        fx.prep(self)

    def __repr__(self):
        return f"{self.id}:{self.name}"


_CARD_FIELDS = {"id", "name", "type", "color", "level", "cost", "ap", "hp", "keywords", "traits", "link", "also_named",
                "pilot_name", "pilot_ap", "pilot_hp", "effects", "static"}


def load_pool(path: str) -> dict[str, CardDef]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    pool = {}
    for d in data["cards"]:
        d = dict(d)
        pilot = d.pop("pilot", None)
        if pilot:
            d["pilot_name"] = pilot.get("name", d["name"])
            d["pilot_ap"] = pilot.get("ap", 0)
            d["pilot_hp"] = pilot.get("hp", 0)
        d = {k: v for k, v in d.items() if k in _CARD_FIELDS}
        pool[d["id"]] = CardDef(**d)
    return pool


_TOKENS: dict = {}


def token_card(name, ap, hp, traits=(), keywords=None, ctype="unit"):
    key = (name, ap, hp, tuple(traits), tuple(sorted((keywords or {}).items())), ctype)
    if key not in _TOKENS:
        kw = {"token": 1, **(keywords or {})}
        _TOKENS[key] = CardDef(id=f"TOKEN:{name}", name=name, type=ctype, color="none",
                               level=0, cost=0, ap=ap, hp=hp, keywords=kw, traits=list(traits))
    return _TOKENS[key]


# ---------------------------------------------------------------- 場のカード
def link_ok(unit_card, pilot) -> bool:
    """3-2-6-4: リンク条件［xyz］はパイロット名に xyz を含めば満たす。特徴指定は特徴の一致で判定。"""
    if pilot is None:
        return False
    names = [pilot.pilot_name or pilot.name] + list(getattr(pilot, "also_named", ()) or ())
    return any(any(l in n for n in names) or l in pilot.traits for l in unit_card.link)


class Unit:
    """バトルエリアのユニット／シールドエリアのベース共通。"""
    __slots__ = ("card", "damage", "rested", "pilot", "deployed_turn", "temp_ap", "dr_turn", "flags", "owner", "paired_turn", "mods")

    def __init__(self, card: CardDef, turn: int, owner=None):
        self.owner = owner
        self.card = card
        self.damage = 0
        self.rested = False
        self.pilot: CardDef | None = None
        self.deployed_turn = turn
        self.temp_ap = 0
        self.dr_turn = 0               # このターン、受けるダメージの軽減量
        self.paired_turn = -1          # パイロットをペアしたターン
        self.mods: list = []           # 一時効果 (種類, 中身, 期限 "turn"/"battle"/"start")
        self.flags: set[str] = set()   # ターン中の一時フラグ（例: draw_on_destroy）

    @property
    def ap(self):
        v = self.card.ap + (self.pilot.pilot_ap if self.pilot is not None else 0) + self.temp_ap
        for m in self.mods:
            if m[0] == "ap": v += m[1]
        o = self.owner
        if o is not None and o.game is not None and (self.card.st_self or self.pilot is not None or self.mods or "ap" in o.game._aura):
            v += fx.stat(self, "ap")
        return v if v > 0 else 0

    @property
    def max_hp(self):
        v = self.card.hp + (self.pilot.pilot_hp if self.pilot is not None else 0)
        o = self.owner
        if o is not None and o.game is not None and (self.card.st_self or self.pilot is not None or self.mods or "hp" in o.game._aura):
            v += fx.stat(self, "hp")
        return v

    @property
    def hp(self):
        return self.max_hp - self.damage

    @property
    def is_link(self):
        p = self.pilot
        return link_ok(self.card, p)

    def kw(self, k, default=0):
        if k in self.flags:              # ターン中に付与されたもの
            return 1
        v = self.card.keywords.get(k, 0)
        add = k in fx.ADD
        for m in self.mods:
            if m[0] == "kw" and m[1][0] == k:
                v = v + m[1][1] if add else max(v, m[1][1])
        o = self.owner
        if o is not None and o.game is not None:
            q = "kw:" + k
            if self.card.st_self or self.pilot is not None or self.mods or q in o.game._aura or k == "first_strike":
                n = fx.stat(self, q)
                if n: v = v + n if add else max(v, n)
        return v

    def value(self):
        return (self.card.cost * 2 + self.ap + self.hp
                + (2 if self.kw("blocker") else 0) + (1 if self.pilot else 0))

    def __repr__(self):
        s = f"{self.card.name}({self.ap}/{self.hp}"
        if self.pilot:
            s += f"+{self.pilot.pilot_name}"
        return s + (",R)" if self.rested else ")")


class Player:
    def __init__(self, idx, deck, rng, cfg):
        self.idx = idx
        self.deck = list(deck)
        rng.shuffle(self.deck)
        self.hand: list[CardDef] = []
        self.trash: list[CardDef] = []
        self.exile: list[CardDef] = []
        self.shields: list[CardDef] = []
        self.units: list[Unit] = []
        self.base: Unit | None = None
        self.res_active = 0
        self.res_rested = 0
        self.ex_res = 0
        self.ex_rest = 0
        self.res_deck = cfg["resource_deck"]
        self.game = None
        self.sm_turn = -1        # 〔必殺技〕コマンドのメインを使ったターン
        self.seen: set[str] = set()   # 手札に入ったカードID（カード別勝率分析用）
        self.once: set = set()         # 13-2-13: 【1ターンに1回】を使った (カード, 効果番号)
        self.stats: dict = {}          # 分析用カウンタ
        self.played: set[str] = set()
        self.tl: dict = {}             # このターンの出来事（支払い・コマンド使用など）
        self.area: tuple = ()          # このバトル中、シールドエリアがダメージを受けない相手の条件
        self.pair_self = None          # コマンドを使ったあと、パイロットとしてペアする相手の条件

    @property
    def level(self):
        return self.res_active + self.res_rested + self.ex_res + self.ex_rest

    @property
    def avail(self):
        return self.res_active + self.ex_res


# ---------------------------------------------------------------- ゲーム
class Game:
    def __init__(self, deck0, deck1, ai0, ai1, seed=0, first=0, cfg=None, verbose=False):
        self.cfg = {**DEFAULT_CFG, **(cfg or {})}
        self.rng = random.Random(seed)
        self.players = [Player(0, deck0, self.rng, self.cfg), Player(1, deck1, self.rng, self.cfg)]
        for pl in self.players:
            pl.game = self
        self.ais = [ai0, ai1]
        self.first = first
        self.active = first
        self.turn = 0
        self.winner: int | None = None
        self.verbose = verbose
        self.logs: list[str] = []
        self._batt_on, self._attacker, self._battling, self._redirect = False, None, None, None
        fx.game_index(self)

    # --- utils
    def opp(self, p: Player) -> Player:
        return self.players[1 - p.idx]

    _fr = None

    def log(self, msg):
        if self.verbose:
            self.logs.append(f"T{self.turn:02d} P{self.active}: {msg}")
            if self._fr is not None:
                self._fr(self)          # 対戦画面用: このできごとの時点の盤面を残す

    def check_rules(self):
        """11-2: ルール処理（敗北判定）。デッキが0枚のプレイヤーは敗北。"""
        if self.turn > 0 and self.winner is None:
            for q in self.players:
                if not q.deck:
                    self.lose(q, "デッキ0枚")
                    return

    def lose(self, p: Player, why=""):
        if self.winner is None:
            self.winner = 1 - p.idx
            self.log(f"P{p.idx} 敗北 {why}")

    def can_pay(self, p: Player, c: CardDef, unit=None):
        if "cost" not in c.st_self:
            return p.level >= c.level and p.avail >= c.cost
        for u in ([unit] if unit is not None else [None] + (p.units if c.pilot_name else [])):
            lv, co, alt = fx.cost_of(self, p, c, "hand", u)
            if p.level >= lv and p.avail >= co:
                return True
            if alt is not None and p.level >= alt["set_lv"] and p.avail >= alt["set_cost"]:
                return True
        return False

    def pay_card(self, p: Player, c: CardDef, unit=None):
        """手札から使うコストを支払う（軽減・代わりの支払いを含む）"""
        if "cost" not in c.st_self:
            return self.pay(p, c.cost)
        lv, co, alt = fx.cost_of(self, p, c, "hand", unit)
        if alt is not None and not (p.level >= lv and p.avail >= co):
            x = fx.X(self, p, None, c)
            a = alt["alt"]
            if "destroy" in a:
                T = fx.pool(x, {**a["destroy"], "side": "me"})
                t = fx.pick(self, p, c, T, lambda: min(T, key=Unit.value), "コストの代わりに破壊する自分のユニット")
                self.destroy_unit(p, t, ("fx", p, c))
            else:
                H = [h for h in p.hand if h is not c and fx.cmatch(a["discard"], h)]
                h = fx.pick(self, p, c, H, lambda: min(H, key=lambda h: h.cost), "コストの代わりに捨てるカード")
                p.hand.remove(h)
                p.trash.append(h)
            co = alt["set_cost"]
        return self.pay(p, co)

    def pay(self, p: Player, cost: int):
        cost = max(0, cost)
        use = min(cost, p.res_active)
        p.res_active -= use
        p.res_rested += use
        exiled = min(cost - use, p.ex_res)
        p.ex_res -= exiled        # EXリソースは使用すると除外
        for _ in range(exiled):
            fx.emit(self, "ex_spent", p)
        return exiled

    def add_ex(self, p: Player, n=1, rested=False):
        """EXリソースを置く（公式Q&A Q19: 5枚まで、リソースは合計15枚まで）"""
        for _ in range(n):
            if p.ex_res + p.ex_rest < 5 and p.level < self.cfg["max_resources"]:
                if rested:
                    p.ex_rest += 1       # レスト状態で置かれたEXリソース（次の自分のターンから使える）
                else:
                    p.ex_res += 1
                fx.emit(self, "ex", p)

    def fx_paid(self, p: Player, n: int, u=None):
        """自軍ユニット・ベースの効果でコストを支払った"""
        if n > 0:
            p.tl["paid"] = p.tl.get("paid", 0) + n
            if u is not None:
                p.tl["paid_by"] = tuple(p.tl.get("paid_by", ())) + ((n, id(u), tuple(u.card.traits)),)
            fx.emit(self, "paid", p, n=n)

    def fx_draw(self, p: Player, n=1):
        """効果によるドロー"""
        if n > 0:
            self.draw(p, n)
            p.tl["drew"] = True
            fx.emit(self, "fx_draw", p)

    @staticmethod
    def untargetable(t: Unit, owner) -> bool:
        """「攻撃対象に選べない」効果を受けているか"""
        return fx.flag(t, "no_target")

    @staticmethod
    def can_target_active(u: Unit, t: Unit) -> bool:
        """アクティブな敵ユニットを攻撃対象にできるか"""
        return fx.can_aim(u, t)

    def rush_only(self, u: Unit):
        """配備したターンで、レスト中の敵ユニットだけを攻撃できる状態か"""
        return u.deployed_turn == self.turn and not u.is_link and "rush_all" not in u.flags and fx.flag(u, "rush")

    def can_attack(self, u: Unit):
        if u.rested or "no_attack" in u.flags or u.card.keywords.get("no_attack"):
            return False
        if u.deployed_turn == self.turn and not u.is_link and "rush_all" not in u.flags:
            if not (fx.flag(u, "rush") and any(t.rested and not self.untargetable(t, t.owner) for t in self.players[1 - u.owner.idx].units)):
                return False
        # 公式Q&A Q34: AP0でも攻撃できる（意味があるのは攻撃時の効果を持つときだけ）
        if u.ap <= 0 and not any(e.get("trigger") == "attack" for c in fx._cards(u) for e in c.effects):
            return False
        return not fx.flag(u, "no_attack")

    # --- 進行
    def setup(self):
        c = self.cfg
        self.opening = {}      # 分析用: {プレイヤー: (最初の5枚, 引き直したか, キープした5枚)}
        for i, p in enumerate(self.players):
            self.draw(p, c["hand_start"])
            first5 = [x.id for x in p.hand]
            mull = self.ais[i].mulligan(self, p)
            self.opening[i] = (first5, bool(mull), None)
            if mull:
                # 6-2-1-6-1: 手札をすべてデッキの下に戻し、5枚引き直してからシャッフル
                p.deck[0:0] = p.hand          # deck[-1] がデッキの一番上
                p.hand.clear()
                self.draw(p, c["hand_start"])
                self.rng.shuffle(p.deck)
            self.opening[i] = (self.opening[i][0], self.opening[i][1], [x.id for x in p.hand])
            for _ in range(c["shields"]):
                p.shields.append(p.deck.pop())
            p.base = Unit(EX_BASE, 0, p)
        self.players[1 - self.first].ex_res = c["second_player_ex_resource"]

    def run(self):
        self.setup()
        while self.winner is None and self.turn < self.cfg["max_turns"]:
            self.turn += 1
            p = self.players[self.active]
            self.start_phase(p)
            if self.winner is None:
                self.ais[p.idx].main_phase(self, p)
            if self.winner is None:
                self.end_phase(p)
            self.active = 1 - self.active
        return self.winner

    def start_phase(self, p: Player):
        for q in self.players:
            q.once.clear()
            q.tl = {}
        if "sh:dr" in self._aura:                               # 「相手のターン開始時に○○がいるなら」
            self.opp(p).tl["start_units"] = tuple((id(u), tuple(u.traits if hasattr(u, "traits") else u.card.traits)) for u in self.opp(p).units)
        low = min((u.card.level for u in p.units if u.rested), default=None) if "freeze" in self._aura else None
        for u in p.units:
            if any(m[0] == "freeze" for m in u.mods):          # 「次のスタートフェイズにアクティブにならない」
                u.mods = [m for m in u.mods if m[0] != "freeze"]
                continue
            if u.card.keywords.get("no_untap"):
                continue
            if low is not None and u.rested and u.card.level == low and any(
                    fx.ok(fx.X(self, y.owner, y, c), s["if"]) for y in self.opp(p).units for c in fx._cards(y) for s in c.st_aura.get("freeze", ())):
                continue
            u.rested = False
        if p.base is not None:
            p.base.rested = False
        p.ex_res += p.ex_rest
        p.ex_rest = 0
        p.res_active += p.res_rested
        p.res_rested = 0
        if not (self.turn == 1 and not self.cfg["first_player_draws"]):
            self.draw(p, 1)
        if p.res_deck > 0 and p.level < self.cfg["max_resources"]:
            p.res_deck -= 1
            p.res_active += 1

    def end_of_turn(self, p: Player):
        """「ターン終了時」の効果"""
        if "eot" not in self._evs:
            return
        for q in (p, self.opp(p)):
            for u in list(q.units) + ([q.base] if q.base is not None else []):
                for c in fx._cards(u):
                    for e in c.effects:
                        if e.get("trigger") == "eot" and self.winner is None and (u in q.units or u is q.base):
                            x = fx.X(self, q, u, c)
                            if fx.ok(x, e.get("if", ())):
                                fx.run(x, e["do"])
                for m in list(u.mods):
                    if m[0] == "grant" and m[1].get("trigger") == "eot" and self.winner is None:
                        fx.run(fx.X(self, q, u, u.card), m[1]["do"])

    def end_phase(self, p: Player):
        p.stats["own_turns"] = p.stats.get("own_turns", 0) + 1
        p.stats["hand_sum"] = p.stats.get("hand_sum", 0) + len(p.hand)
        if not p.hand:
            p.stats["empty_turns"] = p.stats.get("empty_turns", 0) + 1
            p.stats["empty_streak"] = p.stats.get("empty_streak", 0) + 1
            p.stats["max_empty_streak"] = max(p.stats.get("max_empty_streak", 0), p.stats["empty_streak"])
        else:
            p.stats["empty_streak"] = 0
        # 7-6-3: アクションステップ（非ターンプレイヤーから、両者が続けてパスするまで）
        opp = self.opp(p)
        passes, q, n = 0, opp, 0
        while passes < 2 and n < 20 and self.winner is None:
            n += 1
            fn = getattr(self.ais[q.idx], "choose_end_action", None)
            c = fn(self, q) if fn else self.ais[q.idx].choose_action(self, q, attacker=None, target=None)
            if c is not None:
                self.do_action(q, c, "(エンド) ")
                passes = 0
            else:
                passes += 1
            q = p if q is opp else opp
        if self.winner is not None:
            return
        self.end_of_turn(p)
        if self.winner is not None:
            return
        for u in list(p.units):
            r = u.kw("repair")
            if r and u.damage > 0:
                p.stats["repair"] = p.stats.get("repair", 0) + 1
                fx.recover(self, u, r)
        for q in self.players:
            for u in q.units + ([q.base] if q.base is not None else []):
                u.temp_ap = 0
                u.dr_turn = 0
                u.flags.clear()
                if u.mods:
                    u.mods = [m for m in u.mods if m[2] == "start"]
            for u in list(q.units):        # HP+ が切れて倒れる場合
                if u.hp <= 0:
                    self.destroy_unit(q, u)
        while len(p.hand) > self.cfg["hand_limit"]:
            c = self.ais[p.idx].choose_discard(self, p)
            p.hand.remove(c)
            p.trash.append(c)

    def draw(self, p: Player, n=1):
        for _ in range(n):
            if not p.deck:
                self.lose(p, "デッキ切れ")
                return
            c = p.deck.pop()
            p.hand.append(c)
            p.seen.add(c.id)
            if not p.deck and self.turn > 0:
                self.lose(p, "デッキ0枚")   # 7-3-1-1 / 1-2-2-2
                return

    # --- プレイ
    def play_unit(self, p: Player, c: CardDef, free=False, from_hand=True, from_trash=False):
        if len(p.units) >= self.cfg["max_units"]:
            return None
        if not free:
            self.pay_card(p, c)
        if from_hand and c in p.hand:
            p.hand.remove(c)
        if len(p.units) >= self.cfg["max_units"]:
            return None
        u = Unit(c, self.turn, p)
        if from_trash:
            u.flags.add("from_trash")
        p.units.append(u)
        if "rest_lv" in self._aura and not c.keywords.get("token"):      # 「Lv○以下はレストで配備される」
            for q in self.players:
                for y in q.units:
                    for d in fx._cards(y):
                        for s in d.st_aura.get("rest_lv", ()):
                            x = fx.X(self, q, y, d)
                            if fx.ok(x, s["if"]) and (isinstance(s["rest_lv"], int) or q is not p) and c.level <= fx.num(x, s["rest_lv"]):
                                u.rested = True
        p.played.add(c.id)
        self.log(f"配備 {u}")
        run_effects(self, p, c, "deploy", u)
        fx.emit(self, "deployed", p, u)
        return u

    def as_unit(self, c: CardDef, ap, hp):
        """ユニット扱いで場に出るパイロットなど"""
        k = (c.id, ap, hp)
        if k not in _AS_UNIT:
            _AS_UNIT[k] = CardDef(id=c.id + ":unit", name=c.name + " (Unit)", type="unit", color=c.color, level=c.level, cost=c.cost,
                                  ap=ap, hp=hp, traits=list(c.traits), origin=c)
        return _AS_UNIT[k]

    def pair_pilot(self, p: Player, c: CardDef, u: Unit):
        if u.pilot is not None or u not in p.units:
            return False          # 3-3-4: ペアできるパイロットは1体につき1枚まで
        if not self.can_pay(p, c, u) or u.kw("no_pair"):
            return False          # 7-5-2-2-2: Lv条件・コスト
        self.pay_card(p, c, u)
        if u not in p.units:
            return False
        p.hand.remove(c)
        p.played.add(c.id)
        self.do_pair(p, c, u)
        return True

    def do_pair(self, p: Player, c: CardDef, u: Unit):
        """パイロットをペアし、誘発を解決する（手札・トラッシュ・デッキのどこからでも）"""
        u.pilot = c
        u.paired_turn = self.turn
        link = u.is_link
        self.log(f"ペアリング {c.pilot_name} -> {u}{' [LINK]' if link else ''}")
        p.stats["pairs"] = p.stats.get("pairs", 0) + 1
        if link:
            p.stats["links"] = p.stats.get("links", 0) + 1
            p.stats.setdefault("first_link_turn", (self.turn + 1) // 2 if self.first == p.idx else self.turn // 2)
        # 3-3-9-2: パイロットの名前より下のテキストはユニットが得る → パイロットの【ペア時】もここで誘発
        run_effects(self, p, c, "paired", u)
        run_effects(self, p, u.card, "paired", u)
        fx.emit(self, "pairs", p, u, pilot=c)
        if link and u in p.units:
            run_effects(self, p, c, "linked", u)
            run_effects(self, p, u.card, "linked", u)
            fx.emit(self, "links", p, u)

    def play_command(self, p: Player, c: CardDef):
        p.tl["ex_now"] = self.pay_card(p, c)
        p.hand.remove(c)
        p.played.add(c.id)
        self.log(f"コマンド {c.name}")
        p.pair_self = None
        self.activate_main_of(p, c, None, ex=bool(p.tl["ex_now"]))
        p.trash.append(c)
        p.tl["ex_now"] = 0
        self.pair_from_trash(p, c)

    def pair_from_trash(self, p, c):
        """【メイン】発動後、トラッシュのこのカードを条件を満たす自軍ユニットにペアしてよい。"""
        f, p.pair_self = p.pair_self, None
        if f is None or not c.pilot_name or c not in p.trash:
            return
        x = fx.X(self, p, None, c)
        hosts = [u for u in p.units if u.pilot is None and not u.kw("no_pair") and fx.match(x, f, u)]
        if hosts:
            f = getattr(self.ais[p.idx] if self.ais else None, "fx_choose", None)
            if f is not None:
                u = next(iter(f(self, p, c, hosts, 1, "このカードをセットするユニット", True)), None)
                if u is None:
                    return
            else:
                u = max(hosts, key=lambda x: (link_ok(x.card, c), x.ap))
            p.trash.remove(c)
            self.do_pair(p, c, u)

    def do_action(self, q: Player, choice, tag=""):
        """9-3: アクションステップでの行動。コマンドカード、または ("activate", unit, card, idx, effect)。"""
        if isinstance(choice, tuple):
            _, u, c, i, e = choice
            self.log(f"  【起動･アクション】{tag}P{q.idx}: {c.name}")
            self.activate(q, u, e, c, i)
        else:
            self.log(f"  【アクション】{tag}P{q.idx}: {choice.name}")
            self.play_command(q, choice)

    @staticmethod
    def is_action(c: CardDef):
        return c.type == "command" and bool(c.keywords.get("action"))

    def activate_main_of(self, p: Player, c: CardDef, u, ex=False):
        """コマンドの【メイン】／【アクション】を発動（コスト不要の再発動にも使う）。"""
        p.tl["cmd"] = tuple(p.tl.get("cmd", ())) + (c,)
        if "Special Move" in c.traits:
            p.sm_turn = self.turn
        run_effects(self, p, c, "main", u)
        fx.emit(self, "command", p, card=c, ex=ex)

    def play_base(self, p: Player, c: CardDef, free=False, from_hand=True):
        if not free:
            self.pay_card(p, c)
        if from_hand and c in p.hand:
            p.hand.remove(c)
        if p.base and p.base.card is not EX_BASE and not p.base.card.keywords.get("token"):
            p.trash.append(p.base.card)
        p.base = Unit(c, self.turn, p)
        p.played.add(c.id)
        self.log(f"ベース {c.name}")
        run_effects(self, p, c, "deploy", p.base)

    def support(self, p: Player, s: Unit, t: Unit):
        """<サポート>: このユニットをレストし、ほかの味方1体のAPを上げる"""
        n = s.kw("support")
        if not n or s.rested or s is t or t not in p.units:
            return False
        s.rested = True
        t.temp_ap += n
        self.log(f"サポート {s.card.name} -> {t}")
        fx.emit(self, "support_used", p, s, foe=t)
        return True

    # --- 起動効果（10-1-7 / 13-2-1 / 13-2-2）
    @staticmethod
    def activation_sources(p: Player):
        """起動効果を持ちうるもの: バトルエリアのユニット（ペア中のパイロットが与える効果を含む）とベース。"""
        out = []
        for u in p.units:
            out.append((u, u.card))
            if u.pilot is not None:
                out.append((u, u.pilot))           # 3-3-9-2: パイロットのテキストはユニットの効果
        if p.base is not None:
            out.append((p.base, p.base.card))
        return out

    def list_activations(self, p: Player, timing: str):
        """使える起動効果の一覧 [(unit, card, idx, effect)]。timing は 'activate_main' / 'activate_action'。"""
        res = []
        for u, c in self.activation_sources(p):
            for i, e in enumerate(c.effects):
                if e.get("trigger") == timing and self.can_activate(p, u, c, i, e):
                    res.append((u, c, i, e))
        return res

    def can_activate(self, p: Player, u: Unit, c: CardDef, i: int, e: dict) -> bool:
        if e.get("once") and (id(u), c.id, i) in p.once:
            return False
        if p.avail < e.get("cost", 0):
            return False
        if e.get("rest_self") and u.rested:
            return False
        if (e.get("destroy_self") or e.get("bottom_self")) and u not in p.units:
            return False
        if len(p.hand) < e.get("discard", 0):
            return False
        x = fx.X(self, p, u, c)
        if not fx.ok(x, e.get("if", ())):
            return False
        for s in e.get("x", ()):
            if s["op"] == "on":
                L = fx.pool(x, s["sel"])
                if s["sel"].get("unique"):
                    L = list({t.card.name: t for t in L}.values())
                if len(L) < s["n"]:
                    return False
            elif not fx.feasible(x, s):
                return False
        return True

    def activate(self, p: Player, u: Unit, e: dict, c: CardDef | None = None, i: int | None = None):
        """起動効果を発動: コストを支払い（10-1-7-2）、効果を解決する。"""
        c = c or u.card
        if i is None:
            i = c.effects.index(e) if e in c.effects else -1
        if e.get("once"):
            p.once.add((id(u), c.id, i))
        self.log(f"起動 {c.name}" + (f"（{u.card.name}）" if c is not u.card else ""))
        x = fx.X(self, p, u, c)
        if e.get("cost"):
            self.pay(p, e["cost"])
            self.fx_paid(p, e["cost"], u)
        if e.get("rest_self"):
            u.rested = True
        if e.get("discard"):
            fx.step(x, {"op": "discard", "n": e["discard"]})
        for s in e.get("x", ()):
            fx.step(x, s)
        if e.get("destroy_self"):
            fx.kill(x, u)
        if e.get("bottom_self") and u in p.units:
            fx.act(x, u, {"a": "bottom"})
        x.prev, x.did = [], 0
        if self.winner is None:
            fx.run(x, e["do"])
        self.check_rules()

    # --- 戦闘
    def attack(self, p: Player, u: Unit, target: Unit | None):
        try:
            return self._attack_impl(p, u, target)
        finally:
            self._batt_on, self._battling, self._attacker, self._redirect = False, None, None, None
            for q in self.players:
                q.area = ()
                for t in q.units + ([q.base] if q.base is not None else []):
                    if t.mods:
                        t.mods = [m for m in t.mods if m[2] != "battle"]
                    t.flags.discard("no_block_b")

    def _attack_impl(self, p: Player, u: Unit, target: Unit | None):
        opp = self.opp(p)
        if u not in p.units or u.rested:
            raise ValueError("8-2-1: 攻撃できるのは自分のアクティブなユニットだけ")
        if target is not None and not (target in opp.units and (target.rested or self.can_target_active(u, target))
                                       and not self.untargetable(target, opp)):
            raise ValueError("7-5-4-1: 攻撃対象は相手プレイヤーかレスト状態の敵ユニット")
        if target is None and (u.kw("no_face") or self.rush_only(u)):
            L = [t for t in opp.units if t.rested and not self.untargetable(t, opp)]
            if not L:
                raise ValueError("このユニットは相手プレイヤーを攻撃対象にできない")
            target = fx.pick(self, p, u.card, L, lambda: max(L, key=lambda t: (u.ap >= t.hp, t.value())), "アタックする相手のユニット")
        if "taunt" in self._aura or any("taunt" in t.flags or "taunt" in c.st_self for t in opp.units for c in fx._cards(t)):
            L = [t for t in opp.units if fx.taunt(t, u) and not self.untargetable(t, opp)]
            if L and target not in L:        # 「可能なら～を攻撃対象に選ぶ」
                target = fx.pick(self, p, u.card, L, lambda: min(L, key=lambda t: (u.ap < t.hp, t.ap >= u.hp, -t.value())), "アタックする相手のユニット")
        u.rested = True
        p.tl["atk"] = True
        self._batt_on, self._attacker, self._battling, self._redirect = True, u, target, None
        self.log(f"攻撃 {u} -> {target if target else 'プレイヤー'}")
        run_effects(self, p, u.card, "attack", u)
        if u.pilot is not None and u in p.units:
            run_effects(self, p, u.pilot, "attack", u)
        fx.emit(self, "attacks", p, u)
        if target is not None:
            fx.emit(self, "attacked", p, target)
        if u not in p.units or self.winner is not None:
            return
        if target is not None and target not in opp.units:
            return   # 8-2-4: 攻撃対象がいなくなった → バトル終了ステップへ
        if not u.kw("high_maneuver"):
            cands = [b for b in opp.units if not b.rested and b is not target and b.kw("blocker")
                     and "no_block" not in b.flags and "no_block_b" not in b.flags]
            if cands:
                b = self.ais[opp.idx].choose_blocker(self, opp, u, target, cands)
                if b is not None:
                    b.rested = True
                    target = self._battling = b
                    self.log(f"  ブロック {b}")
                    fx.emit(self, "blocks", opp, b)
                    fx.emit(self, "blocked", p, u, foe=b)
        # --- 8-4 / 9: アクションステップ。非ターンプレイヤー→ターンプレイヤーの順に、両者が続けてパスするまで
        passes, q, n = 0, opp, 0
        while passes < 2 and n < 20:
            n += 1
            if self.winner is not None or u not in p.units or (target is not None and target not in opp.units):
                break
            c = self.ais[q.idx].choose_action(self, q, attacker=u, target=target)
            if c is not None:
                self._redirect = None
                self.do_action(q, c)
                if self._redirect is not None and self._redirect in opp.units:
                    target = self._battling = self._redirect          # 攻撃対象の変更（苦難を越えて）
                    self.log(f"  攻撃対象を {target} に変更")
                    self._redirect = None
                passes = 0
            else:
                passes += 1
            q = p if q is opp else opp
        if u not in p.units or self.winner is not None:
            return
        if target is not None and target not in opp.units:
            return   # 対象が除去された → バトルは発生しない
        if target is None:
            self.hit_shield_area(opp, u.ap, suppression=bool(u.kw("suppression")), from_attack=True, attacker=(p, u))
        else:
            self.battle(p, u, opp, target)

    def duel(self, a: Unit, b: Unit):
        """ダメージステップだけを行うバトル"""
        keep = (self._batt_on, self._attacker, self._battling)
        self._batt_on, self._attacker, self._battling = True, a, b
        self.log(f"  {a} と {b} がダメージステップのみのバトル")
        try:
            self.battle(a.owner, a, b.owner, b, attacking=False)
        finally:
            self._batt_on, self._attacker, self._battling = keep

    def battle(self, p, att: Unit, opp, dfn: Unit, attacking=True):
        # 13-1-5: <先制攻撃>は攻撃しているユニットに働く
        def hit(src, t, n):
            """戦闘ダメージ。肩代わりがいれば、そちらが受ける"""
            for m in t.mods:
                if m[0] == "guard" and (m[1] in m[1].owner.units or m[1] is m[1].owner.base):
                    t = m[1]
                    break
            return t, fx.hurt(self, t, n, "battle", src.owner, src, src.card)
        na, nd = att.ap, dfn.ap
        ta, da = hit(att, dfn, na)
        td, dd = (att, 0) if att.kw("first_strike") and dfn.hp <= 0 else hit(dfn, att, nd)
        if da > 0 and "ev:hit" in self._evs and ta.hp > 0:
            fx.emit(self, "hit", p, att, foe=ta)       # 「戦闘ダメージを与えたとき破壊する」など
        if dd > 0 and "ev:hit" in self._evs and td.hp > 0:
            fx.emit(self, "hit", opp, dfn, foe=td)
        pilot = att.pilot
        for t in {id(x): x for x in (ta, td, dfn, att)}.values():
            if t is dfn or t is att:
                continue
            if t.hp <= 0:                               # 肩代わりしたカード
                if t is t.owner.base:
                    self.destroy_base(t.owner)
                else:
                    self.destroy_unit(t.owner, t, ("battle", None, None))
        d_dead, a_dead = dfn.hp <= 0 and dfn in opp.units, att.hp <= 0 and att in p.units
        if d_dead:
            self._beaten(p, att, opp, dfn)
        if a_dead:
            self._beaten(opp, dfn, p, att)

    def _beaten(self, p, u, opp, t):
        """u が戦闘ダメージで t を破壊した"""
        why = ("battle", p, u.card)
        br = u.kw("breach") if self.active == p.idx else 0       # Q55: 相打ちでも突破は働く
        self.destroy_unit(opp, t, why)
        if u.pilot is not None:
            p.tl["pk"] = True
        if br:
            p.stats["breach"] = p.stats.get("breach", 0) + 1
            self.hit_shield_area(opp, br, from_attack=False, src=u, card=u.card, breach=True)
        fx.emit(self, "kill", p, u, foe=t, battle=True)
        fx.emit(self, "kill_card", p, u, foe=t, battle=True)
        if self._attacker is u:
            fx.emit(self, "kill_while", p, u, foe=t, battle=True)

    def destroy_base(self, opp: Player):
        b = opp.base
        if b is None:
            return
        self.log(f"  ベース破壊 {b.card.name}")
        opp.base = None
        if b.card is not EX_BASE and not b.card.keywords.get("token"):
            opp.trash.append(b.card)
        run_effects(self, opp, b.card, "destroyed", b)

    def break_shield(self, opp: Player):
        s = opp.shields.pop()
        self.log(f"  シールド破壊 -> {s.name} (残{len(opp.shields)})")
        opp.stats["bursts"] = opp.stats.get("bursts", 0) + 1
        ask = getattr(self.ais[opp.idx] if self.ais else None, "use_burst", None)   # 人が操作中なら、使うかどうかを聞く
        if (ask is not None and not ask(self, opp, s)) or not run_effects(self, opp, s, "burst", None):
            opp.trash.append(s)

    def _area_safe(self, opp: Player, amount, u, battle, shields):
        """シールド／ベースが、このダメージを受けない・軽減する → 残るダメージ"""
        x = fx.X(self, opp, u, u.card if u is not None else None)
        if battle or u is not None:
            for (f,) in opp.area:
                if u is not None and fx.match(x, {**f, "side": "any"}, u):
                    return 0
        if not shields:
            return amount
        for y in opp.units + ([opp.base] if opp.base is not None else []):
            for c in fx._cards(y):
                for k in ("sh:immune", "sh:dr"):
                    for s in c.st_aura.get(k, ()):
                        z = fx.X(self, opp, y, c)
                        if not fx.ok(z, s["if"]):
                            continue
                        if k == "sh:immune":
                            d = s["immune"]
                            if d["src"] in ("any", "battle" if battle else "effect") and ("f" not in d or u is not None and fx.match(z, {**d["f"], "side": "any"}, u)):
                                return 0
                        elif s["src"] in ("any", "battle" if battle else "effect"):
                            amount = max(0, amount - s["dr"])
        return amount

    def hit_shield_area(self, opp: Player, amount: int, suppression=False, from_attack=True, attacker=None, src=None, card=None, breach=False):
        if amount <= 0 or self.winner is not None:
            return
        me = self.players[1 - opp.idx]
        u = attacker[1] if attacker else src
        if opp.base is not None:
            me.stats["base_dmg"] = me.stats.get("base_dmg", 0) + min(amount, opp.base.hp)
            me.stats["base_hits"] = me.stats.get("base_hits", 0) + 1
            b = opp.base
            n = self._area_safe(opp, amount, u, from_attack, False)
            n = fx.hurt(self, b, n, "battle" if from_attack else "effect", me, u, card or (u.card if u is not None else None))
            if n and from_attack:
                fx.emit(self, "base_hit", me, b, foe=u)
            if b is opp.base and b.hp <= 0:
                self.destroy_base(opp)
                self._broke(me, u, from_attack)
        elif opp.shields:
            me.stats["shield_hits"] = me.stats.get("shield_hits", 0) + 1
            if self._area_safe(opp, amount, u, from_attack, True) <= 0:
                return
            for _ in range(2 if suppression else 1):
                if not opp.shields or self.winner is not None:
                    break
                self.break_shield(opp)
                self._broke(me, u, from_attack)
        elif from_attack:
            self.lose(opp, "ダメージ")

    def _broke(self, me, u, battle):
        if u is None:
            return
        fx.emit(self, "break", me, u, battle=battle)
        fx.emit(self, "kill_card", me, u, battle=battle)

    def destroy_unit(self, owner: Player, u: Unit, why=None):
        if u not in owner.units:
            return
        owner.units.remove(u)
        if not u.card.keywords.get("token"):
            owner.trash.append(u.card.origin or u.card)
        if u.pilot:
            owner.trash.append(u.pilot)
        self.log(f"  破壊 {u.card.name}")
        run_effects(self, owner, u.card, "destroyed", u, why)
        if u.pilot is not None:
            run_effects(self, owner, u.pilot, "destroyed", u, why)   # 3-3-9-2: パイロットのテキストはユニットの効果


_AS_UNIT: dict = {}


# ---------------------------------------------------------------- 効果の発動
def run_effects(g: Game, owner: Player, card: CardDef, trigger: str, unit: Unit | None, why=None) -> bool:
    """カードの、指定した誘発の効果を順に解決する。戻り値はカード自身が場か手札へ動いたか（バースト用）"""
    moved = False
    for i, e in enumerate(card.effects):
        if e.get("trigger") != trigger or g.winner is not None:
            continue
        x = fx.X(g, owner, unit, card, why=why)
        if not fx.ok(x, e.get("if", ())):
            continue
        if e.get("once"):
            key = (id(unit), card.id, i)
            if key in owner.once:
                continue
            owner.once.add(key)
        moved = bool(fx.run(x, e["do"])) or moved
    g.check_rules()
    return moved


import fx  # noqa: E402  （fx は engine の定義を使うので最後に読む）
EX_BASE = CardDef(id="EX-BASE", name="EXベース", type="base", color="none",
                  level=0, cost=0, ap=0, hp=DEFAULT_CFG["ex_base_hp"])
fx.EX_BASE = EX_BASE
