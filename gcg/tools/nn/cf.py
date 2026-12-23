"""打ち比べデータ: 同じ局面の候補手それぞれを、同じ乱数で最後まで M 回プレイして勝率を出す"""
import sys,random,pickle,time,json,multiprocessing as mp
import gen
Mx=8
def finish(h,names,seed):
    g=h; g.rng=random.Random(seed)
    while g.winner is None and g.turn<g.cfg["max_turns"]:
        g.active=1-g.active; g.turn+=1; p=g.players[g.active]; g.start_phase(p)
        if g.winner is None: g.ais[p.idx].main_phase(g,p)
        if g.winner is None: g.end_phase(p)
    return g.winner
def one(seed):
    rng=random.Random(seed*17+9); (da,aa),(db,ab)=gen.pick(rng),gen.pick(rng); nm=(aa,ab)
    ais=[gen.make_ai(aa+"_X"),gen.make_ai(ab+"_X")]; out=[]; pickT=set(rng.sample(range(2,17),4))
    g=gen.engine.Game(gen.cards(da),gen.cards(db),*ais,seed=seed,first=seed%2); g.setup()
    try:
        while g.winner is None and g.turn<g.cfg["max_turns"]:
            g.turn+=1; p=g.players[g.active]; g.start_phase(p); a=ais[p.idx]; me=p.idx
            if g.winner is None and g.turn in pickT:
                cs=a._s_cands(g,p)
                if len(cs)>1:
                    cs=cs[:-1] if len(cs)<=6 else rng.sample(cs[:-1],5); cs=cs+[("end",None,None)]; sd=rng.random(); grp=[]
                    fa=[gen.make_ai(nm[0]),gen.make_ai(nm[1])]; seen=set()
                    for c in cs:
                        h=a._s_clone(g,me,random.Random(sd)); q=h.players[me]
                        if not a._s_apply(h,q,c): continue
                        if h.winner is None and c[0]!="end": h.ais[me].main_phase(h,q)
                        if h.winner is None: h.end_phase(q)
                        if h.winner is not None: continue
                        e=gen.enc(h,me,a.hand_eval(h,me)); k=repr(e)
                        if k in seen: continue
                        seen.add(k); w=0
                        for m in range(Mx):
                            z=a._s_clone(h,me,random.Random(sd+m+1)); z.ais=fa; w+=finish(z,nm,seed*100+m)==me
                        grp.append((e,w/Mx,q.avail))
                    if len(grp)>1: out.append((me,grp))
            if g.winner is None: a.main_phase(g,p)
            if g.winner is None: g.end_phase(p)
            g.active=1-g.active
    except Exception: pass
    return out
def ini(net): gen.init(net)
if __name__=="__main__":
    lim,seed,out,net=float(sys.argv[1]),int(sys.argv[2]),sys.argv[3],sys.argv[4]; t=time.time(); R=[]
    with mp.Pool(2,initializer=ini,initargs=(net,)) as ex:
        for r in ex.imap_unordered(one,range(seed,seed+10**6),chunksize=4):
            R+=r
            if time.time()-t>lim: break
        ex.terminate()
    pickle.dump(R,open(out,"wb")); print("done",len(R),sum(len(g) for _,g in R),time.time()-t)
