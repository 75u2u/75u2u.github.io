"""確定した学習手順: recipe.py 出力.json -- 全棋譜... -- 仕上げに使う固定デッキの棋譜...
 全棋譜で学習 → DQN式の仕上げ（経験再生・目標ネット・n-step）→ 固定デッキの最新棋譜だけで微調整"""
import nn_train as T,numpy as np,sys,dqn
i=[k for k,a in enumerate(sys.argv) if a=="--"]; out=sys.argv[1]; F=sys.argv[i[0]+1:i[1]]+sys.argv[i[1]+1:]; nf=len(sys.argv)-i[1]-1
d=T.prep(F); print("局面",len(d["z"]),flush=True); n=len(d["z"]); m=d["fr"]>=len(F)-nf
q=lambda *a,**k:None; a=T.train(d,ep=8,hs=24,us=24,h1=48,h2=20,log=q); a=dqn.dqn(d,a,log=q)
new={k:(v[m] if isinstance(v,np.ndarray) and len(v)==n and k!="S" else v) for k,v in d.items() if k not in("Xn","tz")}
a=T.train(new,ep=1,lr=3e-4,net=a); T.export(a,out,{})
