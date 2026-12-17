"""局面の特徴量（numpy 不要）。ai_value.py と同じ定義。"""
import math


def _side_public(q, pre, out):
    us = q.units
    out[pre + "shields"] = len(q.shields)
    out[pre + "base_hp"] = q.base.hp if q.base else 0
    out[pre + "level"] = q.level
    out[pre + "hand"] = len(q.hand)
    out[pre + "deck"] = len(q.deck)
    out[pre + "trash"] = len(q.trash)
    out[pre + "n_units"] = len(us)
    out[pre + "sum_ap"] = sum(u.ap for u in us)
    out[pre + "sum_hp"] = sum(u.hp for u in us)
    out[pre + "max_ap"] = max((u.ap for u in us), default=0)
    out[pre + "max_hp"] = max((u.hp for u in us), default=0)
    out[pre + "n_blockers"] = sum(1 for u in us if u.kw("blocker"))
    out[pre + "n_link"] = sum(1 for u in us if u.is_link)
    out[pre + "n_piloted"] = sum(1 for u in us if u.pilot is not None)
    out[pre + "n_rested"] = sum(1 for u in us if u.rested)
    out[pre + "sum_cost"] = sum((u.card.cost or 0) + (u.pilot.cost if u.pilot is not None else 0) for u in us)
    out[pre + "n_big"] = sum(1 for u in us if (u.card.level or 0) >= 5)
    out[pre + "trash_sm"] = sum(1 for c in q.trash if c.type == "command" and "Special Move" in (c.traits or ()))
    out[pre + "trash_units"] = sum(1 for c in q.trash if c.type == "unit")


def feat_dict(g, me: int):
    p, o = g.players[me], g.players[1 - me]
    out = {"turn": g.turn}
    _side_public(p, "my_", out)
    _side_public(o, "op_", out)
    # 自分だけが知っている情報（手札と自分のデッキの残り）
    h = p.hand
    lv = p.level
    out["h_units"] = sum(1 for c in h if c.type == "unit")
    out["h_pilots"] = sum(1 for c in h if c.type == "pilot")
    out["h_cmds"] = sum(1 for c in h if c.type == "command")
    out["h_bases"] = sum(1 for c in h if c.type == "base")
    out["h_sum_cost"] = sum(c.cost or 0 for c in h)
    out["h_playable_next"] = sum(1 for c in h if (c.level or 0) <= lv + 1)
    out["h_stuck"] = sum(1 for c in h if (c.level or 0) > lv + 2)
    out["h_max_lv"] = max((c.level or 0 for c in h), default=0)
    out["h_big_units"] = sum(1 for c in h if c.type == "unit" and (c.level or 0) >= 6)
    rest = p.deck + h
    ul = [c.level or 0 for c in rest if c.type == "unit"]
    out["d_avg_unit_lv"] = sum(ul) / len(ul) if ul else 0.0
    out["d_big_left"] = sum(1 for c in p.deck if c.type == "unit" and (c.level or 0) >= 6)
    out["d_cmd_left"] = sum(1 for c in p.deck if c.type == "command")
    # よく効く組み合わせ
    my_dur = out["my_shields"] + math.ceil(out["my_base_hp"] / 3)
    op_dur = out["op_shields"] + math.ceil(out["op_base_hp"] / 3)
    out["my_dur"] = my_dur; out["op_dur"] = op_dur
    out["dur_diff"] = my_dur - op_dur
    out["ap_diff"] = out["my_sum_ap"] - out["op_sum_ap"]
    out["units_diff"] = out["my_n_units"] - out["op_n_units"]
    out["hand_diff"] = out["my_hand"] - out["op_hand"]
    out["op_attackers_vs_my_dur"] = out["op_n_units"] - my_dur
    out["my_attackers_vs_op_dur"] = out["my_n_units"] - op_dur
    return out
