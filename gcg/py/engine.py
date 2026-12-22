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

    def __repr__(self):
        return f"{self.id}:{self.name}"


_CARD_FIELDS = {"id", "name", "type", "color", "level", "cost", "ap", "hp", "keywords", "traits", "link", "also_named",
                "pilot_name", "pilot_ap", "pilot_hp", "effects"}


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


def token_card(name, ap, hp, traits=(), keywords=None):
    key = (name, ap, hp, tuple(traits), tuple(sorted((keywords or {}).items())))
    if key not in _TOKENS:
        kw = {"token": 1, **(keywords or {})}
        _TOKENS[key] = CardDef(id=f"TOKEN:{name}", name=name, type="unit", color="none",
                               level=0, cost=0, ap=ap, hp=hp, keywords=kw, traits=list(traits))
    return _TOKENS[key]


EX_BASE = CardDef(id="EX-BASE", name="EXベース", type="base", color="none",
                  level=0, cost=0, ap=0, hp=DEFAULT_CFG["ex_base_hp"])


# ---------------------------------------------------------------- 場のカード
def link_ok(unit_card, pilot) -> bool:
    """3-2-6-4: リンク条件［xyz］はパイロット名に xyz を含めば満たす。特徴指定は特徴の一致で判定。"""
    if pilot is None:
        return False
    names = [pilot.pilot_name or pilot.name] + list(getattr(pilot, "also_named", ()) or ())
    return any(any(l in n for n in names) or l in pilot.traits for l in unit_card.link)


class Unit:
    """バトルエリアのユニット／シールドエリアのベース共通。"""
    __slots__ = ("card", "damage", "rested", "pilot", "deployed_turn", "temp_ap", "dr_turn", "flags", "owner", "paired_turn")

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
        self.flags: set[str] = set()   # ターン中の一時フラグ（例: draw_on_destroy）

    @property
    def ap(self):
        aura = 0
        for e in self.card.effects:
            if e.get("action") == "ap_if_link" and self.is_link:
                aura += e.get("amount", 2)
            elif e.get("action") == "ap_if_ally_pilot":
                o3 = self.owner
                if o3 is not None and o3.game is not None and o3.game.active == o3.idx:
                    tr = set(e.get("traits", []))
                    if any(x.pilot is not None and (not tr or tr & set(x.pilot.traits)) for x in o3.units):
                        aura += e.get("amount", 2)
        # 【リンク中】自軍のレスト中(特徴)ユニット1体につきAP+X（赤キュリオス等）
        for e in self.card.effects:
            if e.get("action") != "ap_per_rested_ally":
                continue
            if e.get("if_link") and not self.is_link:
                continue
            o2 = self.owner
            if o2 is not None:
                tr = set(e.get("traits", []))
                n = sum(1 for x in o2.units if x.rested and (not tr or tr & set(x.card.traits)))  # 自身も含む
                aura += e.get("amount", 2) * n
        o = self.owner
        if self.card.keywords.get("ap_per_hand") and o is not None:   # GQuuuuuuX(Ω): 手札の枚数ぶんAP+
            aura += len(o.hand)
        tr_kw = self.card.keywords.get("ap_if_trash_units")   # 例: Zaku II F2「捨て札に(Zeon)ユニット4枚以上でAP+1」
        if tr_kw and o is not None:
            if sum(1 for c in o.trash if c.type == "unit" and tr_kw["trait"] in c.traits) >= tr_kw["n"]:
                aura += tr_kw["amount"]
        lv_kw = self.card.keywords.get("ap_if_enemy_lv")
        if lv_kw and o is not None and o.game is not None:
            foe = o.game.players[1 - o.idx]
            if any(x.card.level >= lv_kw["lv"] for x in foe.units):
                aura += lv_kw["amount"]
        if o is not None and o.game is not None and o.game.active == o.idx:
            # 【ペア中】自分のターン中、自軍全ユニットAP+X（例: ST01-001 Gundam）
            aura += sum(x.card.keywords.get("team_ap_paired", 0) for x in o.units if x.pilot is not None)
        if self.pilot is not None and self.pilot.keywords.get("link_ap") and self.is_link:   # 【リンク中】AP+（ヒイロ ST02-010 等）
            aura += self.pilot.keywords["link_ap"]
        return max(0, self.card.ap + (self.pilot.pilot_ap if self.pilot else 0) + self.temp_ap + aura)

    @property
    def max_hp(self):
        bonus = self.pilot.keywords.get("link_hp", 0) if self.pilot is not None and self.pilot.keywords.get("link_hp") and self.is_link else 0
        return self.card.hp + (self.pilot.pilot_hp if self.pilot else 0) + bonus

    @property
    def hp(self):
        return self.max_hp - self.damage

    @property
    def is_link(self):
        p = self.pilot
        return link_ok(self.card, p)

    def _cond_kw(self, name: str) -> int:
        """【常在】味方に条件に合うパイロットがいればキーワードを得る（キュリオス・トランザム等）。"""
        o = self.owner
        if o is None:
            return 0
        got = 0
        for e in self.card.effects:
            if e.get("action") == "grant_kw_if_ally" and e.get("kw") == name:
                tr = e.get("trait")
                if any(x is not self and tr in x.card.traits for x in o.units):
                    got = max(got, e.get("amount", 1))
                continue
            if e.get("action") == "grant_kw_if_enemy_rested" and e.get("kw") == name:   # 例: ウイングゼロEW「レスト中の敵ユニットがいれば〈制圧〉」
                if o.game is not None and any(x.rested for x in o.game.players[1 - o.idx].units):
                    got = max(got, e.get("amount", 1))
                continue
            if e.get("action") != "grant_kw_if_pilot" or e.get("kw") != name:
                continue
            col, tr = e.get("pilot_color"), set(e.get("pilot_traits", []))
            for x in o.units:
                pl = x.pilot
                if pl is None:
                    continue
                if col and pl.color != col:
                    continue
                if tr and not (tr & set(pl.traits)):
                    continue
                got = max(got, e.get("amount", 1))
                break
        return got

    def kw(self, k, default=0):
        if k in self.flags:              # ターン中に付与されたキーワード
            return 1
        kws = self.card.keywords
        base = kws.get(k, default)
        if self.pilot is not None and k + "_paired" in kws:   # 【ペア中】キーワード付与
            base = max(base, kws[k + "_paired"])
        cond = self._cond_kw(k)          # 【常在】条件を満たせば得るキーワード
        if k == "blocker" and kws.get("blocker_if_enemy_units") and self.owner is not None and self.owner.game is not None:
            foe = self.owner.game.players[1 - self.owner.idx]
            if len(foe.units) >= kws["blocker_if_enemy_units"]:
                base = max(base, 1)
        return max(base, cond) if cond else base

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
        self.res_deck = cfg["resource_deck"]
        self.game = None
        self.sm_turn = -1        # 〔必殺技〕コマンドのメインを使ったターン
        self.seen: set[str] = set()   # 手札に入ったカードID（カード別勝率分析用）
        self.once: set = set()         # 13-2-13: 【1ターンに1回】を使った (カード, 効果番号)
        self.stats: dict = {}          # 分析用カウンタ
        self.played: set[str] = set()

    @property
    def level(self):
        return self.res_active + self.res_rested + self.ex_res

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

    # --- utils
    def opp(self, p: Player) -> Player:
        return self.players[1 - p.idx]

    def log(self, msg):
        if self.verbose:
            self.logs.append(f"T{self.turn:02d} P{self.active}: {msg}")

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

    def can_pay(self, p: Player, c: CardDef):
        return p.level >= c.level and p.avail >= c.cost

    def pay(self, p: Player, cost: int):
        use = min(cost, p.res_active)
        p.res_active -= use
        p.res_rested += use
        exiled = cost - use
        p.ex_res -= exiled        # EXリソースは使用すると除外
        if exiled > 0:
            _note_ex_exiled(self, p)
            _note_ex_spent(self, p)

    @staticmethod
    def untargetable(t: Unit, owner) -> bool:
        """【ペア中】他の味方(特徴)がn体以上なら攻撃対象にされない（シャア専用ズゴック）。"""
        if owner is None:
            return False
        for e in t.card.effects:
            if e.get("action") != "untargetable_with_allies":
                continue
            if e.get("if_paired") and t.pilot is None:
                continue
            tr = e.get("trait")
            if sum(1 for x in owner.units if x is not t and tr in x.card.traits) >= e.get("min_allies", 2):
                return True
        return False

    @staticmethod
    def can_target_active(u: Unit, t: Unit) -> bool:
        """アクティブな敵ユニットを攻撃対象にできる効果（GFreD・アスラン等）。"""
        if "atk_active_ap_le" in u.flags and t.ap <= u.ap:
            return True
        lv = u.card.keywords.get("atk_active_lv")    # 例: ウイングガンダム ST02-001「Lv.4以下のアクティブな敵ユニットを攻撃対象にできる」
        if lv and t.card.level <= lv:
            return True
        return "atk_active_lv5" in u.flags and t.card.level <= 5

    def can_attack(self, u: Unit):
        return (not u.rested and u.ap > 0 and "no_attack" not in u.flags and not u.card.keywords.get("no_attack")
                and (u.deployed_turn != self.turn or u.is_link))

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
            p.base = Unit(EX_BASE, 0)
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
            q.stats.pop("self_destroyed_traits", None)
        for u in p.units:
            u.rested = False
        if p.base is not None:
            p.base.rested = False
        p.res_active += p.res_rested
        p.res_rested = 0
        if not (self.turn == 1 and not self.cfg["first_player_draws"]):
            self.draw(p, 1)
        if p.res_deck > 0 and p.level < self.cfg["max_resources"]:
            p.res_deck -= 1
            p.res_active += 1

    def end_of_turn_untap(self, p: Player):
        """【リンク中】ペアしたターンの終了時にアクティブになる（グラハム専用フラッグカスタム）。"""
        for u in list(p.units):
            for e in u.card.effects:
                if e.get("trigger") != "end_untap_if_paired_this_turn":
                    continue
                if e.get("if_link") and not u.is_link:
                    continue
                if u.pilot is not None and getattr(u, "paired_turn", -1) == self.turn and u.rested:
                    u.rested = False
                    self.log(f"  {u} はターン終了時にアクティブになる")
                    _note_set_active(self, p, u)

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
        self.end_of_turn_untap(p)
        for u in p.units:
            r = u.kw("repair")
            if r and u.damage > 0:
                p.stats["repair"] = p.stats.get("repair", 0) + 1
            if r:
                u.damage = max(0, u.damage - r)
        for q in self.players:
            for u in q.units:
                u.temp_ap = 0
                u.dr_turn = 0
                u.flags.clear()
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
    def play_unit(self, p: Player, c: CardDef, free=False, from_hand=True):
        if len(p.units) >= self.cfg["max_units"]:
            return None
        if not free:
            self.pay(p, c.cost)
        if from_hand:
            p.hand.remove(c)
        u = Unit(c, self.turn, p)
        p.units.append(u)
        p.played.add(c.id)
        self.log(f"配備 {u}")
        run_effects(self, p, c, "deploy", u)
        return u

    def pair_pilot(self, p: Player, c: CardDef, u: Unit):
        if u.pilot is not None or u not in p.units:
            return False          # 3-3-4: ペアできるパイロットは1体につき1枚まで
        if not self.can_pay(p, c) or u.kw("no_pair") or u.kw("no_pilot"):
            return False          # 7-5-2-2-2: Lv条件・コスト
        self.pay(p, c.cost)
        p.hand.remove(c)
        u.pilot = c
        u.paired_turn = self.turn
        for x in list(p.units):
            for i, e in enumerate(x.card.effects):
                if e.get("trigger") != "ally_paired_any":
                    continue
                if e.get("own_turn_only") and self.active != p.idx:
                    continue
                key = (id(x), "ally_paired", i)
                if e.get("once") and key in p.once:
                    continue
                if e.get("once"):
                    p.once.add(key)
                ACTIONS[e["action"]](self, p, e, x.card, x)
        p.played.add(c.id)
        self.log(f"ペアリング {c.pilot_name} -> {u}{' [LINK]' if u.is_link else ''}")
        p.stats["pairs"] = p.stats.get("pairs", 0) + 1
        if u.card.name == "Zeong":
            p.stats["zeong_nt" if "Newtype" in c.traits else "zeong_other"] = \
                p.stats.get("zeong_nt" if "Newtype" in c.traits else "zeong_other", 0) + 1
        if u.is_link:
            p.stats["links"] = p.stats.get("links", 0) + 1
            p.stats.setdefault("first_link_turn", (self.turn + 1) // 2 if self.first == p.idx else self.turn // 2)
        # 3-3-9-2: パイロットの名前より下のテキストはユニットが得る → パイロットの【ペア時】もここで誘発
        run_effects(self, p, c, "pair", u)
        run_effects(self, p, c, "paired", u)
        run_effects(self, p, u.card, "paired", u)
        # 他の自軍ユニットが持つ「味方にパイロットがペアされたとき」の効果（フリーダムガンダム等）
        for x in list(p.units):
            if x is not u and any(e.get("trigger") == "ally_paired" for e in x.card.effects):
                run_effects(self, p, x.card, "ally_paired", x, extra={"paired_unit": u, "paired_pilot": c})
        if u.is_link and u in p.units:
            run_effects(self, p, c, "linked", u)
            run_effects(self, p, u.card, "linked", u)
        return True

    def play_command(self, p: Player, c: CardDef):
        self.pay(p, c.cost)
        p.hand.remove(c)
        p.played.add(c.id)
        self.log(f"コマンド {c.name}")
        self.activate_main_of(p, c, None)
        p.trash.append(c)
        self.pair_from_trash(p, c)

    def pair_from_trash(self, p, c):
        """サイクロンパンチ等: 【メイン】発動後、トラッシュのこれを条件を満たす自軍ユニットにセットしてよい。"""
        if not (c.pilot_name and c.keywords.get("pilot_from_trash")) or c not in p.trash:
            return
        hosts = [u for u in p.units if u.pilot is None and not u.kw("no_pair")
                 and (not c.keywords.get("pair_trait") or c.keywords["pair_trait"] in u.card.traits)]
        if hosts:
            u = max(hosts, key=lambda x: (link_ok(x.card, c), x.ap))
            p.trash.remove(c)
            u.pilot = c
            self.log(f"  トラッシュから {c.name} をペアリング -> {u}")
            if u.is_link:
                run_effects(self, p, u.card, "linked", u)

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

    def activate_main_of(self, p: Player, c: CardDef, u):
        """コマンドの【メイン】を発動（コスト不要の再発動にも使う）。"""
        if "Special Move" in c.traits:
            p.sm_turn = self.turn
            for x in p.units:
                if x.card.keywords.get("sm_suppression"):
                    x.flags.add("suppression")
        run_effects(self, p, c, "main", u)

    def play_base(self, p: Player, c: CardDef, free=False, from_hand=True):
        if not free:
            self.pay(p, c.cost)
        if from_hand:
            p.hand.remove(c)
        if p.base and p.base.card is not EX_BASE:
            p.trash.append(p.base.card)
        p.base = Unit(c, self.turn)
        p.played.add(c.id)
        self.log(f"ベース {c.name}")
        run_effects(self, p, c, "deploy", p.base)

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
        if e.get("if_link") and not u.is_link:
            return False
        if e.get("if_paired") and u.pilot is None:
            return False
        if "if_pilot_trait" in e and not (u.pilot is not None and set(e["if_pilot_trait"]) & set(u.pilot.traits)):
            return False
        if p.avail < e.get("cost", 0):
            return False
        if e.get("rest_self") and u.rested:
            return False
        if e.get("destroy_self") and u not in p.units:
            return False
        if len(p.hand) < e.get("discard", 0):
            return False
        n = e.get("rest_units", 0)
        if n and len([x for x in p.units if x is not u and not x.rested
                      and (not e.get("rest_traits") or set(e["rest_traits"]) & set(x.card.traits))]) < n:
            return False
        if e.get("exile_trash", 0) > len(self._exile_fuel(p, e)):
            return False
        return True

    @staticmethod
    def _exile_fuel(p: Player, e: dict):
        tr, ty, col = set(e.get("exile_traits", [])), e.get("exile_type"), e.get("exile_color")
        return [x for x in p.trash if (not tr or tr & set(x.traits)) and (not ty or x.type == ty)
                and (not col or x.color == col)]

    def note_cost_paid(self, p: Player, amount: int):
        """自軍ユニットの効果でコストを支払ったときの誘発（ソシエ・ハイム）。"""
        if amount <= 0:
            return
        for x in p.units:
            for j, e in enumerate(x.card.effects):
                if e.get("trigger") != "cost_paid":
                    continue
                key = (id(x), x.card.id, j)
                if e.get("once") and key in p.once:
                    continue
                if e.get("once"):
                    p.once.add(key)
                x.temp_ap += amount
                self.log(f"  {x} は支払ったコスト分 AP+{amount}")

    def activate(self, p: Player, u: Unit, e: dict, c: CardDef | None = None, i: int | None = None):
        """起動効果を発動: コストを支払い（10-1-7-2）、効果を解決する。"""
        c = c or u.card
        if i is None:
            i = c.effects.index(e) if e in c.effects else -1
        if e.get("once"):
            p.once.add((id(u), c.id, i))
        if e.get("cost"):
            self.pay(p, e["cost"])
            self.note_cost_paid(p, e["cost"])
        if e.get("rest_self"):
            u.rested = True
        for _ in range(e.get("discard", 0)):
            d = self.ais[p.idx].choose_discard(self, p)
            if e.get("discard_type") or e.get("discard_traits"):
                tr = set(e.get("discard_traits", []))
                ok = [x for x in p.hand if (not e.get("discard_type") or x.type == e["discard_type"])
                      and (not tr or tr & set(x.traits))]
                if ok:
                    d = min(ok, key=lambda x: x.cost)
            p.hand.remove(d)
            p.trash.append(d)
        for _ in range(e.get("rest_units", 0)):
            cand = [x for x in p.units if x is not u and not x.rested
                    and (not e.get("rest_traits") or set(e["rest_traits"]) & set(x.card.traits))]
            if cand:
                min(cand, key=lambda x: (self.can_attack(x), x.ap)).rested = True
        fuel = self._exile_fuel(p, e)
        for x in sorted(fuel, key=lambda x: x.cost)[:e.get("exile_trash", 0)]:
            p.trash.remove(x)
            p.exile.append(x)
        if e.get("destroy_self"):
            self.destroy_unit(p, u)
        self.log(f"起動 {c.name}" + (f"（{u.card.name}）" if c is not u.card else ""))
        ACTIONS[e["action"]](self, p, e, c, u)
        self.check_rules()

    # --- 戦闘
    def attack(self, p: Player, u: Unit, target: Unit | None):
        try:
            return self._attack_impl(p, u, target)
        finally:
            self._battling = None

    def _attack_impl(self, p: Player, u: Unit, target: Unit | None):
        opp = self.opp(p)
        if u not in p.units or u.rested:
            raise ValueError("8-2-1: 攻撃できるのは自分のアクティブなユニットだけ")
        if target is None and u.kw("no_face"):
            raise ValueError("このユニットは相手プレイヤーを攻撃対象にできない")
        if target is not None:
            ok = (target in opp.units and (target.rested or self.can_target_active(u, target))
                  and not self.untargetable(target, opp))
            if not ok:
                raise ValueError("7-5-4-1: 攻撃対象は相手プレイヤーかレスト状態の敵ユニット")
        u.rested = True
        self.log(f"攻撃 {u} -> {target if target else 'プレイヤー'}")
        self._battling = target
        self._battle_debuff = 0
        self._redirect = None
        self._attacker = u
        run_effects(self, p, u.card, "attack", u)
        if u.pilot is not None and u in p.units:
            run_effects(self, p, u.pilot, "attack", u)
        if u not in p.units:
            return
        if target is not None and target not in opp.units:
            return   # 8-2-4: 攻撃対象がいなくなった → バトル終了ステップへ
        if not u.kw("high_maneuver"):
            cands = [b for b in opp.units if not b.rested and b.kw("blocker") and b is not target]
            if cands:
                b = self.ais[opp.idx].choose_blocker(self, opp, u, target, cands)
                if b is not None:
                    b.rested = True
                    self.log(f"  ブロック {b}")
                    if b.pilot is not None and b.pilot.keywords.get("blocker_untap") and "blk_untap_used" not in b.flags:
                        b.rested = False
                        b.flags.add("blk_untap_used")
                        self.log(f"  {b.pilot.name}: {b.card.name} をアクティブに")
                    target = b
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
                    target = self._redirect          # 攻撃対象の変更（苦難を越えて）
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
            d = getattr(self, "_battle_debuff", 0)
            if d:
                # キラ・ヤマト(ST04)等:【アタック】敵ユニット1体は、このバトル中AP-X → 戦う相手に使う
                target.temp_ap -= d
                self.log(f"  このバトル中 {target.card.name} AP-{d}")
            self.battle(p, u, opp, target)
            if d and target in opp.units:
                target.temp_ap += d
            self._battle_debuff = 0

    def battle(self, p, att: Unit, opp, dfn: Unit):
        # 13-1-5: <先制攻撃>は攻撃しているユニットにだけ働く（攻撃されている側の<先制攻撃>は無関係）
        dmg_a = max(0, att.ap - getattr(dfn, "dr_turn", 0))
        dmg_d = max(0, dfn.ap - getattr(att, "dr_turn", 0))
        # ZZガンダム: (AEUG)のカードが敵ユニットに与えるダメージ+1 はバトルダメージにも乗る
        if dmg_a > 0:
            dmg_a += _dmg_bonus(self, p, att.card)
        if dmg_d > 0:
            dmg_d += _dmg_bonus(self, opp, dfn.card)
        # 【ペア中】自分のターン中、自軍に(CB)リンクユニットがいるならAP3以下のバトルダメージを受けない
        for me, foe, dmg in ((att, dfn, "a"), (dfn, att, "d")):
            for e2 in (me.pilot.effects if me.pilot else []):
                if e2.get("action") != "immune_low_ap":
                    continue
                own = me.owner
                if own is None or self.active != own.idx:
                    continue
                if e2.get("need_link_trait") and not any(
                        x.is_link and e2["need_link_trait"] in x.card.traits for x in own.units):
                    continue
                if foe.ap <= e2.get("max_ap", 3):
                    if dmg == "a":
                        dmg_d = 0
                    else:
                        dmg_a = 0
        if att.kw("first_strike"):
            dfn.damage += dmg_a
            if dfn.hp > 0:
                att.damage += dmg_d
        else:
            dfn.damage += dmg_a
            att.damage += dmg_d
        for a, b, dealt in ((att, dfn, att.ap), (dfn, att, dfn.ap)):
            lv = a.kw("assassin_lv")
            if lv and dealt > 0 and b.hp > 0 and b.pilot is None and b.card.level <= lv and a.hp > -99:
                b.damage = b.max_hp   # 〈ダメージを与えたら破壊〉
        dfn_dead = dfn.hp <= 0
        if dfn_dead:
            self.destroy_unit(opp, dfn)
            self._on_battle_destroy(p, att)
            run_effects(self, p, att.card, "battle_destroy_any", att)   # 相打ちでも誘発
            br = att.kw("breach")
            if br:
                p.stats["breach"] = p.stats.get("breach", 0) + 1
            if br:
                self.hit_shield_area(opp, br, from_attack=False)
        if att.hp <= 0:
            self.destroy_unit(p, att)
        elif dfn_dead and att in p.units:
            run_effects(self, p, att.card, "battle_destroy", att)
            if att.pilot is not None:
                run_effects(self, p, att.pilot, "battle_destroy", att)

    def _on_battle_destroy(self, p, att):
        """戦闘ダメージで敵カード(ユニット/ベース/シールド)を破壊したときの誘発。"""
        if "draw_on_destroy" in att.flags and self.winner is None:
            self.log(f"  {att.card.name}: 破壊時ドロー")
            self.draw(p, 1)

    def hit_shield_area(self, opp: Player, amount: int, suppression=False, from_attack=True, attacker=None):
        if amount <= 0 or self.winner is not None:
            return
        me = self.players[1 - opp.idx]
        if opp.base is not None:
            me.stats["base_dmg"] = me.stats.get("base_dmg", 0) + min(amount, opp.base.hp)
            me.stats["base_hits"] = me.stats.get("base_hits", 0) + 1
        elif opp.shields:
            me.stats["shield_hits"] = me.stats.get("shield_hits", 0) + 1
        if opp.base is not None:
            if not from_attack and attacker is None and opp.base.card.keywords.get("no_effect_damage"):
                return   # 「敵の効果ダメージを受けない」ベース
            opp.base.damage += amount
            if opp.base.hp <= 0:
                self.log(f"  ベース破壊 {opp.base.card.name}")
                if opp.base.card is not EX_BASE:
                    opp.trash.append(opp.base.card)
                opp.base = None
                if attacker:
                    self._on_battle_destroy(*attacker)
        elif opp.shields:
            for _ in range(2 if suppression else 1):
                if not opp.shields:
                    break
                s = opp.shields.pop()
                self.log(f"  シールド破壊 -> {s.name} (残{len(opp.shields)})")
                if attacker:
                    _note_shield_destroyed(self, me, attacker[1])
                opp.stats["bursts"] = opp.stats.get("bursts", 0) + 1
                moved = run_effects(self, opp, s, "burst", None)
                if not moved:
                    opp.trash.append(s)
                if attacker:
                    self._on_battle_destroy(*attacker)
        elif from_attack:
            self.lose(opp, "ダメージ")

    def destroy_unit(self, owner: Player, u: Unit):
        if u not in owner.units:
            return
        owner.units.remove(u)
        if not u.card.keywords.get("token"):
            owner.trash.append(u.card.origin or u.card)
        if u.pilot:
            owner.trash.append(u.pilot)
        self.log(f"  破壊 {u.card.name}")
        run_effects(self, owner, u.card, "destroyed", u)
        if u.pilot is not None:
            run_effects(self, owner, u.pilot, "destroyed", u)   # 3-3-9-2: パイロットのテキストはユニットの効果


# ---------------------------------------------------------------- 効果 DSL
def _best(cands, key):
    return max(cands, key=key) if cands else None


def _enemy_targets(g, p, e):
    opp = g.opp(p)
    ts = opp.units
    if e.get("token_only"):     # ユニットトークンのみが対象（セイラのガンキャノン軽装型）
        ts = [t for t in ts if getattr(t.card, "is_token", False) or t.card.id.startswith("TOKEN")]
    if e.get("rested_only"):
        ts = [t for t in ts if t.rested]
    if e.get("active_only"):
        ts = [t for t in ts if not t.rested]
    if "min_level" in e:
        ts = [t for t in ts if t.card.level >= e["min_level"]]
    if "max_hp" in e:
        ts = [t for t in ts if t.max_hp <= e["max_hp"]]
    if "hp_exactly" in e:
        ts = [t for t in ts if t.max_hp == e["hp_exactly"]]
    if "max_ap" in e:
        ts = [t for t in ts if t.ap <= e["max_ap"]]
    if e.get("exclude_link"):
        ts = [t for t in ts if not t.is_link]
    if e.get("blocker_only"):
        ts = [t for t in ts if t.kw("blocker")]
    lim = e.get("max_level")
    if e.get("unlimit_if_trash_name") and sum(1 for x in p.trash if e["unlimit_if_trash_name"] in x.name) >= 2:
        lim = None
    if lim is not None:
        ts = [t for t in ts if t.card.level <= lim]
    return opp, ts


def a_pair_from_trash(g, p, e, c, u):
    """(起動) トラッシュのパイロットをこのユニットにペアする。3-3-4 によりペア中のユニットは対象外。"""
    if u is None or u.pilot is not None or u.kw("no_pair") or u not in p.units:
        return
    tr, lim = set(e.get("traits", [])), e.get("max_level", 99)
    cand = [x for x in p.trash if x.type == "pilot" and x.level <= lim and (not tr or tr & set(x.traits))]
    if not cand:
        return
    best = max(cand, key=lambda x: (link_ok(u.card, x), x.pilot_ap + x.pilot_hp))
    p.trash.remove(best)
    u.pilot = best
    u.paired_turn = g.turn
    g.log(f"  トラッシュから {best.name} をペアリング -> {u}")
    run_effects(g, p, best, "pair", u)
    run_effects(g, p, best, "paired", u)
    run_effects(g, p, u.card, "paired", u)
    if u.is_link:
        run_effects(g, p, best, "linked", u)
        run_effects(g, p, u.card, "linked", u)


def a_mill_check(g, p, e, c, u):
    """デッキの上を落とし、特徴が一致したら追加効果（ニャアン）。"""
    n = e.get("n", 1)
    hit = False
    for _ in range(n):
        if not p.deck:
            break
        x = p.deck.pop()
        p.trash.append(x)
        g.log(f"  デッキから {x.name} をトラッシュへ")
        if set(e.get("traits", [])) & set(x.traits):
            hit = True
    g.check_rules()
    if hit and e.get("then"):
        ACTIONS[e["then"]["action"]](g, p, e["then"], c, u)


def a_deploy_from_hand(g, p, e, c, u):
    """手札から条件に合うユニットを配備（アクシズの起動効果）。"""
    tr, lim = set(e.get("traits", [])), e.get("max_level", 99)
    if e.get("if_own_unit_destroyed_by_trait") and not (set(e["if_own_unit_destroyed_by_trait"]) &
                                                       p.stats.get("self_destroyed_traits", set())):
        return
    cand = [x for x in p.hand if x.type == "unit" and x.level <= lim and (not tr or tr & set(x.traits))]
    if not cand or len(p.units) >= g.cfg["max_units"]:
        return
    best = max(cand, key=lambda x: x.ap + x.hp)
    p.hand.remove(best)
    nu = Unit(best, g.turn, p)
    p.units.append(nu)
    g.log(f"  手札から配備 {best.name}")
    run_effects(g, p, best, "deploy", nu)


def a_deploy_from_trash(g, p, e, c, u):
    """トラッシュのユニットを配備（インパルス）。コスト「自身をデッキの下へ」は return_self で処理。"""
    name, lim = e.get("name_contains", ""), e.get("min_level", 0)
    cand = [x for x in p.trash if x.type == "unit" and name in x.name and x.level >= lim
            and (not e.get("traits") or set(e["traits"]) & set(x.traits))]
    if not cand or len(p.units) >= g.cfg["max_units"]:
        return
    best = max(cand, key=lambda x: x.ap + x.hp)
    if e.get("return_self") and u is not None and u in p.units:
        p.units.remove(u)
        if u.pilot:
            p.trash.append(u.pilot)
        p.deck.insert(0, u.card)
    p.trash.remove(best)
    nu = Unit(best, g.turn, p)
    p.units.append(nu)
    g.log(f"  トラッシュから配備 {best.name}")
    run_effects(g, p, best, "deploy", nu)


def a_to_hand_from_trash(g, p, e, c, u):
    """トラッシュのカードを手札に加える（フォースインパルス）。"""
    tr, name_x = set(e.get("traits", [])), e.get("name_excludes")
    cand = [x for x in p.trash if (not e.get("type") or x.type == e["type"])
            and (not tr or tr & set(x.traits)) and (not name_x or name_x not in x.name)]
    if not cand:
        return
    best = max(cand, key=lambda x: x.ap + x.hp if x.type == "unit" else x.cost)
    p.trash.remove(best)
    p.hand.append(best)
    p.seen.add(best.id)
    g.log(f"  トラッシュから手札へ {best.name}")


def a_multi(g, p, e, c, u):
    """1つの効果文に含まれる複数の動作を順に解決（起動効果のコストは1回だけ）。"""
    for st in e.get("steps", []):
        if g.winner is not None:
            return
        ACTIONS[st["action"]](g, p, st, c, u)


def a_team_buff(g, p, e, c, u):
    """条件に合う味方ユニット全体（または最大n体）にこのターンAP+X。"""
    tr = set(e.get("traits", []))
    ts = [x for x in p.units if not tr or tr & set(x.card.traits)]
    if e.get("max_targets"):
        ts = sorted(ts, key=lambda x: -(x.ap if g.can_attack(x) else -1))[:e["max_targets"]]
    for t in ts:
        t.temp_ap += e.get("amount", 1)
    if ts:
        g.log(f"  味方{len(ts)}体が AP+{e.get('amount', 1)}")


def a_grant_damage_reduction(g, p, e, c, u):
    """このターン、条件に合う味方1体が受ける敵ダメージをN軽減（ラー・カイラム）。"""
    tr = set(e.get("traits", []))
    ts = [x for x in p.units if not tr or tr & set(x.card.traits)]
    t = _best(ts, lambda x: (x.damage > 0, x.value()))
    if t is not None:
        t.dr_turn = max(getattr(t, "dr_turn", 0), e.get("amount", 1))
        g.log(f"  {t} はこのターン、受ける敵ダメージを{e.get('amount', 1)}軽減")


def a_discard(g, p, e, c, u):
    for _ in range(e.get("n", 1)):
        if not p.hand:
            return
        d = g.ais[p.idx].choose_discard(g, p)
        p.hand.remove(d)
        p.trash.append(d)


def a_noop(g, p, e, c, u):
    """効果本体は誘発条件のみ（ソシエ・ハイムのAP上昇は note_cost_paid 側で処理）。"""
    return


def a_pay_then(g, p, e, c, u):
    """(カプル) ①を支払ってよい。支払ったら続く効果を解決する。"""
    cost = e.get("pay", 1)
    if p.avail < cost:
        return
    steps = e.get("steps", [])
    if not g.ais[p.idx].accept_optional(g, p, "pay_then", None, cost):
        return
    g.pay(p, cost)
    g.note_cost_paid(p, cost)
    for st in steps:
        ACTIONS[st["action"]](g, p, st, c, u)


def a_sacrifice_destroy(g, p, e, c, u):
    """(サザビー) 自軍1体を破壊し、相手のバトル中でないユニット1体を破壊させる。"""
    mine = [x for x in p.units if x is not u]
    opp = g.opp(p)
    targets = [t for t in opp.units if t is not getattr(g, "_battling", None)]
    if not mine or not targets:
        return
    cost = _best(mine, lambda x: -x.value())       # 最も価値の低い味方を選ぶ
    gain = _best(targets, Unit.value)
    if gain.value() <= cost.value():
        return                                      # 割に合わなければ使わない
    g.log(f"  {c.name}: 自軍 {cost} を破壊 → 敵 {gain} を破壊")
    g.destroy_unit(p, cost)
    g.destroy_unit(opp, gain)


def _note_set_active(g, p, t):
    """効果でレスト状態からアクティブになったときの誘発（グラハム・エーカー）。"""
    for j, e in enumerate(list(t.pilot.effects) if t.pilot else []):
        if e.get("trigger") != "set_active_by_effect":
            continue
        if e.get("if_link") and not t.is_link:
            continue
        ACTIONS[e["action"]](g, p, e, t.pilot, t)
    for j, e in enumerate(t.card.effects):
        if e.get("trigger") != "set_active_by_effect":
            continue
        if e.get("if_link") and not t.is_link:
            continue
        ACTIONS[e["action"]](g, p, e, t.card, t)


def a_set_active(g, p, e, c, u):
    """このユニット／条件に合うレスト中の味方1体をアクティブにする。"""
    if e.get("target") == "self":
        ts = [u] if u is not None and u.rested else []
    else:
        ts = [x for x in p.units if x.rested and (not e.get("traits") or set(e["traits"]) & set(x.card.traits))
              and (not e.get("blocker") or x.kw("blocker"))]
    t = _best(ts, lambda x: (x.kw("blocker"), x.ap))
    if t is not None:
        was = t.rested
        t.rested = False
        if e.get("no_attack"):
            t.flags.add("no_attack")
        if was:
            _note_set_active(g, p, t)


def _dmg_bonus(g, p, c):
    """ZZガンダム: 自軍に「(特徴)の自分のカードが相手のユニットに与えるダメージ+1」持ちがいれば+1。"""
    if c is None:
        return 0
    b = 0
    for x in p.units:
        for e in x.card.effects:
            if e.get("action") == "trait_dmg_bonus" and e.get("trait") in c.traits:
                b = max(b, e.get("amount", 1))
    return b


def a_damage_all(g, p, e, c, u):
    """条件に合う敵ユニットすべてに効果ダメージ。"""
    opp, ts = _enemy_targets(g, p, e)
    amt = e.get("amount", 1) + _dmg_bonus(g, p, c)
    groups = [(opp, list(ts))]
    if e.get("both"):
        mine = [t for t in p.units if t.card.level <= e.get("max_level", 99) and t.max_hp <= e.get("max_hp", 99)
                and t.ap <= e.get("max_ap", 99) and not (e.get("exclude_link") and t.is_link)
                and not (e.get("blocker_only") and not t.kw("blocker"))]
        groups.append((p, mine))
    for owner, units in groups:
        for t in units:
            t.damage += max(0, amt - t.kw("effect_dr") - getattr(t, "dr_turn", 0))
            if t.hp <= 0:
                g.destroy_unit(owner, t)


def a_bounce_hand(g, p, e, c, u):
    """敵ユニット（HP/Lv条件）を n 体まで持ち主の手札に戻す。"""
    opp = g.opp(p)
    ts = [t for t in opp.units if t.max_hp <= e.get("max_hp", 99) and t.max_hp >= e.get("min_hp", 0)
          and (("hp_exactly" not in e) or t.max_hp == e["hp_exactly"]) and t.card.level <= e.get("max_level", 99)
          and not t.card.keywords.get("token") and (not e.get("rested_only") or t.rested)]
    for _ in range(e.get("n", 1)):
        # 攻撃で倒せるレスト中の敵は殴って取り、殴れない（アクティブな）敵を戻す
        if g.active == p.idx:
            ready = [x for x in p.units if g.can_attack(x)]
            killable = [t for t in ts if t.rested and any(x.ap >= t.hp and t.ap < x.hp for x in ready)]
            others = [t for t in ts if t not in killable]
            t = _best(others, Unit.value) if (killable and others) else _best(ts, Unit.value)
        else:
            t = _best(ts, Unit.value)
        if t is None:
            return
        ts.remove(t)
        opp.units.remove(t)
        opp.hand.append(t.card.origin or t.card)
        if t.pilot:
            opp.hand.append(t.pilot)
        g.log(f"  バウンス(手札) -> {t}")


def a_ping_enemies(g, p, e, c, u):
    opp = g.opp(p)
    amt = e.get("amount", 1)
    for _ in range(e.get("n", 2)):
        if not opp.units:
            return
        kill = [t for t in opp.units if t.hp <= max(0, amt - t.kw("effect_dr"))]
        t = _best(kill, Unit.value) or _best(opp.units, lambda x: (x.hp - amt <= 2, x.ap))
        t.damage += max(0, amt - t.kw("effect_dr"))
        if t.hp <= 0:
            g.destroy_unit(opp, t)


def a_damage_le_self(g, p, e, c, u):
    """このユニットのLv以下の敵1体にダメージ（マリーダ）。"""
    if u is None:
        return
    a_damage(g, p, {**e, "max_level": u.card.level}, c, u)


def a_banshee_reset(g, p, e, c, u):
    n = e.get("n", 12)
    if u is None or len(p.trash) < n:
        return
    for _ in range(n):
        p.deck.append(p.trash.pop())
    g.rng.shuffle(p.deck)
    u.rested = False
    u.flags.add("first_strike")
    g.log(f"  {u.card.name}: トラッシュ{n}枚を戻してアクティブ＋先制攻撃")


def a_base_token(g, p, e, c, u):
    """(ベース起動・コスト) トークン配備。自軍ユニットがいなければ大きい方。"""
    cost = e.get("cost", 2)
    if p.avail < cost or len(p.units) >= g.cfg["max_units"]:
        return
    g.pay(p, cost)
    k = len(p.units)
    ap, hp = [(e.get("ap", 3), e.get("hp", 3)), (e.get("ap2", 2), e.get("hp2", 2)),
              (e.get("ap3", e.get("ap2", 2)), e.get("hp3", e.get("hp2", 2)))][min(k, 2)]
    a_deploy_token(g, p, {"name": e.get("name", "Token"), "ap": ap, "hp": hp, "traits": e.get("traits", [])}, c, u)


def a_draw(g, p, e, c, u):
    if e.get("if_damaged"):
        p.stats["dmg_draw"] = p.stats.get("dmg_draw", 0) + e.get("n", 1)
    g.draw(p, e.get("n", 1))


def a_damage(g, p, e, c, u):
    opp, ts = _enemy_targets(g, p, e)
    amt = e["amount"] + _dmg_bonus(g, p, c)
    if not ts:
        return
    ts = [t for t in ts if not _effect_protected(g, opp, t)]
    if not ts:
        return
    eff = lambda x: max(0, amt - x.kw("effect_dr") - getattr(x, "dr_turn", 0))
    kill = [t for t in ts if t.hp <= eff(t)]
    t = _best(kill, Unit.value) or _best(ts, lambda x: x.ap)
    t.damage += eff(t)
    g.log(f"  効果ダメージ{eff(t)} -> {t}")
    if e.get("draw_if_destroy") and t.hp <= 0:
        g.draw(p, 1)
    if t.hp <= 0:
        g.destroy_unit(opp, t)
        _note_effect_kill(g, p)


def _effect_protected(g, owner, t):
    """相手のターン中、レスト中のアッガイがいれば味方(海洋)HP2以下は敵の効果ダメージを受けない。"""
    if g.active == owner.idx or not ("Marine" in t.card.traits and t.max_hp <= 2):
        return False
    return any(x.rested and any(e.get("action") == "protect_marine_small" for e in x.card.effects)
               for x in owner.units)


def _note_effect_kill(g, p):
    """攻撃中のユニットのパイロット：効果ダメージで敵ユニットを破壊したらドロー（スレッタ）。"""
    att = getattr(g, "_attacker", None)
    if att is None or att not in p.units or att.pilot is None or g.active != p.idx:
        return
    for i, e in enumerate(att.pilot.effects):
        if e.get("trigger") != "effect_kill_while_attacking":
            continue
        key = (id(att), "eff_kill", i)
        if e.get("once") and key in p.once:
            continue
        if e.get("once"):
            p.once.add(key)
        g.draw(p, e.get("n", 1))
        g.log("  効果ダメージで破壊 → ドロー")


def a_destroy(g, p, e, c, u):
    opp, ts = _enemy_targets(g, p, e)
    ts = [t for t in ts if t.max_hp <= e.get("max_hp", 99)]
    t = _best(ts, Unit.value)
    if t:
        g.destroy_unit(opp, t)


def _note_rested_by_effect(g, owner, t):
    for i, e in enumerate(t.card.effects):
        if e.get("trigger") != "rested_by_effect":
            continue
        key = (id(t), t.card.id, i)
        if e.get("once") and key in owner.once:
            continue
        if e.get("once"):
            owner.once.add(key)
        t.rested = False
        g.log(f"  {t} は効果でレストされたがアクティブに戻る")


def a_rest(g, p, e, c, u):
    opp, ts = _enemy_targets(g, p, e)
    ts = [t for t in ts if not t.rested and t.max_hp <= e.get("max_hp", 99)]
    t = _best(ts, lambda x: (x.kw("blocker"), x.ap))
    if t:
        t.rested = True
        g.log(f"  レスト -> {t}")
        _note_rested_by_effect(g, opp, t)


def a_recover(g, p, e, c, u):
    ts = [x for x in p.units if x.damage > 0]
    if p.base and p.base.damage > 0 and e.get("include_base", True):
        ts.append(p.base)
    t = _best(ts, lambda x: x.damage)
    if t:
        t.damage = max(0, t.damage - e["amount"])


def a_buff(g, p, e, c, u):
    amt, scope = e["amount"], e.get("target", "one")
    if scope == "self" and u is not None:
        u.temp_ap += amt
    elif scope == "all":
        for x in p.units:
            x.temp_ap += amt
    else:
        t = _best([x for x in p.units if g.can_attack(x)] or p.units, lambda x: x.ap)
        if t:
            t.temp_ap += amt


def a_deploy_self(g, p, e, c, u):
    if c.type == "base":
        g.play_base(p, c, free=True, from_hand=False)
        return True
    if c.type == "unit" and len(p.units) < g.cfg["max_units"]:
        g.play_unit(p, c, free=True, from_hand=False)
        return True
    return False


def a_to_hand(g, p, e, c, u):
    p.hand.append(c)
    return True


def a_shield_damage(g, p, e, c, u):
    g.hit_shield_area(g.opp(p), e.get("amount", 1), from_attack=False)


def _own_ping_target(g, p, amt, exclude=None):
    """自軍へのダメージ先: 『ダメージを受けていればドロー』持ち > HPが残る最大HP > 仕方なく任意。"""
    cands = [x for x in p.units if x is not exclude]
    if not cands:
        return None
    def wants(x):
        return any(e.get("if_damaged") for e in x.card.effects) and x.damage == 0
    safe = [x for x in cands if x.hp > amt]
    if safe:
        return max(safe, key=lambda x: (wants(x), x.kw("repair"), x.hp))
    return min(cands, key=Unit.value)


def _note_self_destroy(g, p, c):
    """自分のカードの効果で自軍ユニットが破壊されたことを記録（アクシズの条件用）。"""
    if c is not None:
        p.stats.setdefault("self_destroyed_traits", set()).update(c.traits)


def a_ping_both(g, p, e, c, u):
    """自軍ユニット1体と敵ユニット1体を選び、それぞれにダメージ（両方選べる時のみ）。"""
    opp = g.opp(p)
    amt = e.get("amount", 1)
    if not p.units or not opp.units:
        return
    # 敵から受ける効果ダメージを軽減するユニット（Silver Bullet など）には軽減後の値で入る
    eff = lambda x: max(0, amt - x.kw("effect_dr") - getattr(x, "dr_turn", 0))
    kill = [t for t in opp.units if t.hp <= eff(t)]
    t = _best(kill, Unit.value) or _best(opp.units, lambda x: (eff(x) > 0, x.hp - eff(x) <= 2, x.ap))
    p.stats["ping"] = p.stats.get("ping", 0) + 1
    if t.hp <= eff(t):
        p.stats["ping_kill"] = p.stats.get("ping_kill", 0) + 1
    mine = _own_ping_target(g, p, amt)
    g.log(f"  ピン{amt}: 自{mine} / 敵{t}" + ("（軽減で0）" if eff(t) == 0 else ""))
    t.damage += eff(t)
    mine.damage += amt
    if t.hp <= 0:
        g.destroy_unit(opp, t)
    if mine.hp <= 0:
        g.destroy_unit(p, mine)
        _note_self_destroy(g, p, c)


def a_wipe(g, p, e, c, u):
    """全ユニット（自軍含む）のうち Lv.max_level 以下を破壊。"""
    lv = e.get("max_level", 4)
    for q in (g.opp(p), p):
        for x in [x for x in q.units if x.card.level <= lv]:
            g.destroy_unit(q, x)


def a_shield_to_hand(g, p, e, c, u):
    p.stats["shield_recover"] = p.stats.get("shield_recover", 0) + e.get("n", 1)
    for _ in range(e.get("n", 1)):
        if p.shields:
            s = p.shields.pop()
            p.hand.append(s)
            p.seen.add(s.id)


def a_mark_draw_on_destroy(g, p, e, c, u):
    n = e.get("n", 2)
    ranked = sorted(p.units, key=lambda x: (x is u, g.can_attack(x), x.ap), reverse=True)
    for x in ranked[:n]:
        x.flags.add("draw_on_destroy")


def a_bounce_lowest(g, p, e, c, u):
    """(任意コスト: 手札 discard 枚を捨てる) 最低Lvの敵ユニット1体をデッキ下へ。"""
    opp = g.opp(p)
    if not opp.units:
        return
    low = min(x.card.level for x in opp.units)
    t = _best([x for x in opp.units if x.card.level == low], Unit.value)
    cost = e.get("discard", 0)
    if len(p.hand) < cost or not g.ais[p.idx].accept_optional(g, p, "bounce", t, cost):
        return
    for _ in range(cost):
        d = g.ais[p.idx].choose_discard(g, p)
        p.hand.remove(d)
        p.trash.append(d)
    opp.units.remove(t)
    if not t.card.keywords.get("token"):      # 5-17-2-5: トークンは除外
        opp.deck.insert(0, t.card)
    if t.pilot:
        opp.deck.insert(0, t.pilot)
    g.log(f"  バウンス(デッキ下) -> {t}")


def trash_fuel(p, e):
    traits = set(e.get("traits", []))
    return [x for x in p.trash if x.type == "unit" and (not traits or traits & set(x.traits))]


def a_exile_trash_damage(g, p, e, c, u):
    fuel = trash_fuel(p, e)
    n = e.get("exile", 3)
    opp = g.opp(p)
    if len(fuel) < n or not opp.units:
        return
    for x in fuel[:n]:
        p.trash.remove(x)
        p.exile.append(x)
    a_damage(g, p, {"amount": e.get("amount", 2)}, c, u)


def a_recover_self(g, p, e, c, u):
    if u is not None:
        u.damage = max(0, u.damage - e["amount"])


def _trash_cards(p, e):
    traits = set(e.get("traits", []))
    return [x for x in p.trash if (e.get("any_type") or x.type == "unit")
            and (not traits or traits & set(x.traits))]


def a_exile_trash_battle(g, p, e, c, u):
    """(任意) トラッシュの指定カードを除外し、このユニットと敵ユニット1体でダメージステップのみのバトル。"""
    opp = g.opp(p)
    fuel = _trash_cards(p, e)
    n = e.get("exile", 3)
    if u is None or u not in p.units or len(fuel) < n or not opp.units:
        return
    fs = u.kw("first_strike")
    def good(t):
        kills = u.ap >= t.hp
        survives = t.ap < u.hp or (fs and kills and not t.kw("first_strike"))
        return kills, survives
    cands = [t for t in opp.units if good(t)[0]]
    safe = [t for t in cands if good(t)[1]]
    t = _best(safe, Unit.value) or _best([t for t in cands if t.value() > u.value()], Unit.value)
    if t is None:
        return
    for x in fuel[:n]:
        p.trash.remove(x)
        p.exile.append(x)
    g.log(f"  強制バトル {u} vs {t}")
    g.battle(p, u, opp, t)


def a_scry_trash(g, p, e, c, u):
    """デッキ上n枚を見て、1枚を残し他をトラッシュへ。条件を満たせば手札に加える（プルトゥエルブ）。"""
    n = min(e.get("n", 2), len(p.deck))
    if n <= 0:
        return
    top = [p.deck.pop() for _ in range(n)]
    keep = max(top, key=lambda x: (x.type == "unit", -x.cost))
    top.remove(keep)
    low = any(len(q.shields) <= e.get("shield_max", 3) for q in g.players)
    if low:
        p.hand.append(keep)
        p.seen.add(keep.id)
        g.log(f"  デッキを見て {keep.name} を手札へ")
    else:
        p.deck.append(keep)
        g.log(f"  デッキを見て {keep.name} を上に戻した")
    for x in top:
        p.trash.append(x)


def a_bottom_deck(g, p, e, c, u):
    """敵ユニット1体を持ち主のデッキの下に戻す（シャア専用ズゴック）。"""
    opp, ts = _enemy_targets(g, p, e)
    ts = [t for t in ts if not t.card.keywords.get("token")]
    t = _best(ts, Unit.value)
    if t is None:
        return
    opp.units.remove(t)
    if t.pilot is not None:
        opp.deck.insert(0, t.pilot)
    opp.deck.insert(0, t.card)
    g.log(f"  {t} をデッキの下へ")


def _note_shield_destroyed(g, p, attacker):
    """自軍ユニットが相手のシールドを破壊したときの誘発（サイコ・ガンダム、白ヒイロ等）。"""
    pl = getattr(attacker, "pilot", None)
    for e in (pl.effects if pl is not None else []):   # このユニットがシールドを破壊したとき（パイロット側の効果）
        if e.get("trigger") == "self_shield_destroyed" and e.get("action") in ACTIONS:
            g.log(f"  {pl.name}: シールド破壊時の効果")
            ACTIONS[e["action"]](g, p, e, pl, attacker)
    for x in list(p.units):
        for e in x.card.effects:
            if e.get("trigger") != "ally_shield_destroyed":
                continue
            if e.get("if_paired") and x.pilot is None:
                continue
            if e.get("if_pilot_trait") and not (x.pilot and set(e["if_pilot_trait"]) & set(x.pilot.traits)):
                continue
            if e.get("require_attacker_trait") and e["require_attacker_trait"] not in attacker.card.traits:
                continue
            before = x.damage
            x.damage = max(0, x.damage - e.get("amount", 2))
            if x.damage < before:
                _note_hp_recovered(g, p, x)


def _note_hp_recovered(g, p, u):
    """HPが回復したときの誘発（フォウ・ムラサメ）。"""
    for i, e in enumerate(u.pilot.effects if u.pilot else []):
        if e.get("trigger") != "hp_recovered":
            continue
        if e.get("if_link") and not u.is_link:
            continue
        if e.get("own_turn_only") and g.active != p.idx:
            continue
        if e.get("max_hand") is not None and len(p.hand) > e["max_hand"]:
            continue
        key = (id(u), "hp_rec", i)
        if key in p.once:
            continue
        p.once.add(key)
        g.draw(p, e.get("n", 1))


def a_trash_to_hand(g, p, e, c, u):
    """トラッシュから条件に合うカード1枚を手札へ（シャンブロ）。"""
    tr = set(e.get("traits", []))
    want = e.get("type")
    cands = [x for x in p.trash if (want is None or x.type == want) and (not tr or tr & set(x.traits))]
    if not cands:
        return
    pick = max(cands, key=lambda x: (x.ap + x.hp, -x.cost))
    p.trash.remove(pick)
    p.hand.append(pick)
    g.log(f"  トラッシュから {pick.name} を手札へ")


def a_revive_trash(g, p, e, c, u):
    """トラッシュのLv条件・特徴を満たすユニットを場に出す（深淵からの煌めき）。"""
    tr = set(e.get("traits", []))
    lim = e.get("max_level", 99)
    cands = [x for x in p.trash if x.type == "unit" and x.level <= lim and (not tr or tr & set(x.traits))]
    if not cands or len(p.units) >= g.cfg["max_units"]:
        return
    pick = max(cands, key=lambda x: (x.ap + x.hp))
    p.trash.remove(pick)
    t = g.play_unit(p, pick, free=True, from_hand=False)
    if t is not None and e.get("rested"):
        t.rested = True
    g.log(f"  トラッシュから {pick.name} を配備")


def a_team_buff_traits(g, p, e, c, u):
    """味方の(特徴)ユニット全体にこのターンAP+X（シャア ST11）。"""
    tr = e.get("trait")
    for x in p.units:
        if tr is None or tr in x.card.traits:
            x.temp_ap += e.get("amount", 1)


def a_exile_opp_trash(g, p, e, c, u):
    """相手のトラッシュからユニットn枚をゲームから除外（ガンダム・ファラクト）。"""
    opp = g.opp(p)
    want = e.get("type")
    cands = [x for x in opp.trash if want is None or x.type == want]
    for x in cands[:e.get("n", 2)]:
        opp.trash.remove(x)


def a_token_strike(g, p, e, c, u):
    """自分のユニットトークン1体と敵ユニット1体で、ダメージステップのみのバトル（キュベレイ）。"""
    toks = [x for x in p.units if x.card.id.startswith("TOKEN") and x.ap > 0]
    opp = g.opp(p)
    if not toks or not opp.units:
        return
    tk = max(toks, key=lambda x: x.ap)
    kill = [t for t in opp.units if t.hp <= tk.ap]
    t = max(kill or opp.units, key=lambda x: x.value())
    g.log(f"  {tk} と {t} がダメージステップのみのバトル")
    t.damage += tk.ap
    tk.damage += t.ap
    if t.hp <= 0:
        g.destroy_unit(opp, t)
    if tk in p.units and tk.hp <= 0:
        g.destroy_unit(p, tk)


def a_redirect_attack(g, p, e, c, u):
    """戦闘中の敵ユニットの攻撃対象を、自分のレスト中の(特徴)ユニットに変更（苦難を越えて）。"""
    tr = e.get("trait")
    cands = [x for x in p.units if x.rested and (tr is None or tr in x.card.traits)]
    if cands:
        g._redirect = min(cands, key=lambda x: x.value())


def _note_ex_spent(g, p):
    """EXリソースを使い切ったとき、リンク中のパイロットがレストEXリソースを1個置く（スレッタLv5）。"""
    if p.ex_res > 0:
        return
    for x in list(p.units):
        if x.pilot is None or not x.is_link:
            continue
        for i, e in enumerate(x.pilot.effects):
            if e.get("trigger") != "ex_spent_refill":
                continue
            key = (id(x), "ex_refill", i)
            if key in p.once:
                continue
            p.once.add(key)
            p.ex_res += 1


def _note_ex_exiled(g, p):
    """EXリソースが除外されたとき、自軍1体の受けるダメージを3軽減（ガンダム・キャリバーン）。"""
    for x in list(p.units):
        for i, e in enumerate(x.card.effects):
            if e.get("trigger") != "ex_exiled":
                continue
            key = (id(x), "ex_exiled", i)
            if key in p.once:
                continue
            p.once.add(key)
            tgt = max(p.units, key=lambda y: y.value())
            tgt.dr_turn = max(tgt.dr_turn, e.get("amount", 3))


def a_dig(g, p, e, c, u):
    p.stats["dig"] = p.stats.get("dig", 0) + 1
    """デッキ上n枚から条件に合うユニット1枚を手札へ、残りはランダムにデッキ下。"""
    n = min(e.get("n", 3), len(p.deck))
    top = [p.deck.pop() for _ in range(n)]
    traits = set(e.get("traits", []))
    if e.get("types"):
        want = set(e["types"])
    elif e.get("any_type"):
        want = None
    else:
        want = {e.get("type", "unit")}
    hits = [x for x in top if (want is None or x.type in want) and (not traits or traits & set(x.traits))]
    pick = max(hits, key=lambda x: (x.level, x.cost)) if hits else None
    if pick:
        top.remove(pick)
        p.hand.append(pick)
        p.seen.add(pick.id)
    g.rng.shuffle(top)
    for x in top:
        p.deck.insert(0, x)


def a_scry(g, p, e, c, u):
    if not p.deck:
        return
    top = p.deck[-1]
    if top.level > p.level + 2 or (top.type == "command" and top.cost > p.level):
        p.deck.insert(0, p.deck.pop())


def a_ex_resource(g, p, e, c, u):
    p.ex_res += e.get("n", 1)


def a_deploy_token(g, p, e, c, u):
    p.stats["tokens"] = p.stats.get("tokens", 0) + e.get("n", 1)
    tk = token_card(e["name"], e["ap"], e["hp"], e.get("traits", ()), e.get("keywords"))
    for _ in range(e.get("n", 1)):
        if len(p.units) >= g.cfg["max_units"]:
            break
        t = g.play_unit(p, tk, free=True, from_hand=False)
        if t is not None and e.get("rested"):
            t.rested = True


def a_draw_discard(g, p, e, c, u):
    """先に n 枚引き、d 枚捨てる（捨てたのが〔必殺技〕ならメイン発動: sm_on_discard）。"""
    g.draw(p, e.get("n", 1))
    for _ in range(e.get("d", 1)):
        if not p.hand:
            return
        d = g.ais[p.idx].choose_discard(g, p, prefer_sm=bool(e.get("sm_on_discard")))
        p.hand.remove(d)
        p.trash.append(d)
        if e.get("sm_on_discard") and d.type == "command" and "Special Move" in d.traits:
            g.log(f"  捨てた {d.name} のメインを発動")
            g.activate_main_of(p, d, u)
            g.pair_from_trash(p, d)


def a_discard_draw(g, p, e, c, u):
    if not p.hand:
        return
    d = g.ais[p.idx].choose_discard(g, p)
    p.hand.remove(d)
    p.trash.append(d)
    g.draw(p, e.get("n", 2))


def a_debuff_ap(g, p, e, c, u):
    opp = g.opp(p)
    if e.get("battle"):
        g._battle_debuff = getattr(g, "_battle_debuff", 0) + e.get("amount", 2)
        return
    # 「このターン中AP-2」: 自分のターンなら、いま攻撃している相手 → これから殴れる(レスト中の)相手 の順で選ぶ
    bt = getattr(g, "_battling", None)
    if g.active == p.idx and bt is not None and bt in opp.units and bt.ap > 0 and getattr(g, "_attacker", None) in p.units:
        t = bt
    elif g.active == p.idx:
        t = _best(opp.units, lambda x: (x.rested and x.ap > 0, x.ap))
    else:
        t = _best(opp.units, lambda x: (not x.rested, x.ap))
    if t:
        t.temp_ap -= e.get("amount", 2)
        g.log(f"  AP-{e.get('amount', 2)} -> {t}")


def a_grant_flag(g, p, e, c, u):
    """自軍ユニットに一時キーワード付与。target=self か name_contains で対象指定。"""
    if e.get("target") == "self":
        ts = [u] if u is not None else []
    else:
        ts = [x for x in p.units if e.get("name_contains", "") in x.card.name]
    t = _best([x for x in ts if x is not None], lambda x: x.ap)
    if t:
        t.flags.add(e["flag"])


def a_activate_pilot_main(g, p, e, c, u):
    if u is not None and u.pilot is not None and u.pilot.type == "command":
        g.log(f"  {u.pilot.name} のメインを再発動")
        g.activate_main_of(p, u.pilot, u)


def a_untap_resource(g, p, e, c, u):
    if p.res_rested > 0:
        p.res_rested -= 1
        p.res_active += 1


def a_exile_trash_recur(g, p, e, c, u):
    """(任意) トラッシュの指定ユニット n 枚を除外し、指定特徴のカード1枚をトラッシュから手札へ。"""
    fuel = [x for x in p.trash if x.type == "unit" and set(e.get("traits", [])) & set(x.traits)]
    wants = [x for x in p.trash if set(e.get("get_traits", [])) & set(x.traits) and x not in fuel]
    n = e.get("exile", 2)
    if len(fuel) < n or not wants:
        return
    for x in fuel[:n]:
        p.trash.remove(x)
        p.exile.append(x)
    pick = max(wants, key=lambda x: x.level)
    p.trash.remove(pick)
    p.hand.append(pick)


def a_exile_trash_shield(g, p, e, c, u):
    """(任意) トラッシュの指定カード n 枚を除外し、相手シールドエリア先頭に amount ダメージ。"""
    fuel = [x for x in p.trash if set(e.get("traits", [])) & set(x.traits)
            and (not e.get("type") or x.type == e["type"])]
    n = e.get("exile", 2)
    if len(fuel) < n:
        return
    for x in fuel[:n]:
        p.trash.remove(x)
        p.exile.append(x)
    g.hit_shield_area(g.opp(p), e.get("amount", 5), from_attack=False)


def a_mill(g, p, e, c, u):
    for _ in range(min(e.get("n", 1), len(p.deck))):
        p.trash.append(p.deck.pop())


def a_activate_self_main(g, p, e, c, u):
    g.activate_main_of(p, c, u)


_AS_UNIT: dict = {}


def a_burst_as_unit(g, p, e, c, u):
    """(バースト) トラッシュに指定特徴が n 枚以上あれば AP/HP 指定のユニットとして配備、なければ手札へ。"""
    need_tr, need_n = e.get("if_trash", ["MF", 3])
    if (sum(1 for x in p.trash if need_tr in x.traits) >= need_n
            and len(p.units) < g.cfg["max_units"]):
        if c.id not in _AS_UNIT:
            _AS_UNIT[c.id] = CardDef(id=c.id + ":unit", name=c.name + " (Unit)", type="unit", color=c.color,
                                     level=c.level, cost=c.cost, ap=e.get("ap", 3), hp=e.get("hp", 3),
                                     traits=list(c.traits), origin=c)
        g.play_unit(p, _AS_UNIT[c.id], free=True, from_hand=False)
    else:
        p.hand.append(c)
    return True


def a_base_buff(g, p, e, c, u):
    """(ベース起動) このベースをレスト: 条件を満たせば自軍ユニット1体 AP+X。"""
    b = p.base
    if b is None or b.rested:
        return
    tr = e.get("need_link_trait")
    if tr and not any(x.is_link and tr in x.card.traits for x in p.units):
        return
    ready = [x for x in p.units if g.can_attack(x)]
    if not ready:
        return
    b.rested = True
    max(ready, key=lambda x: x.ap).temp_ap += e.get("amount", 2)


def a_token_haste(g, p, e, c, u):
    tr = e.get("traits", [])
    for x in p.units:
        if x.card.keywords.get("token") and set(tr) & set(x.card.traits) and x.deployed_turn == g.turn:
            x.deployed_turn = -1
            break


ACTIONS = {
    "trait_dmg_bonus": lambda g, p, e, c, u: None,
    "bottom_deck": a_bottom_deck,
    "trash_to_hand": a_trash_to_hand, "revive_trash": a_revive_trash, "team_buff_traits": a_team_buff_traits,
    "exile_opp_trash": a_exile_opp_trash, "token_strike": a_token_strike, "redirect_attack": a_redirect_attack,
    "noop": lambda *a: None, "untargetable_with_allies": lambda *a: None, "grant_kw_if_ally": lambda *a: None,
    "protect_marine_small": lambda *a: None,
    "draw": a_draw, "damage": a_damage, "destroy": a_destroy, "rest": a_rest,
    "recover": a_recover, "buff": a_buff, "deploy_self": a_deploy_self,
    "to_hand": a_to_hand, "shield_damage": a_shield_damage,
    "ping_both": a_ping_both, "wipe": a_wipe, "shield_to_hand": a_shield_to_hand,
    "mark_draw_on_destroy": a_mark_draw_on_destroy, "bounce_lowest": a_bounce_lowest,
    "exile_trash_damage": a_exile_trash_damage,
    "recover_self": a_recover_self, "exile_trash_battle": a_exile_trash_battle,
    "dig": a_dig, "scry": a_scry, "ex_resource": a_ex_resource,
    "deploy_token": a_deploy_token, "draw_discard": a_draw_discard, "discard_draw": a_discard_draw,
    "debuff_ap": a_debuff_ap, "grant_flag": a_grant_flag, "activate_pilot_main": a_activate_pilot_main,
    "untap_resource": a_untap_resource, "exile_trash_recur": a_exile_trash_recur,
    "exile_trash_shield": a_exile_trash_shield, "mill": a_mill, "activate_self_main": a_activate_self_main,
    "burst_as_unit": a_burst_as_unit, "base_buff": a_base_buff, "token_haste": a_token_haste,
    "bounce_hand": a_bounce_hand, "damage_all": a_damage_all, "multi": a_multi, "set_active": a_set_active,
    "pair_from_trash": a_pair_from_trash, "mill_check": a_mill_check,
    "grant_dr": a_grant_damage_reduction, "scry_trash": a_scry_trash, "team_buff": a_team_buff, "deploy_from_hand": a_deploy_from_hand,
    "sacrifice_destroy": a_sacrifice_destroy, "pay_then": a_pay_then,
    "discard": a_discard, "noop": a_noop,
    "deploy_from_trash": a_deploy_from_trash, "to_hand_from_trash": a_to_hand_from_trash, "ping_enemies": a_ping_enemies, "damage_le_self": a_damage_le_self,
    "banshee_reset": a_banshee_reset, "base_token": a_base_token,
}


def run_effects(g: Game, owner: Player, card: CardDef, trigger: str, unit: Unit | None, extra=None) -> bool:
    moved = False
    for i, e in enumerate(card.effects):
        if e.get("trigger") != trigger or g.winner is not None:
            continue
        if e.get("if_link") and not (unit is not None and unit.is_link):
            continue
        if e.get("min_level", 0) > owner.level:
            continue
        if e.get("if_damaged") and not (unit is not None and unit.damage > 0):
            continue
        if e.get("if_paired") and not (unit is not None and unit.pilot is not None):
            continue
        if "if_pilot_level" in e and not (unit is not None and unit.pilot is not None
                                          and unit.pilot.level >= e["if_pilot_level"]):
            continue
        if "if_self_ap" in e and not (unit is not None and unit.ap >= e["if_self_ap"]):
            continue
        if e.get("if_name_in_trash") and not any(e["if_name_in_trash"] in x.name for x in owner.trash):
            continue
        if e.get("unless_name_in_trash") and any(e["unless_name_in_trash"] in x.name for x in owner.trash):
            continue
        if e.get("once") and trigger not in ("activate_main", "activate_action"):
            key = (id(unit), card.id, i)
            if key in owner.once:
                continue
            owner.once.add(key)
        if e.get("if_ally_color") and not (extra and extra.get("paired_unit") is not None
                                           and extra["paired_unit"].card.color == e["if_ally_color"]):
            continue
        if "if_enemy_units_min" in e and len(g.opp(owner).units) < e["if_enemy_units_min"]:
            continue
        if "if_enemy_units_max" in e and len(g.opp(owner).units) > e["if_enemy_units_max"]:
            continue
        if e.get("if_opp_turn") and g.active == owner.idx:
            continue
        if e.get("if_face") and getattr(g, "_battling", None) is not None:
            continue
        if "if_other_ally_trait" in e and not any(x is not unit and e["if_other_ally_trait"] in x.card.traits
                                                    for x in owner.units):
            continue
        if "if_any_shields_le" in e and not any(len(q.shields) <= e["if_any_shields_le"] for q in g.players):
            continue
        if e.get("if_own_turn") and g.active != owner.idx:
            continue
        if e.get("if_sm_used") and owner.sm_turn != g.turn:
            continue
        if "if_pilot_max_level" in e and not (unit is not None and unit.pilot is not None
                                              and unit.pilot.level <= e["if_pilot_max_level"]):
            continue
        if "if_pilot_color" in e and not (unit is not None and unit.pilot is not None
                                          and unit.pilot.color == e["if_pilot_color"]):
            continue
        if "if_pilot_trait" in e and not (unit is not None and unit.pilot is not None
                                          and set(e["if_pilot_trait"]) & set(unit.pilot.traits)):
            continue
        if "if_named_unit" in e and not any(e["if_named_unit"] in x.card.name for x in owner.units):
            continue
        if "require_ally_trait" in e:
            tr = e["require_ally_trait"]
            # 破壊された自身も(海洋)ユニットとして数える（カプルは単体で条件を満たす）
            own = (unit.card.traits if unit is not None else [])
            if not (tr in own or any(tr in x.card.traits for x in owner.units)):
                continue
        if "if_trash_trait_min" in e:
            tr, need = e["if_trash_trait_min"]
            if sum(1 for x in owner.trash if tr in x.traits) < need:
                continue
        if "if_trash_trait" in e:
            tr, need = e["if_trash_trait"]
            if sum(1 for x in owner.trash if tr in x.traits) < need:
                continue
        if "if_unit_trait" in e and not (unit is not None and set(e["if_unit_trait"]) & set(unit.card.traits)):
            continue
        fn = ACTIONS.get(e["action"])
        if fn is None:
            raise ValueError(f"未実装アクション: {e['action']} ({card})")
        moved = bool(fn(g, owner, e, card, unit)) or moved
    g.check_rules()
    return moved
