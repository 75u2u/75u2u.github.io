
import os
import pickle,json,numpy as np,gen
gen.init(); P=gen.sim._POOL; lk=gen.engine.link_ok
R=pickle.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"")+"m1.pkl","rb"))
BA=["aggro2","default","mf","trade","g_def","g_def_kd","trade_kd"]
def feat(hand,first,name,deck):
    """手札5枚の数値: Lvごとのユニット枚数・リンクできる組・重さ・デッキ平均との差"""
    h=[P[c] for c in hand]; u=[c for c in h if c.type=="unit"]; n=lambda f:float(sum(1 for c in h if f(c)))
    f=[n(lambda c:c.type=="unit" and c.level==k) for k in (1,2,3,4,5)]+[n(lambda c:c.type=="unit" and c.level>=6),n(lambda c:c.type=="pilot"),n(lambda c:c.type=="command"),n(lambda c:c.type=="base")]
    pairs=sum(1 for a in u if any(b.type=="pilot" and lk(a,b) for b in h)); f+=[float(pairs>0),min(3.,pairs)]
    low=[c for c in u if c.level<=3]; f+=[float(len(low)==0),float(len(low)>=2),float(len(low)>=3),sum(c.level for c in h)/5,len(set(hand))/5]
    t=sum(deck.values()); al=sum(P[c].level*k for c,k in deck.items())/t; lo=sum(k for c,k in deck.items() if P[c].type=="unit" and P[c].level<=3)/t
    f+=[al,lo,sum(c.level for c in h)/5-al,len(low)/5-lo,float(first)]
    return f+[float(lo>.35),float(lo<.25)]
X=np.array([feat(h,f,n,d) for n,h,f,m,s,d,w in R],np.float32); M=np.array([r[3] for r in R],float); S=np.array([r[4] for r in R],float); Y=np.array([r[6] for r in R],float)
mu,sd=X.mean(0),np.maximum(X.std(0),.1); Z=np.clip((X-mu)/sd,-4,4); n=len(Y); va=np.arange(n)%5==0; tr=np.where(~va)[0]
print(n,"残した勝率",Y[M==0].mean(),"引き直した",Y[M==1].mean(),"従来ルールの引き直し率",S.mean())
def net(seed,H=16,ep=12,wd=3e-3):
    r=np.random.default_rng(seed); W={"A":r.normal(size=(H,Z.shape[1]))*.3,"a":np.zeros(H),"B":r.normal(size=(2,H))*.1,"b":np.zeros(2)}; m={k:v*0 for k,v in W.items()}; v2={k:v*0 for k,v in W.items()}; t=0; T=ep*len(tr)//256
    for e in range(ep):
        p=r.permutation(tr)
        for i in range(0,len(p)-255,256):
            j=p[i:i+256]; t+=1; y=Z[j]@W["A"].T+W["a"]; h=np.maximum(y,0); o=h@W["B"].T+W["b"]; k=M[j].astype(int); q=1/(1+np.exp(-o[np.arange(256),k])); g=np.zeros((256,2)); g[np.arange(256),k]=(q-Y[j])/256
            G={"B":g.T@h,"b":g.sum(0)}; d=(g@W["B"])*(y>0); G["A"]=d.T@Z[j]; G["a"]=d.sum(0)
            for z in W: m[z]=.9*m[z]+.1*G[z]; v2[z]=.999*v2[z]+.001*G[z]**2; W[z]=W[z]-2e-3*(1-t/T)*(m[z]/(1-.9**t)/(np.sqrt(v2[z]/(1-.999**t))+1e-8)+wd*W[z])
    return W
Q=0; Ws=[net(s) for s in range(4)]
for W in Ws: Q=Q+(np.maximum(Z@W["A"].T+W["a"],0)@W["B"].T+W["b"])/len(Ws)
adv=Q[:,0]-Q[:,1]     # 残す − 引き直す
def pol(a):           # 検証データだけで、その方針どおりに動いた試合の勝率
    k=va&(M==a); return Y[k].mean(),k.sum()
for nm,a in (("NN",(adv<0)*1.),("従来",S),("常に残す",S*0),("常に引き直す",S*0+1)): print(nm,"勝率 %.4f (%d)"%pol(a),"引き直し率",round(a[va].mean(),3))
d=va&((adv<0)!=(S>0)); print("判断が違う手札",d[va].mean(),"NN側",Y[d&(M==(adv<0))].mean(),"従来側",Y[d&(M==S)].mean())
json.dump({"mu":mu.round(4).tolist(),"sd":sd.round(4).tolist(),"nets":[{k:np.round(v,4).tolist() for k,v in W.items()} for W in Ws]},open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"")+"mull.json","w"))
