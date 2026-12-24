"""取り込んだデータで対戦が最後まで回ることを確かめる。失敗したら更新を保存しない。"""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "py")); os.chdir(ROOT)
import webapi
info = json.loads(webapi.init())
meta = json.load(open("data/meta_decks.json", encoding="utf-8"))["decks"]
assert info["cards"] > 500 and len(meta) >= 4, (info["cards"], len(meta))
bad = [d["id"] for d in meta if json.loads(webapi.validate(json.dumps(d["cards"])))]
import sim
assert sim.banlist()["restricted"].get("ST02-016", 9) <= 4 and sim.banlist_errors({"GD01-020": 1}, sim._POOL) or not sim.banlist()["banned"], "禁止・制限が効いていません"
sm = [d["id"] for d in json.load(open("data/sample_decks.json", encoding="utf-8"))["decks"] if json.loads(webapi.validate(json.dumps(d["cards"])))]
if sm:        # 改定で使えなくなったサンプルは外す
    s = json.load(open("data/sample_decks.json", encoding="utf-8")); s["decks"] = [d for d in s["decks"] if d["id"] not in sm]
    json.dump(s, open("data/sample_decks.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0); print("ルール違反になったサンプルを外しました:", sm)
un = [c["id"] for c in json.load(open("data/cards_gcg.json", encoding="utf-8"))["cards"] if c.get("unparsed")]
print("効果の一部が未対応のカード:", len(un), un[:20])
assert not bad, f"大会ルールに合わない優勝デッキ: {bad}"
a = meta[0]
for d in meta:
    r = json.loads(webapi.batch(json.dumps(a["cards"]), "aggro2", json.dumps(d["cards"]), d["ai"].replace("_s", ""), 4, 1))
    assert r["n"] == 4
r = json.loads(webapi.replay(json.dumps(a["cards"]), "default_s", json.dumps(meta[-1]["cards"]), meta[-1]["ai"], 3, json.dumps(["A", "B"])))
assert "勝者" in r["log"]
print(f"OK: カード {info['cards']}種 / 優勝デッキ {len(meta)}件")
# 自分で対戦するモード: 行動がある限り先頭の行動を選ぶだけの操作で、最後まで進むこと
import play
r = json.loads(play.new_game(json.dumps(a["cards"]), json.dumps(meta[-1]["cards"]), "default", 1, 0))
for _ in range(800):
    if "ask" in r:
        r = json.loads(play.do("answer", json.dumps(r["ask"]["options"][0]["v"])))
    elif r["over"]:
        break
    else:
        r = json.loads(play.do("act", "0")) if r["actions"] else json.loads(play.do("end", "null"))
assert r.get("over"), "対戦モードが終局まで進みません"
print("OK: 対戦モード")
