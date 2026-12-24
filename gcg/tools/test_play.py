"""対戦モードの検証: test_play.py [試合数] [相手AIの接尾辞]
・あなたのコマンド／【アクション】／バーストが、本人の答えなしに使われないこと
・質問に答えてやり直しても、それまでの経過が変わらないこと"""
import sys,os,random,collections,time
R=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); os.chdir(R); sys.path[:0]=["py","tools"]
import fuzz; fuzz.ini()
import sim,play
def deck(rng,must):
    d=collections.Counter(c.id for c in fuzz.deck(rng,must)); return dict(d)
def game(seed,suf,ids,never):
    rng=random.Random(seed); s=play.Session(deck(rng,ids[seed%len(ids)]),deck(rng,None),rng.choice(["aggro2","default","trade"])+suf,seed,seed%2)
    use=cmd=0; kinds=collections.Counter(); log=[]; prev=[]; r=s.start(); slow=0
    for _ in range(900):
        while "ask" in r:
            q=r["ask"]; kinds[q["kind"]]+=1; assert q["log"][:len(prev)]==prev,("経過が変わった",seed,prev[-3:],q["log"][len(prev)-3:len(prev)]); prev=q["log"]
            assert q["options"] and len(q["options"])>=1
            o=rng.choice(q["options"])
            if q["kind"]=="action":
                if never: o=q["options"][-2]
                elif rng.random()<.6: o=q["options"][0]
                if isinstance(o["v"],int): use+=1
            t=time.time(); r=s.answer(o["v"]); slow=max(slow,time.time()-t)
        assert r["log"][:len(prev)]==prev,("経過が変わった",seed); log+=r["log"]; prev=[]
        if r["over"]: break
        A=r["actions"]
        if A and rng.random()<.8:
            i=rng.randrange(len(A)); cmd+=A[i]["kind"]=="command"; r=s.act(i)
        else: r=s.end_turn()
    mine=sum("アクション】" in l and "あなた:" in l.split("】",1)[1] for l in log); assert mine==use,("本人の答えなしの【アクション】",seed,mine,use)
    if r["result"]:                                   # 学習用の棋譜がそろっているか
        q=r["kifu"]; assert q["win"]==(r["result"]=="win") and sum(q["deck"].values())==50
        import ai_nn
        for t in q["turns"]:
            for e in [t["s"],t["o"],*t.get("alt",[])]: assert len(e)==4 and len(e[0])==63 and len(e[2])<=6 and all(len(u[2])==ai_nn.ND for u in e[2]+e[3])
        KF.append((len(q["turns"]),sum(len(t.get("alt",[])) for t in q["turns"]),len(__import__("json").dumps(q))))
    return kinds,use,cmd,slow
KF=[]
if __name__=="__main__":
    n=int(sys.argv[1]) if len(sys.argv)>1 else 200; suf=sys.argv[2] if len(sys.argv)>2 else ""; ids=[i for i,c in sim._POOL.items()]; act=[i for i in ids if sim._POOL[i].keywords.get("action") or any(e.get("trigger")=="activate_action" for e in sim._POOL[i].effects)]
    K=collections.Counter(); U=0; S=0; bad=0
    for k in range(n):
        try: a,u,c,t=game(k,suf,act if k%2 else ids,k%5==0); K+=a; U+=u; S=max(S,t)
        except Exception as e:
            import traceback; bad+=1
            if bad<4: print("×",k,traceback.format_exc()[-900:])
    print(f"対戦モード検証 {n-bad}/{n} 合格　質問 {dict(K)}　【アクション】使用 {U}　最長の応答 {S:.1f}秒　棋譜 {len(KF)}件・平均{sum(k[0] for k in KF)/max(1,len(KF)):.0f}局面・比較{sum(k[1] for k in KF)/max(1,len(KF)):.0f}組・{sum(k[2] for k in KF)/max(1,len(KF))/1000:.0f}KB"); sys.exit(1 if bad else 0)
