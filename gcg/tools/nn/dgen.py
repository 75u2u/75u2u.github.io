"""デッキNN用の対戦データ: 崩した優勝デッキ 対 優勝デッキ。dgen.py 秒 seed out suf [net]"""
import sys,random,pickle,time,multiprocessing as mp
import gen
def wide(c,rng,k):
    """同じ色の全カードから入れ替え（大会で使われたカードを優先）"""
    S=gen.sim; d=dict(c); cols={S._POOL[i].color for i in d}
    used=[i for i in gen.PL if S._POOL[i].color in cols]; al=[i for i,x in S._POOL.items() if x.color in cols and x.type in("unit","pilot","command","base")]
    for _ in range(k):
        o=rng.choice(list(d)); i=rng.choice(used if rng.random()<.7 else al); n=min(d[o],rng.randint(1,4))
        if i==o or d.get(i,0)+n>4: continue
        e=dict(d); e[o]-=n
        if not e[o]: del e[o]
        e[i]=e.get(i,0)+n
        if not S.validate(e,S._POOL): d=e
    return d
def one(j):
    seed,suf=j; rng=random.Random(seed*19+7); W=[m[2] for m in gen.M]
    a=rng.choice(gen.M); b=rng.choices(gen.M,W)[0]; A=wide(a[0],rng,rng.choice([0,1,2,3,4,6,8,12])); B=b[0] if rng.random()<.8 else wide(b[0],rng,3)
    g=gen.engine.Game(gen.cards(A),gen.cards(B),gen.make_ai(a[1]+suf),gen.make_ai(b[1]+suf),seed=seed,first=seed%2)
    try: g.run()
    except Exception: return None
    return None if g.winner is None else (A,a[1],B,b[1],seed%2,1 if g.winner==0 else 0)
if __name__=="__main__":
    lim,seed,out,suf=float(sys.argv[1]),int(sys.argv[2]),sys.argv[3],sys.argv[4]; suf="" if suf=="f" else suf; t=time.time(); R=[]
    with mp.Pool(2,initializer=gen.init,initargs=(sys.argv[5] if len(sys.argv)>5 else None,)) as ex:
        for r in ex.imap_unordered(one,((seed+i,suf) for i in range(4*10**5)),chunksize=32):
            if r: R.append(r)
            if time.time()-t>lim: break
        ex.terminate()
    pickle.dump(R,open(out,"wb")); print("done",len(R),time.time()-t)
