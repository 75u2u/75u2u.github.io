"""引き直し専用の小さなNN: 引き直すかをランダムに決めた大量の対戦から「残したときの勝率」「引き直したときの勝率」を学ぶ"""
import sys,random,pickle,time,multiprocessing as mp
import gen
def one(seed):
    rng=random.Random(seed*11+3); (da,aa),(db,ab)=gen.pick(rng),gen.pick(rng); ais=[gen.make_ai(aa),gen.make_ai(ab)]; L=[]
    for i,(a,d) in enumerate(((ais[0],da),(ais[1],db))):
        std=a.mulligan
        def mu(g,p,i=i,std=std,name=(aa,ab)[i],d=d):
            m=rng.random()<.5; L.append((i,name,[c.id for c in p.hand],1 if g.first==i else 0,m,bool(std(g,p)),d)); return m
        a.mulligan=mu
    g=gen.engine.Game(gen.cards(da),gen.cards(db),*ais,seed=seed,first=seed%2); g.run()
    return None if g.winner is None else [(n,h,f,m,s,d,1 if g.winner==i else 0) for i,n,h,f,m,s,d in L]
if __name__=="__main__":
    n,seed,out=int(sys.argv[1]),int(sys.argv[2]),sys.argv[3]; t=time.time()
    with mp.Pool(2,initializer=gen.init) as ex: R=[x for r in ex.imap_unordered(one,range(seed,seed+n),chunksize=64) if r for x in r]
    pickle.dump(R,open(out,"wb")); print("done",len(R),time.time()-t)
