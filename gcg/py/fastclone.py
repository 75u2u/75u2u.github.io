"""Game の高速な複製。カード定義（CardDef）は不変なので共有し、変わる部分だけ作り直す。"""
import random
from engine import Game, Player, Unit

_USLOTS = Unit.__slots__


def _cu(u, owner):
    n = Unit.__new__(Unit)
    for s in _USLOTS:
        setattr(n, s, getattr(u, s))
    n.flags = set(u.flags)
    n.mods = u.mods[:]
    n.owner = owner
    return n


def _fix(v, um):
    """値の中の Unit 参照を新しい Unit に差し替え、入れ物は浅くコピーする。"""
    if isinstance(v, Unit):
        return um.get(id(v), v)
    if isinstance(v, list):
        return [um.get(id(x), x) if isinstance(x, Unit) else x for x in v]
    if isinstance(v, set):
        return set(v)
    if isinstance(v, dict):
        return dict(v)
    return v


def clone(g: Game) -> Game:
    h = Game.__new__(Game)
    um = {}
    ps = []
    for p in g.players:
        q = Player.__new__(Player)
        d = q.__dict__
        for k, v in p.__dict__.items():
            if k == "units":
                nu = [_cu(u, q) for u in v]
                for a, b in zip(v, nu): um[id(a)] = b
                d[k] = nu
            elif k == "base":
                if v is None: d[k] = None
                else:
                    b = _cu(v, q); um[id(v)] = b; d[k] = b
            elif k == "game":
                d[k] = h
            elif isinstance(v, list):
                d[k] = v[:]
            elif isinstance(v, (set, dict)):
                d[k] = v.copy()
            else:
                d[k] = v
        ps.append(q)
    for q in ps:                      # 肩代わり先（Unit への参照）を差し替える
        for u in q.units if q.base is None else q.units + [q.base]:
            if u.mods and any(m[0] == "guard" for m in u.mods):
                u.mods = [("guard", um.get(id(m[1]), m[1]), m[2]) if m[0] == "guard" else m for m in u.mods]
    hd = h.__dict__
    for k, v in g.__dict__.items():
        if k == "players": hd[k] = ps
        elif k == "rng":
            r = random.Random(); r.setstate(v.getstate()); hd[k] = r
        elif k == "logs": hd[k] = []
        elif k == "ais": hd[k] = v
        elif k == "cfg": hd[k] = v
        else: hd[k] = _fix(v, um)
    # プレイヤー属性に残った Unit 参照も差し替える
    for q in ps:
        for k, v in q.__dict__.items():
            if isinstance(v, Unit) and k != "base":
                q.__dict__[k] = um.get(id(v), v)
    h.verbose = False
    return h
