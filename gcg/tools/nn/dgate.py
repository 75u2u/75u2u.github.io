"""カード入れ替えの審査（対戦AIは固定）: 候補を上から順に、
 ①新しい乱数で優勝デッキ全体への勝率が入れ替え前より高い ②入れ替え前と、これまでの版すべてに直接対戦で50%以上 → 両方満たせば正式な新版。だめなら次の候補"""
import os
import dv,json,multiprocessing as mp,pickle,os,datetime,time
N=os.path.join(os.path.dirname(os.path.abspath(__file__)),"")+""
def direct(j):
    d,a,o,oa,seed=j; g=dv.gen.engine.Game(dv.gen.cards(d),dv.gen.cards(o),dv.gen.make_ai(a+"_K"),dv.gen.make_ai(oa+"_K"),seed=seed,first=seed%2); g.run(); return 1 if g.winner==0 else .5 if g.winner is None else 0
if __name__=="__main__":
    dv.ini(); C={}; O={}; t=time.time()
    for f in("v1.json","v2.json","v3.json"):
        for k,(w,d,a) in json.load(open(N+f)).items():
            s,nm,z=k.split("|")
            if z=="0": O[nm]=(d,a)
            else: C.setdefault(s,[]).append((w,f+k,d,a,nm))
    L=json.load(open(N+"deck_ledger.json")) if os.path.exists(N+"deck_ledger.json") else {}
    old={d["id"]:d for d in json.load(open("data/sample_decks.json"))["decks"]}
    if not L and "nn_control" in old: L={"control":[{"name":"v2.0.0のNN構築","cards":old["nn_control"]["cards"],"ai":old["nn_control"]["ai"],"date":"2026-12-23"}]}
    sd=5*10**9; T=[]
    with mp.Pool(2,initializer=dv.ini) as ex:
        for s,l in C.items():
            top=sorted(l,key=lambda x:-x[0])[:6]; D={x[1]:(x[2],x[3]) for x in top}
            for x in top: D["0|"+x[4]]=O[x[4]]
            W,t1=dv.evals(ex,D,12,sd); sd+=10**7; T+=t1; print(s,"候補の再試合",{k[:34]:round(v*100,1) for k,v in W.items()},round(time.time()-t),flush=True)
            for x in sorted(top,key=lambda x:-W[x[1]]):
                b="0|"+x[4]; W2,t2=dv.evals(ex,{"new":D[x[1]],"old":D[b]},24,sd); sd+=10**7; T+=t2
                olds=[{"name":"入れ替え前","cards":D[b][0],"ai":D[b][1]}]+[v for v in L.get(s,[]) if v["cards"]!=D[b][0]]; vs={}
                for v in olds:
                    r=ex.map(direct,[(x[2],x[3],v["cards"],v["ai"],sd+i) for i in range(400)],chunksize=8); sd+=10**5; vs[v["name"]]=round(sum(r)/4,1)
                ok=W2["new"]>W2["old"] and all(v>=50 for v in vs.values()); print(" ",x[1],x[4],f"優勝デッキ相手 {W2['old']*100:.1f} → {W2['new']*100:.1f}","旧版との直接対戦",vs,"正式" if ok else "不採用",round(time.time()-t),flush=True)
                if ok:
                    L.setdefault(s,[]).append({"name":f"第{len(L.get(s,[]))+1}版","from":x[4],"cards":x[2],"ai":x[3],"base":D[b][0],"date":datetime.date.today().isoformat(),"env":[round(W2["old"]*100,1),round(W2["new"]*100,1)],"vs":vs}); break
    json.dump(L,open(N+"deck_ledger.json","w"),ensure_ascii=False,indent=1); pickle.dump(T,open(N+"g1.pkl","wb")); print("END")
