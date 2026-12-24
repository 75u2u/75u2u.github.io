"""デッキNNの提案を実際の対戦で確かめ、結果を学習データにも残す: dv.py seed games out.json data.pkl [sizes]"""
import os
import sys,json,random,pickle,time,multiprocessing as mp
import gen
def ini():
    global Q,ME,SA
    gen.init(); import deck_nn as Q
    gen.ai_nn.load(json.load(open("data/ai_nn.json"))); Q.load(json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"")+"deck_nn.json")))
    ME=[{**d,"ai":d["ai"].replace("_s","")} for d in json.load(open("data/meta_decks.json"))["decks"]]; SA={d["id"]:d for d in json.load(open("data/sample_decks.json"))["decks"]}
def prop(j):
    nm,d,ai,style,sizes,seed=j; P=gen.sim._POOL; cols={P[i].color for i in d}; pool=[i for i,c in P.items() if c.color in cols]
    J=Q.Judge(ME); ai=max(ai,key=lambda a:J.rate(d,a)[0]); return nm,style,ai,d,J.rate(d,ai)[0],Q.propose(d,ai,ME,pool,style,sizes,2500,seed)
def play(j):
    k,d,ai,oi,seed=j; o=ME[oi]; g=gen.engine.Game(gen.cards(d),gen.cards(o["cards"]),gen.make_ai(ai+"_K"),gen.make_ai(o["ai"]+"_K"),seed=seed,first=seed%2); g.run(); return k,oi,1 if g.winner==0 else 0,(d,ai,o["cards"],o["ai"],seed%2,1 if g.winner==0 else 0)
def evals(ex,D,n,seed):
    """D: {名前:(デッキ,AI)} → 重みつき勝率"""
    js=[(k,d,a,oi,seed+oi*1000+r) for k,(d,a) in D.items() for oi in range(len(ME)) for r in range(n)]; R={};T=[]
    for k,oi,w,rec in ex.imap_unordered(play,js,chunksize=8): R.setdefault(k,[]).append((oi,w)); T.append(rec)
    tw=sum(m["weight"] for m in ME); return {k:sum(ME[oi]["weight"]*w for oi,w in v)/n/tw for k,v in R.items()},T
if __name__=="__main__":
    ini(); seed,n=int(sys.argv[1]),int(sys.argv[2]); t=time.time(); sizes=tuple(int(x) for x in sys.argv[5].split(",")) if len(sys.argv)>5 else (4,8,14)
    J=Q.Judge(ME); al=[(m["arch"]+m["id"],m["cards"],[m["ai"]],None) for m in ME]+[(s["label"],s["cards"],[s["ai"],"trade"],s.get("style")) for s in SA.values()]
    def sty(d,s): return s or ("aggro" if Q.style_ok("aggro",d) else "mid")
    B=[]
    for s in ("aggro","mid","control"): B+=sorted([(J.rate(d,a[0])[0],k,d,a,s) for k,d,a,x in al if sty(d,x)==s],key=lambda z:-z[0])[:2]
    with mp.Pool(2,initializer=ini) as ex:
        pr=ex.map(prop,[(k,d,a,s,sizes,seed+i) for i,(_,k,d,a,s) in enumerate(B)],chunksize=1); print("提案",round(time.time()-t),flush=True); D={}
        for nm,s,ai,d,w0,cs in pr:
            D[f"{s}|{nm}|0"]=(d,ai)
            for z,c in zip(sizes,cs): D[f"{s}|{nm}|{z}"]=(c["d"],ai)
        W,T=evals(ex,D,n,seed*1000)
    pickle.dump(T,open(sys.argv[4],"wb")); json.dump({k:(W[k],*D[k]) for k in D},open(sys.argv[3],"w"),ensure_ascii=False)
    for nm,s,ai,d,w0,cs in pr:
        print(s,nm[:22],ai,f"予測{w0*100:.0f} 実際{W[f'{s}|{nm}|0']*100:.1f} →"," ".join(f"[{z}枚] 予測{c['wr']*100:.0f} 実際{W[f'{s}|{nm}|{z}']*100:.1f}" for z,c in zip(sizes,cs)),flush=True)
    print(round(time.time()-t),"秒")
