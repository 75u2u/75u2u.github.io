"""全カードを無作為デッキで使わせ、例外と、一度も発動しない効果を洗い出す: fuzz.py 試合数 [AI接尾辞]"""
import sys,os,json,random,traceback,collections,multiprocessing as mp,time
R=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); os.chdir(R); sys.path.insert(0,"py")
def ini():
    global sim,engine,fx,make_ai,cnt,CO
    import sim,engine,fx
    import ai_search,ai_learn,ai_nn
    from ai import make_ai
    sim._init(["data/cards_gcg.json"]); cnt=collections.Counter()
    a=fx.run
    def run(x,S):
        if x.c is not None: cnt[(x.c.id,id(S))]+=1
        return a(x,S)
    fx.run=run
    CO=["blue","red","green","white","purple"]
def deck(rng,must=None):
    P=sim._POOL; cols=rng.sample(CO,2)
    if must: cols=[P[must].color]+[c for c in cols if c!=P[must].color][:1]
    if must and P[must].color not in CO: cols=rng.sample(CO,2)
    L=[c for c in P.values() if c.color in cols]; d={}
    if must: d[must]=4
    # 特徴をそろえると条件つきの効果が発動しやすい
    tr=rng.choice(P[must].traits) if must and P[must].traits else None; same=[c for c in L if tr in c.traits] if tr else []
    lk=[c for c in L if must and (engine.link_ok(P[must],c) if P[must].type=="unit" and c.pilot_name else engine.link_ok(c,P[must]) if P[must].pilot_name and c.type=="unit" else False)]
    for c in lk[:3]: d[c.id]=4
    while sum(d.values())<50:
        c=rng.choice(same if same and rng.random()<.6 else L); k=min(rng.randint(1,4),50-sum(d.values()))
        if c.type!="unit" and rng.random()<.45: continue
        if d.get(c.id,0)+k<=4: d[c.id]=d.get(c.id,0)+k
        elif rng.random()<.02: same=[]
    return [P[i] for i in sim.expand(d)]
def one(j):
    seed,suf,must=j; rng=random.Random(seed); cnt.clear()
    b=rng.choice(["aggro2","default","trade","g_def","mf"]),rng.choice(["aggro2","default","trade_kd","g_def_kd"])
    try:
        g=engine.Game(deck(rng,must),deck(rng),make_ai(b[0]+suf),make_ai(b[1]+suf),seed=seed,first=seed%2); g.run()
        for q in g.players:
            assert len(q.units)<=6 and q.ex_res<=5 and q.res_active>=0 and q.res_rested>=0 and q.level<=15,(len(q.units),q.ex_res,q.level)
            n=sum(len(z) for z in(q.deck,q.hand,q.trash,q.shields,q.exile))+sum((not u.card.keywords.get("token"))+(u.pilot is not None) for u in q.units)+(q.base is not None and q.base.card is not engine.EX_BASE and not q.base.card.keywords.get("token"))
            assert n==50,("枚数",q.idx,n)
        ids=collections.Counter(k[0] for k in cnt); return g.turn,g.winner is None,None,[k[0] for k in cnt],[c for q in g.players for c in q.played]
    except Exception as e: return 0,False,(must,seed,traceback.format_exc()[-700:]),[],[]
if __name__=="__main__":
    n=int(sys.argv[1]); suf=sys.argv[2] if len(sys.argv)>2 else ""; suf="" if suf=="f" else suf; ini(); ids=list(sim._POOL); t=time.time()
    act=collections.Counter(); pl=collections.Counter(); err=collections.Counter(); ex={}; T=D=0
    with mp.Pool(2,initializer=ini) as p:
        for tn,dr,e,a,q in p.imap_unordered(one,[(i,suf,ids[i%len(ids)]) for i in range(n)],chunksize=8):
            T+=tn; D+=dr; act.update(set(a)); pl.update(q)
            if e: k=e[2].strip().split("\n")[-1][:150]; err[k]+=1; ex.setdefault(k,e)
    print("試合",n,"平均ターン",round(T/n,1),"引分",D,"例外",sum(err.values()),round(time.time()-t),"秒")
    for k,v in err.most_common(12): print(v,k,"\n",ex[k][0],ex[k][1],ex[k][2][-520:])
    ef=[i for i in ids if sim._POOL[i].effects]; print("効果持ち",len(ef),"一度も発動しない",len([i for i in ef if not act[i]]),[i for i in ef if not act[i]][:80]); print("使われなかったカード",[i for i in ids if not pl[i]][:40])
