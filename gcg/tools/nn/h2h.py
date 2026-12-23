"""h2h.py sufA sufB pairs seed [netN] [netX] : 同じデッキ対で席を入れ替えて対戦。A の勝率（50%=互角）"""
import sys,os,json,random,math,multiprocessing as mp
import gen
def ini(n,x):
    gen.init()
    for s,p in (("N",n),("X",x)):
        if p and p!="-": gen.ai_nn.set_net(s,json.load(open(p)))
    gen.ai_learn.set_models(open("data/ai_models.json").read())
ST={"aggro2":"アグロ","default":"ミッド","mf":"ミッド","trade":"ミッド","g_def":"コントロール","g_def_kd":"コントロール","trade_kd":"コントロール"}
def one(j):
    seed,sa,sb=j; rng=random.Random(seed*13+5); W=[m[2] for m in gen.M]
    (da,aa,_,_),(db,ab,_,_)=rng.choices(gen.M,k=1)[0],rng.choices(gen.M,W)[0]
    r=0; o=[]
    for A,B,x,y,fl in ((da,db,aa,ab,0),(db,da,ab,aa,1)):      # A側AIが da を持つ → 次は db を持つ
        for first in (0,1):
            g=gen.engine.Game(gen.cards(A),gen.cards(B),gen.make_ai(x+sa),gen.make_ai(y+sb),seed=seed*2+first,first=first); g.run()
            o.append((ST[x],1 if g.winner==0 else .5 if g.winner is None else 0))
    return o
def run(ex,sa,sb,n,seed):
    R=[one_ for one_ in ex.imap_unordered(one,[(seed+i,sa,sb) for i in range(n)],chunksize=2)]
    m=[sum(x[1] for x in r)/4 for r in R]; mu=sum(m)/len(m); se=(sum((x-mu)**2 for x in m)/len(m)/len(m))**.5
    by={}
    for r in R:
        for s,w in r: by.setdefault(s,[]).append(w)
    return mu,se,{s:(round(sum(v)/len(v)*100,1),len(v)) for s,v in by.items()}
if __name__=="__main__":
    sa,sb,n,seed=sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4]); nN=sys.argv[5] if len(sys.argv)>5 else None; nX=sys.argv[6] if len(sys.argv)>6 else None
    sa,sb=[("" if s=="f" else s) for s in (sa,sb)]
    import time; t=time.time()
    ini(nN,nX)
    with mp.Pool(2,initializer=ini,initargs=(nN,nX)) as ex: mu,se,by=run(ex,sa,sb,n,seed)
    print(f"{sa} 対 {sb}: {mu*100:.1f}% ±{se*196:.1f}（{n*4}戦）",by,f"{time.time()-t:.0f}s",flush=True)
