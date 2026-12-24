"""専用NNの学習（numpy だけの自作）。順伝播・逆伝播・Adam をすべてここに書く。
報酬と罰は REW にまとめ、棋譜から後付けで計算する（配点を変えても対戦をやり直さなくてよい）。"""
import os
import sys,os,json,pickle,time
import numpy as np
R=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0,R+"/py")
if __name__=="__main__" or True:
    import gen
NAMES=None
# ---- 報酬（＋）と罰（−）。自分のターン終了から次の自分のターン終了までの変化に付ける
REW={"break":0.10,     # 相手のシールド・ベースを1つ削った
     "broken":-0.10,   # 自分のシールド・ベースを1つ失った
     "kill":0.03,      # 相手の場のコストを1減らした（ユニットを倒した）
     "lost":-0.03,     # 自分の場のコストを1失った
     "waste":-0.02,    # 使えるカードがあるのに資源を1余らせた
     "stuck":-0.02,    # まだ出せない重いカードを1枚抱えている
     "empty":-0.05,    # 手札切れ
     "expose":-0.04}   # 相手の攻撃役の数が自分の残り耐久を1上回るごと（次に負ける危険）
GAMMA=0.9; LAM=0.8
def prep(files,rew=REW):
    global NAMES
    import ai_value_feat
    gen.init(); sim=gen.sim; nn=gen.ai_nn
    if NAMES is None:
        g=gen.engine.Game(gen.cards(gen.M[0][0]),gen.cards(gen.M[1][0]),None,None); NAMES={k:i for i,k in enumerate(ai_value_feat.feat_dict(g,0))}
    N=NAMES; ids={}; S=[np.zeros(nn.NS)]
    def ix(cid,st):
        if cid is None: return 0
        if cid not in ids:
            ids[cid]=len(S); S.append(np.array(nn.static(sim._POOL[cid]) if cid in sim._POOL else st if len(st)==nn.NS else list(st[:10+len(nn.KWS)])+[0.0]*(nn.NS-11-len(nn.KWS))+[1.0]))   # 旧形式のトークンは基本性能だけ使う
        return ids[cid]
    X=[];H=[];UM=[];Z=[];RW=[];GI=[];LEFT=[];PARTS=[]
    def flush():
        n=len(X)
        if not n: return
        h=np.zeros((n,12),np.int16); uc=np.zeros((n,2,6),np.int16); up=np.zeros((n,2,6),np.int16); ud=np.zeros((n,2,6,nn.ND),np.float32)
        for i in range(n):
            h[i,:len(H[i])]=H[i]
            for s in (0,1):
                for j,(a,b,d) in enumerate(UM[i][s]): uc[i,s,j]=a; up[i,s,j]=b; ud[i,s,j]=d
        PARTS.append(dict(X=np.array(X,np.float32),h=h,uc=uc,up=up,ud=ud,z=np.array(Z,np.float32),r=np.array(RW,np.float32),gi=np.array(GI),left=np.array(LEFT),fr=np.array(FR)))
        for L in (X,H,UM,Z,RW,GI,LEFT,FR): L.clear()
    gi=0; FR=[]
    for fi,f in enumerate(files):
        for win,rec in pickle.load(open(f,"rb")):
            gi+=1
            for me in (0,1):
                r=[(e,av) for w,e,av in rec if w==me]
                if not r: continue
                G=[e[0] for e,_ in r]; n=len(r); rs=[]
                for t in range(n):
                    x=G[t]; q=0.0
                    q+=rew["waste"]*min(3,r[t][1])*(1 if x[N["h_playable_next"]]>0 and x[N["my_hand"]]>0 else 0)
                    q+=rew["stuck"]*x[N["h_stuck"]]+(rew["empty"] if x[N["my_hand"]]==0 else 0)+rew["expose"]*max(0,x[N["op_attackers_vs_my_dur"]]+1)
                    if t+1<n:
                        y=G[t+1]; dl=lambda k:y[N[k]]-x[N[k]]
                        q+=rew["break"]*max(0,-dl("op_dur"))+rew["broken"]*max(0,-dl("my_dur"))
                        # 倒したコスト＝場のコスト減（出した分は見えないので減少分だけ数える）
                        q+=rew["kill"]*min(8,max(0,-dl("op_sum_cost")))+rew["lost"]*min(8,max(0,-dl("my_sum_cost")))
                    rs.append(q)
                ret=0.0; rt=[0]*n
                for t in range(n-1,-1,-1): ret=rs[t]+GAMMA*ret; rt[t]=ret
                for t in range(n):
                    e=r[t][0]; X.append(e[0]); H.append([ix(c,None) for c in e[1]][:12])
                    UM.append([[(ix(u[0],u[3]),ix(u[1],None),u[2]) for u in s[:6]] for s in e[2:4]])
                    Z.append(1.0 if win==me else 0.0); RW.append(rt[t]); GI.append(gi); LEFT.append(n-1-t); FR.append(fi)
        flush()
    Q={k:np.concatenate([p.pop(k) for p in PARTS]) for k in list(PARTS[0])}
    return dict(**Q,S=np.array(S,np.float32),ids=ids)
class Net:
    def __init__(s,ng,ns,nd,hs=16,us=16,h1=40,h2=16,seed=0):
        q=np.random.default_rng(seed); I=lambda a,b,g=1.4:(q.normal(size=(a,b))*g/np.sqrt(b)).astype(np.float32)
        s.k=dict(hs=hs,us=us)
        s.P={"H":I(hs,ns,.7),"U":I(us,ns,.7),"P":I(us,ns,.4),"D":I(us,nd),"A":I(h1,ng+hs+2*us),"a":np.zeros(h1,np.float32),"B":I(h2,h1),"b":np.zeros(h2,np.float32),"W":I(2,h2,.3),"w":np.zeros(2,np.float32)}
        s.m={k:np.zeros_like(v) for k,v in s.P.items()}; s.v={k:np.zeros_like(v) for k,v in s.P.items()}; s.t=0
    def fwd(s,d,ix):
        P=s.P; S=s.S; c={}
        c["hy"]=S@P["H"].T; c["hr"]=np.maximum(c["hy"],0); c["hr"][0]=0       # 全カード分を先に計算
        h=d["h"][ix]; Hs=c["hr"][h].sum(1)
        cu=S@P["U"].T; cp=S@P["P"].T; cp[0]=0
        uc=d["uc"][ix]; up=d["up"][ix]; ud=d["ud"][ix]; mk=(uc>0)[...,None]
        uy=(cu[uc]+cp[up]+ud@P["D"].T)*mk; ur=np.maximum(uy,0); Us=ur.sum(2)
        x=np.concatenate([d["Xn"][ix],Hs,Us[:,0],Us[:,1]],1)
        y1=x@P["A"].T+P["a"]; r1=np.maximum(y1,0); y2=r1@P["B"].T+P["b"]; r2=np.maximum(y2,0); o=r2@P["W"].T+P["w"]
        c.update(h=h,uc=uc,up=up,ud=ud,uy=uy,x=x,y1=y1,r1=r1,y2=y2,r2=r2,o=o); return c
    def back(s,c,go):
        P=s.P; S=s.S; g={}
        g["W"]=go.T@c["r2"]; g["w"]=go.sum(0); d2=(go@P["W"])*(c["y2"]>0)
        g["B"]=d2.T@c["r1"]; g["b"]=d2.sum(0); d1=(d2@P["B"])*(c["y1"]>0)
        g["A"]=d1.T@c["x"]; g["a"]=d1.sum(0); dx=d1@P["A"]
        ng=dx.shape[1]-s.k["hs"]-2*s.k["us"]; hs,us=s.k["hs"],s.k["us"]
        nc=len(S)
        gh=np.zeros((nc,hs),np.float32); dh=dx[:,ng:ng+hs]; cnt=c["h"]
        np.add.at(gh,cnt.ravel(),np.repeat(dh,cnt.shape[1],0)); gh[0]=0; g["H"]=(gh*(c["hy"]>0)).T@S
        du=np.stack([dx[:,ng+hs:ng+hs+us],dx[:,ng+hs+us:]],1)[:,:,None,:]*(c["uy"]>0)
        gu=np.zeros((nc,us),np.float32); f=du.reshape(-1,us); np.add.at(gu,c["uc"].ravel(),f); g["U"]=gu.T@S
        gp=np.zeros((nc,us),np.float32); np.add.at(gp,c["up"].ravel(),f); gp[0]=0; g["P"]=gp.T@S
        g["D"]=f.T@c["ud"].reshape(-1,c["ud"].shape[-1]); return g
    def step(s,g,lr,wd=1e-4):
        s.t+=1
        for k in s.P:
            s.m[k]=.9*s.m[k]+.1*g[k]; s.v[k]=.999*s.v[k]+.001*g[k]**2
            s.P[k]-=lr*(s.m[k]/(1-.9**s.t)/(np.sqrt(s.v[k]/(1-.999**s.t))+1e-8)+wd*s.P[k]*(s.P[k].ndim>1))
def predict(net,d):
    net.S=d["S"]; d["Xn"]=np.clip((d["X"]-net.mu)/net.sd,-4,4).astype(np.float32)
    return sig(np.concatenate([net.fwd(d,np.arange(i,min(i+4096,len(d["z"]))))["o"][:,0] for i in range(0,len(d["z"]),4096)]))
def td(net,d,lam=LAM,disc=0.98):
    """目標 = 早い勝ちほど高い報酬・早い負けほど重い罰 を、λで次の局面の予測と混ぜたもの"""
    v=predict(net,d); n=len(v); t=np.zeros(n)
    for i in range(n-1,-1,-1):
        t[i]=d["z"][i] if d["left"][i]==0 else .5+disc*((1-lam)*v[i+1]+lam*t[i+1]-.5)
    return t.astype(np.float32)
sig=lambda x:1/(1+np.exp(-np.clip(x,-30,30)))
def train(d,ep=8,lr=2e-3,rw=1.0,seed=0,net=None,bs=512,log=print,disc=0.97,**kw):
    rng=np.random.default_rng(seed); va=d["gi"]%10==0; tr=np.where(~va)[0]; va=np.where(va)[0]
    if net is None:
        mu=d["X"][tr].mean(0); sd=np.maximum(d["X"][tr].std(0),.2)
        net=Net(d["X"].shape[1],d["S"].shape[1],d["ud"].shape[-1],seed=seed,**kw); net.mu,net.sd=mu,sd
    net.S=d["S"]; d["Xn"]=np.clip((d["X"]-net.mu)/net.sd,-4,4).astype(np.float32)
    tz=.5+(d["z"]-.5)*disc**d["left"] if "tz" not in d else d["tz"]     # 早く勝つほど高い報酬・早く負けるほど重い罰
    n=0; T=ep*len(tr)//bs; best=None
    for e in range(ep):
        rng.shuffle(tr)
        for i in range(0,len(tr)-bs+1,bs):
            ix=tr[i:i+bs]; c=net.fwd(d,ix); o=c["o"]; n+=1
            go=np.stack([sig(o[:,0])-tz[ix],rw*(o[:,1]-d["r"][ix])],1)/len(ix)
            net.step(net.back(c,go.astype(np.float32)),lr*.5*(1+np.cos(np.pi*min(1,n/T)))+1e-5)
        o=np.concatenate([net.fwd(d,va[i:i+4096])["o"] for i in range(0,len(va),4096)]); p=sig(o[:,0]); z=d["z"][va]
        ll=-np.mean(z*np.log(p+1e-7)+(1-z)*np.log(1-p+1e-7)); log(f"ep{e+1} 検証 対数損失{ll:.4f} 的中{np.mean((p>.5)==(z>.5)):.4f} 報酬R2 {1-np.mean((o[:,1]-d['r'][va])**2)/np.var(d['r'][va]):.3f}",flush=True)
    return net
def export(net,path,pm):
    q={k:np.round(v,4).tolist() for k,v in net.P.items()}; q.update(mu=np.round(net.mu,4).tolist(),sd=np.round(net.sd,4).tolist(),clip=4)
    json.dump({"net":q,"pm":pm},open(path,"w"))
if __name__=="__main__":
    out=sys.argv[1]; d=prep(sys.argv[2:]); print("局面",len(d["z"]),"報酬の平均/SD",d["r"].mean(),d["r"].std(),flush=True)
    # 比較: 手作り評価＋数値だけの直線モデル
    tr=d["gi"]%10!=0; va=~tr; A=np.clip((d["X"]-d["X"][tr].mean(0))/np.maximum(d["X"][tr].std(0),.2),-4,4); w=np.zeros(A.shape[1]); b=0
    for _ in range(400): e=sig(A[tr]@w+b)-d["z"][tr]; w-=.3*(A[tr].T@e/len(e)); b-=.3*e.mean()
    p=sig(A[va]@w+b); z=d["z"][va]; print("直線モデル 対数損失",round(float(-np.mean(z*np.log(p)+(1-z)*np.log(1-p))),4),"的中",round(float(np.mean((p>.5)==(z>.5))),4))
    net=train(d); export(net,out,{}); pickle.dump((net.P,net.mu,net.sd),open(out+".pkl","wb"))
