"""人との対戦の棋譜で対戦NNを微調整する（強いお手本として重みを上げる）
  human.py check モデル.json 棋譜.json...            … 人の手をAIがどれだけ上に見ているか
  human.py loo   モデル.json 自己対戦.pkl 棋譜.json... … 1つの棋譜を隠して学び、隠した棋譜で測る（見せかけの上達を防ぐ）
  human.py train モデル.json 自己対戦.pkl 出力.json 棋譜.json...
棋譜.json は、サイトの「AI学習」→「棋譜を書き出す」か kifu_text.py の出力。
教材は2種類: (1) 局面と勝敗（自己対戦と同じ形・重みを上げる）　(2) 同じターンでの「人の終わり方 ＞ AIの終わり方」の比べ方（勝った試合ほど重い）
自己対戦の棋譜を必ず混ぜ、少ない人の棋譜だけに引きずられないようにする"""
import sys,json,pickle,copy,tempfile,os
A=[os.path.abspath(a) if os.path.exists(a) or a.endswith(".json") else a for a in sys.argv]
import numpy as np, nn_train as T
sig=T.sig
def load(fs):
    G=[]
    for i,f in enumerate(fs):
        for k in(lambda j:j.get("games",j) if isinstance(j,dict) else j)(json.load(open(f))): G.append(dict(k,g=k.get("id") or (f"{i}" if k.get("src") else f"{i}:{len(G)}")))
    return G
def rows(G):
    val=[];pair=[];W=[];gid=[]
    for k in G:
        c=k.get("copies",1); tr=k["turns"]; rec=[(s,t["s" if s==0 else "o"],0) for t in tr for s in(0,1) if t["who"]==s]
        val.append((0 if k["win"] else 1,rec))
        for t in tr:
            for a in t.get("alt",[]): pair.append((0,[(0,t["s"],0),(0,a,0)])); W.append((1.0 if k["win"] else .3)/c/len(t["alt"])); gid.append(k["g"])
    return val,pair,np.array(W,np.float32),gid
def net_of(q):
    n=T.Net(len(q["mu"]),len(q["H"][0]),len(q["D"][0]),hs=len(q["H"]),us=len(q["U"]),h1=len(q["A"]),h2=len(q["B"]))
    for k in n.P: n.P[k]=np.array(q[k],np.float32); n.m[k]=np.zeros_like(n.P[k]); n.v[k]=np.zeros_like(n.P[k])
    n.mu,n.sd=np.array(q["mu"]),np.array(q["sd"]); return n
def data(files,G):
    val,pair,W,gid=rows(G); fs=list(files)
    for x in(val,pair):
        f=tempfile.mktemp(".pkl"); pickle.dump(x,open(f,"wb")); fs.append(f)
    d=T.prep(fs); n=len(files); d["iv"]=np.where(d["fr"]==n)[0]; d["ip"]=np.where(d["fr"]==n+1)[0].reshape(-1,2); d["is"]=np.where(d["fr"]<n)[0]; d["W"]=W; d["gid"]=np.array(gid); d["vg"]=None
    d["cw"]=np.concatenate([[1/k.get("copies",1)]*sum(1 for t in k["turns"]) for k in G]); d["vgid"]=np.concatenate([[k["g"]]*sum(1 for t in k["turns"]) for k in G]); return d
def agree(n,d,m):
    v=[]
    for a in(0,1): n.S=d["S"]; d["Xn"]=np.clip((d["X"]-n.mu)/n.sd,-4,4).astype(np.float32); v.append(np.concatenate([n.fwd(d,d["ip"][m][i:i+4096,a])["o"][:,0] for i in range(0,len(m),4096)]))
    w=d["W"][m]; return float(((v[0]>v[1])*w).sum()/w.sum())
# 既定は弱め。強め（600回・2e-4・重み.15）は隠した棋譜での一致は上がったが、旧版との対戦で46〜48%に落ちた
def tune(q,d,hide=None,steps=250,lr=1e-4,vw=.04,pw=.04,seed=0):
    n=net_of(q); n.S=d["S"]; d["Xn"]=np.clip((d["X"]-n.mu)/n.sd,-4,4).astype(np.float32); r=np.random.default_rng(seed)
    p0=np.where(d["gid"]!=hide)[0]; v0=np.where(d["vgid"]!=hide)[0]; pp=d["W"][p0]/d["W"][p0].sum(); vp=d["cw"][v0]/d["cw"][v0].sum(); tz=.5+(d["z"]-.5)*.97**d["left"]
    for s in range(steps):
        a=r.choice(d["is"],448); b=d["iv"][r.choice(v0,64,p=vp)]; c=d["ip"][r.choice(p0,64,p=pp)]; ix=np.concatenate([a,b,c[:,0],c[:,1]])
        f=n.fwd(d,ix); o=f["o"]; g=np.zeros_like(o); k=len(a)
        g[:k,0]=(sig(o[:k,0])-tz[a])/k; g[:k,1]=(o[:k,1]-d["r"][a])/k; g[k:k+64,0]=vw*(sig(o[k:k+64,0])-tz[b])/64
        e=pw*(sig(o[k+64:k+128,0]-o[k+128:,0])-1)/64; g[k+64:k+128,0]=e; g[k+128:,0]=-e
        n.step(n.back(f,g.astype(np.float32)),lr*.5*(1+np.cos(np.pi*s/steps))+1e-6)
    return n
def ll(n,d): v=d["is"][::7]; e=dict(d); p=sig(n.fwd(e,v[:20000])["o"][:,0]); z=d["z"][v[:20000]]; return float(-np.mean(z*np.log(p+1e-7)+(1-z)*np.log(1-p+1e-7)))
if __name__=="__main__":
    M=json.load(open(A[2])); nets=[k for k in("net","net2") if M.get(k)]
    if A[1]=="check":
        d=data([],load(A[3:]))
        for k in nets: print(k,"人の手を上に見た割合",f"{agree(net_of(M[k]),d,np.arange(len(d['W'])))*100:.1f}%")
    elif A[1]=="loo":
        d=data([A[3]],load(A[4:])); gs=sorted(set(d["gid"]))
        for k in nets:
            for kw in({"pw":.02,"vw":.02},{"pw":.04,"vw":.04}):
                b=[];a=[];L=[]
                for h in gs: m=np.where(d["gid"]==h)[0]; b.append(agree(net_of(M[k]),d,m)); n=tune(M[k],d,h,**kw); a.append(agree(n,d,m)); L.append(ll(n,d))
                n0=net_of(M[k]); agree(n0,d,np.arange(2)); print(k,kw,"隠した棋譜での一致",[f"{x*100:.0f}→{y*100:.0f}" for x,y in zip(b,a)],"自己対戦の損失",round(ll(n0,d),4),"→",round(np.mean(L),4),flush=True)
    else:
        d=data([A[3]],load(A[5:])); al=np.arange(len(d["W"]))
        for k in nets:
            n=tune(M[k],d); print(k,"一致",round(agree(net_of(M[k]),d,al)*100,1),"→",round(agree(n,d,al)*100,1),flush=True); T.export(n,A[4]+".tmp",{}); M[k]=json.load(open(A[4]+".tmp"))["net"]; os.remove(A[4]+".tmp")
        json.dump(M,open(A[4],"w"),separators=(",",":"))
