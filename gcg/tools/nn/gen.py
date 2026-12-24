"""自己対戦の棋譜づくり: gen.py N seed out.pkl suffix_mode   各ターン終了時の局面を保存"""
import os
import sys,os,json,random,pickle,time,multiprocessing as mp
R=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.argv=[os.path.abspath(a) if a.endswith((".pkl",".json")) else a for a in sys.argv]; os.chdir(R); sys.path.insert(0,R+"/py")
def init(net=None):
    global sim,engine,ai_nn,ai_learn,make_ai,M,PL,BYC,sm
    import sim,engine,ai_search,ai_learn,ai_nn
    from ai import make_ai
    sim._init(["data/cards_gcg.json"])
    if net and os.path.exists(net): ai_nn.set_net("X",json.load(open(net)))
    B=ai_learn.BASES
    M=[]
    for d in json.load(open("data/meta_decks.json"))["decks"]+json.load(open("data/sample_decks.json"))["decks"]:
        a=d["ai"].replace("_s",""); M.append((d["cards"],a if a in B else "default",d.get("weight",1),d.get("style")=="control"))
    PL=sorted({i for m in M for i in m[0]}); bad=[m[0] for m in M if sim.validate(m[0],sim._POOL)]; assert not bad and sim.banlist()['restricted'],bad
    global AL; AL=[i for i,c in sim._POOL.items() if c.color!='none']
def perturb(c,rng,k):
    """デッキを k 回入れ替える（同じ色の、大会で使われたカードから）"""
    d=dict(c); cols={sim._POOL[i].color for i in d}
    pl=[i for i in PL if sim._POOL[i].color in cols]; al=[i for i in AL if sim._POOL[i].color in cols]
    for _ in range(k):
        o=rng.choice(list(d)); i=rng.choice(pl if rng.random()<.6 else al); n=min(d[o],rng.randint(1,2))
        if i==o or d.get(i,0)+n>4: continue
        e=dict(d); e[o]-=n
        if not e[o]: del e[o]
        e[i]=e.get(i,0)+n
        if not sim.validate(e,sim._POOL): d=e
    return d
MIX=os.environ.get("MIX")=="1"
def cards(d): return [sim._POOL[x] for x in sim.expand(d)]
def pick(rng):
    c,a,w,_=rng.choice(M)
    if a in("g_def","g_def_kd","trade_kd") and rng.random()<.3: a="default"
    return (perturb(c,rng,rng.randint(1,10)) if MIX and rng.random()<.6 else c),a     # 既定はデッキ固定（学習とカード入れ替えを同時にしない）
def enc(g,me,he):
    p,o=g.players[me],g.players[1-me]
    f=lambda us:[(u.card.id,u.pilot.id if u.pilot else None,ai_nn.dyn(u),ai_nn.static(u.card) if u.card.id not in sim._POOL else None) for u in us]
    return ([round(x,3) for x in ai_nn.glob(g,me,he)],[c.id for c in p.hand],f(p.units),f(o.units))
def play(j):
    seed,suf,eps=j
    rng=random.Random(seed*7+1); (da,aa),(db,ab)=pick(rng),pick(rng)
    ais=[make_ai(aa+suf),make_ai(ab+suf)]
    for i,a in enumerate(ais): a.s_eps=eps; a._srng=random.Random(seed*2+i)
    g=engine.Game(cards(da),cards(db),*ais,seed=seed,first=seed%2); g.setup(); rec=[]
    try:
        while g.winner is None and g.turn<g.cfg["max_turns"]:
            g.turn+=1; p=g.players[g.active]; g.start_phase(p)
            if g.winner is None: ais[p.idx].main_phase(g,p)
            if g.winner is None:
                g.end_phase(p)
                if g.winner is None:
                    a=ais[p.idx]; he=a.hand_eval(g,p.idx) if hasattr(a,"hand_eval") else a.s_eval(g,p.idx)
                    rec.append((p.idx,enc(g,p.idx,he),p.avail))
            g.active=1-g.active
    except Exception as e: return None
    return None if g.winner is None else (g.winner,rec)
if __name__=="__main__":
    n,seed,out,suf=int(sys.argv[1]),int(sys.argv[2]),sys.argv[3],sys.argv[4]; eps=float(sys.argv[5]); net=sys.argv[6] if len(sys.argv)>6 else None
    t=time.time(); G=[]; bad=0
    with mp.Pool(2,initializer=init,initargs=(net,)) as ex:
        for r in ex.imap_unordered(play,[(seed+i,suf,eps) for i in range(n)],chunksize=16):
            if r is None: bad+=1
            else: G.append(r)
            if len(G)%2000==0: pickle.dump(G,open(out,"wb")); print(len(G),bad,round(time.time()-t),flush=True)
    pickle.dump(G,open(out,"wb")); print("done",len(G),bad,round(time.time()-t),flush=True)
