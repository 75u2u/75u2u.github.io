"""DQN式の仕上げ学習: dqn.py 出力の頭 棋譜...
  状態-行動の価値 Q(s,a) を「a を選んでターンを終えた局面」の価値 V(s') で表す（手の数が毎回変わるカードゲーム向けの形）。
  経験再生＝全世代の棋譜を混ぜて学ぶ／目標ネットワーク＝1周ごとに固定した自分の写しで目標を作る／n-step＝λで実際の勝敗と混ぜる"""
import nn_train as T,pickle,time,sys,numpy as np,copy
def dqn(d,net,rounds=4,lam=.7,lr=1.2e-3,seed=0,log=print):
    n=net; 
    for r in range(rounds):
        d["tz"]=T.td(n,d,lam)                       # 目標ネットワーク（この周のあいだ固定）
        k=dict(net=n,ep=1,lr=lr*(1-r/rounds*.7),seed=seed+r); n=T.train(d,**k,log=lambda *a,**q:None)
        v=d["gi"]%10==0; p=T.predict(n,d)[v]; z=d["z"][v]; log(f"周{r+1} 対数損失{-np.mean(z*np.log(p+1e-7)+(1-z)*np.log(1-p+1e-7)):.4f} 的中{np.mean((p>.5)==(z>.5)):.4f}",flush=True)
    return n
if __name__=="__main__":
    o=sys.argv[1]; d=T.prep(sys.argv[2:]); t=time.time(); print("局面",len(d["z"]),flush=True); K=dict(hs=24,us=24,h1=48,h2=20)
    n=T.train(d,ep=6,**K); T.export(n,o+"a.json",{}); print("a",round(time.time()-t),flush=True)
    m=dqn(d,copy.deepcopy(n)); T.export(m,o+"b.json",{}); print("b",round(time.time()-t))
