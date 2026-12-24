"""速いAIの大量データで下地を作り、NN対戦AIのデータで仕上げる。3つのネットの組にする"""
import os
import sys; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import deck_train as D,pickle,numpy as np,json,gen
from collections import Counter
D.setup(); F=pickle.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"")+"dk_f.pkl","rb")); X=[r for f in sys.argv[1:] for r in pickle.load(open(f,"rb"))]; pf,px=D.pack(F),D.pack(X); print(len(F),len(X),flush=True)
cnt=Counter(i for r in F+X for d in (r[0],r[2]) for i in d); out=[]
def ll(n,P,j):
    t=lambda x:tuple(q[j] for q in x); p=1/(1+np.exp(-n.logit(t(P[0]),t(P[1]),P[2][j])[0])); y=P[3][j]; return -np.mean(y*np.log(p+1e-7)+(1-y)*np.log(1-p+1e-7)),np.mean((p>.5)==(y>.5))
va=np.random.default_rng(5).permutation(len(X))[:len(X)//10]
for s in range(3):
    n=D.DNet(ne=16,h1=32,h2=16,seed=s); st=n.step; n.step=lambda g,l,z=st:z(g,l,3e-2,3e-3)
    D.fit(n,pf,6,1.5e-3,seed=s,log=False); a=ll(n,px,va); D.fit(n,px,8,8e-4,seed=s,log=False); print("NN対戦での検証: 下地だけ",a,"仕上げ後",ll(n,px,va),flush=True)
    out.append({k:np.round(v,4).tolist() for k,v in n.P.items() if k!="I"}|{"I":{c:np.round(n.P["I"][D.ix[c]],3).tolist() for c in cnt if cnt[c]>=20},"sh":n.sh.round(4).tolist(),"sc":n.sc.round(3).tolist()})
json.dump(out,open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"")+"deck_nn.json","w"),separators=(",",":"))
# 推論側と一致するか
import deck_nn as Q; Q.load(json.loads(json.dumps(out))); r=X[0]; b=Q.Judge([{"cards":r[2],"ai":r[3]}])
p1=D.pack([r]); print("一致確認",[round(float(1/(1+np.exp(-(n.logit(p1[0],p1[1],p1[2])[0][0]-n.P["f"][0]*(1-2*r[4]))))),4)],round(1/1*sum([b.rate(r[0],r[1])[0]]),4),"(後者は3つの平均)")
Q.NETS[:]=Q.NETS[2:]; print(Q.Judge([{"cards":r[2],"ai":r[3]}]).rate(r[0],r[1])[0])
import time; J=Q.Judge([{"cards":m[0],"ai":m[1],"weight":m[2]} for m in gen.M[:29]]); t=time.time(); [J.rate(gen.M[3][0],"aggro2") for _ in range(50)]; print("ms/案(1ネット)",(time.time()-t)*20)
