"""デッキ構築用NN（numpyだけの自作）: P(Aが勝つ)=σ( f(A,B) − f(B,A) + 先攻差 )
 デッキ符号化: Σ枚数×(カードの性能ベクトル→共有層 E ＋ カード固有の値 I) と、デッキ全体の数値（枚数配分・軽さ・リンクの組など）"""
import sys,json,pickle,numpy as np
import gen
from collections import Counter
AI=["aggro2","default","mf","trade","g_def","g_def_kd","trade_kd"]
def setup():
    global S,ids,ix,LINK
    gen.init(); P=gen.sim._POOL; ids=[i for i,c in P.items()]; ix={c:i for i,c in enumerate(ids)}
    S=np.array([gen.ai_nn.static(P[c]) for c in ids],np.float32)
    u=[(ix[c.id],c) for c in P.values() if c.type=="unit"]; q=[(ix[c.id],c) for c in P.values() if c.type=="pilot"]
    LINK=np.zeros((len(ids),len(ids)),np.float32)
    for i,a in u:
        for j,b in q:
            if a.link and gen.engine.link_ok(a,b): LINK[i,j]=1
def stats(C):
    """C: 枚数行列 → デッキ全体の数値"""
    lv=S[:,4]*8; ty=[S[:,k]>0 for k in range(4)]; f=[C[:,(ty[0])&(lv==k)].sum(1) for k in range(1,7)]+[C[:,(ty[0])&(lv>=7)].sum(1)]+[C[:,t].sum(1) for t in ty]
    pu=C@LINK                                  # 各パイロットに合うユニット枚数
    f+=[(np.minimum(C,4)*np.minimum(pu,8)).sum(1)/8,((C@LINK.T)*C).sum(1)/16,C@(S[:,4]*S[:,0])/3,C@S[:,5]/3,C@S[:,11],C@(S[:,0]*S[:,6]),C@(S[:,0]*S[:,7]),(C>0).sum(1)]
    return np.stack(f,1).astype(np.float32)/10
def mat(decks):
    C=np.zeros((len(decks),len(ids)),np.float32)
    for r,d in enumerate(decks):
        for k,n in d.items(): C[r,ix[k]]=n
    return C
def onehot(a): return np.eye(len(AI),dtype=np.float32)[[AI.index(x) for x in a]]
class DNet:
    def __init__(s,ne=24,h1=48,h2=24,seed=0):
        q=np.random.default_rng(seed); I=lambda a,b,g=1.4:(q.normal(size=(a,b))*g/np.sqrt(b)).astype(np.float32); nst=19; nx=ne+nst+len(AI)
        s.P={"E":I(ne,S.shape[1],.5),"I":np.zeros((len(ids),ne),np.float32),"A":I(h1,2*nx),"a":np.zeros(h1,np.float32),"B":I(h2,h1),"b":np.zeros(h2,np.float32),"W":I(1,h2,.3),"f":np.zeros(1,np.float32)}
        s.m={k:np.zeros_like(v) for k,v in s.P.items()}; s.v={k:np.zeros_like(v) for k,v in s.P.items()}; s.t=0; s.ne=ne; s.sh=np.zeros(nst,np.float32); s.sc=np.ones(nst,np.float32)
    def enc(s,C,st,ai): return np.concatenate([C@(S@s.P["E"].T+s.P["I"])/10,(st-s.sh)*s.sc,ai],1)
    def f(s,x):
        y1=x@s.P["A"].T+s.P["a"]; r1=np.maximum(y1,0); y2=r1@s.P["B"].T+s.P["b"]; r2=np.maximum(y2,0); return (r2@s.P["W"].T)[:,0],(x,y1,r1,y2,r2)
    def logit(s,a,b,first):
        x,y=s.enc(*a),s.enc(*b); u,c1=s.f(np.concatenate([x,y],1)); v,c2=s.f(np.concatenate([y,x],1)); return u-v+s.P["f"][0]*(1-2*first),c1,c2
    def grad(s,a,b,first,z):
        o,c1,c2=s.logit(a,b,first); p=1/(1+np.exp(-o)); e=(p-z)/len(z); g={k:np.zeros_like(v) for k,v in s.P.items()}; g["f"][0]=(e*(1-2*first)).sum(); nx=c1[0].shape[1]//2; dC=np.zeros((2,len(z),s.ne),np.float32)
        for sg,(x,y1,r1,y2,r2),sw in((1,c1,0),(-1,c2,1)):
            go=(sg*e)[:,None]; g["W"]+=go.T@r2; d2=(go@s.P["W"])*(y2>0); g["B"]+=d2.T@r1; g["b"]+=d2.sum(0); d1=(d2@s.P["B"])*(y1>0); g["A"]+=d1.T@x; g["a"]+=d1.sum(0); dx=d1@s.P["A"]
            dC[sw]+=dx[:,:s.ne]; dC[1-sw]+=dx[:,nx:nx+s.ne]
        gi=(a[0].T@dC[0]+b[0].T@dC[1])/10; g["I"]=gi; g["E"]=gi.T@S; return g,p
    def step(s,g,lr,wi=3e-3,wd=1e-3):
        s.t+=1
        for k in s.P:
            s.m[k]=.9*s.m[k]+.1*g[k]; s.v[k]=.999*s.v[k]+.001*g[k]**2
            w=wi if k=="I" else wd if s.P[k].ndim>1 else 0
            s.P[k]-=lr*(s.m[k]/(1-.9**s.t)/(np.sqrt(s.v[k]/(1-.999**s.t))+1e-8)+w*s.P[k]*10)
def pack(R):
    a=mat([r[0] for r in R]); b=mat([r[2] for r in R]); return (a,stats(a),onehot([r[1] for r in R])),(b,stats(b),onehot([r[3] for r in R])),np.array([r[4] for r in R],np.float32),np.array([r[5] for r in R],np.float32)
def fit(net,D,ep,lr,seed=0,bs=512,log=True,hold=.1):
    a,b,fi,z=D; rng=np.random.default_rng(seed); n=len(z); pm=np.random.default_rng(5).permutation(n); va,tr=pm[:int(n*hold)],pm[int(n*hold):]
    if net.t==0: net.sh=a[1].mean(0); net.sc=1/np.maximum(a[1].std(0),.05)
    T=ep*(len(tr)//bs); k=0; t=lambda x,i:tuple(q[i] for q in x)
    for e in range(ep):
        rng.shuffle(tr)
        for i in range(0,len(tr)-bs+1,bs):
            j=tr[i:i+bs]; k+=1; g,_=net.grad(t(a,j),t(b,j),fi[j],z[j]); net.step(g,lr*.5*(1+np.cos(np.pi*k/T))+1e-5)
        if log and len(va):
            o=np.concatenate([net.logit(t(a,va[i:i+4096]),t(b,va[i:i+4096]),fi[va[i:i+4096]])[0] for i in range(0,len(va),4096)]); p=1/(1+np.exp(-o)); y=z[va]; print(f" ep{e+1} 対数損失{-np.mean(y*np.log(p+1e-7)+(1-y)*np.log(1-p+1e-7)):.4f} 的中{np.mean((p>.5)==(y>.5)):.4f}",flush=True)
    return net
