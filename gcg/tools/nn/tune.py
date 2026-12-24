"""対戦AIの設定を、今の最良との直接対戦で最適化（勝ち越したら採用、次の項目へ）: tune.py 出力 組数"""
import os
import sys,json,h2h,gen,time,multiprocessing as mp,os
net,mull=sys.argv[1],os.path.join(os.path.dirname(os.path.abspath(__file__)),"")+"mull.json"; out=sys.argv[2]; n=int(sys.argv[3])
base=json.loads(sys.argv[4]) if len(sys.argv)>4 else {"nn_win":1,"nn_rew":0.2,"nn_hand":0.3,"s_width":6,"s_atk":7,"nn_block":3}
def w(p,pm,nt=net):
    d=json.load(open(nt)); d["pm"]=pm; d["mull"]=json.load(open(mull)); json.dump(d,open(p,"w"))
def duel(pm,seed,cur,n,nt=net,cn=net):
    A,B=f"/tmp/tA{os.getpid()}.json",f"/tmp/tB{os.getpid()}.json"; w(A,pm,nt); w(B,cur,cn)
    with mp.Pool(2,initializer=h2h.ini,initargs=(B,A)) as ex: return h2h.run(ex,"_X","_N",n,seed)
if __name__=="__main__":
    cur=dict(base); s=700000; T=json.loads(sys.argv[5]) if len(sys.argv)>5 else [{"s_crn":True},{"s_samples":4,"s_crn":True},{"s_width":8,"s_atk":9},{"nn_hand":0.0},{"nn_hand":0.8},{"nn_rew":0.0},{"nn_rew":0.5},{"keep_blockers":False},{"nn_block":6,"nn_block_margin":1.0},{"s_opp_turn":False}]
    for c in T:
        t=time.time(); s+=1000; mu,se,by=duel({**cur,**c},s,cur,n); ok=mu>.5+se; msg=""
        if ok:
            m2,s2,_=duel({**cur,**c},s+500,cur,n); ok=(mu+m2)/2>.5+.6*se; msg=f"再戦 {m2*100:.1f}"
        print(c,f"{mu*100:.1f}±{se*100:.1f}",msg,"採用" if ok else "-",round(time.time()-t),flush=True)
        if ok: cur.update(c); json.dump(cur,open(out,"w"))
    json.dump(cur,open(out,"w")); print("END",cur)
