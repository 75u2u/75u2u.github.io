"""自己対戦の棋譜から学習した評価（numpy なし・ブラウザでも動く）。
  局面の特徴量 + 手作り評価の値 → 勝つ確率（ロジスティック回帰）。AIの性格（aggro2, mf …）ごとに1モデル。
  〇〇_L … 採用済みモデルを使う探索AI。モデルが無い性格は従来の 〇〇_s と同じ動き。
  〇〇_C … 検証中の候補モデルを使う探索AI（採用テスト用）。
"""
import json, math
import ai_value_feat as _F
from ai import PROFILES

MODELS = {}     # 採用済み {性格: {"mu","sd","w","b"}}
CAND = {}       # 候補
BASES = ("mf", "aggro2", "trade", "default", "g_def", "g_def_kd", "trade_kd")


def set_models(js, cand=False):
    d = json.loads(js) if isinstance(js, str) else (js or {})
    (CAND if cand else MODELS).clear()
    (CAND if cand else MODELS).update({k: v for k, v in d.items() if v})
    return len(d)


def feats(g, me, hand_eval):
    v = list(_F.feat_dict(g, me).values())
    v.append(max(-150.0, min(150.0, hand_eval)))
    return v


def predict(m, x):
    z = m["b"]
    c = m.get("clip", 4.0)
    for xi, mu, sd, w in zip(x, m["mu"], m["sd"], m["w"]):
        z += w * max(-c, min(c, (xi - mu) / sd))
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))


def base_of(name):
    for suf in ("_s", "_L", "_C"):
        if name.endswith(suf):
            return name[:-2]
    return name


def _learnify(base, suf, store, on):
    S = PROFILES[base + on]

    class L(S):
        learn_base = base

        def __init__(self, **kw):
            super().__init__(**kw)
            pm = (store.get(base) or {}).get("pm") or {}     # 学習で調整した判断基準（評価の重み）
            for k, v in pm.items():
                if k.startswith("s_"):
                    setattr(self, k, v)                       # 探索の設定（先読みの深さなど）は値そのもの
                elif k == "w_threat":
                    setattr(self, k, v)                       # 元が0の重みは値そのもの
                elif hasattr(self, k):
                    setattr(self, k, getattr(self, k) * v)    # それ以外は元の値に対する倍率

        def hand_eval(self, h, me):
            return S.hand_eval(self, h, me) if hasattr(S, "hand_eval") else S.s_eval(self, h, me)

        def s_eval(self, h, me):
            v = S.s_eval(self, h, me)         # 専用NNの評価（NNが無ければ手作り評価）
            m = store.get(base)
            if m is None or "w" not in m or h.winner is not None:
                return v
            a = m.get("alpha", 1.0)            # 学習した評価と手作り評価の混ぜ方（1=学習のみ）
            return a * (predict(m, feats(h, me, self.hand_eval(h, me))) - 0.5) * 200.0 + (1.0 - a) * v
    L.__name__ = suf + S.__name__
    PROFILES[base + "_" + suf] = L


def attach(on):
    for b in BASES:
        if b + on in PROFILES:
            _learnify(b, "L", MODELS, on)
            _learnify(b, "C", CAND, on)


attach("_s")      # ai_nn を読み込むと _N（専用NN）の上に付け替わる
