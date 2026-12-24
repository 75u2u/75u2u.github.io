"""バージョン審査: 候補をすべての旧バージョンと対戦させ、全部に50%以上なら正式版にする
  league.py add  名前 モデル.json 説明        … 審査して台帳へ（モデルの代わりに - なら NNなしの先読み）
  league.py show
同じデッキ対を席・先攻後攻を入れ替えて4戦ずつ。乱数は毎回新しいもの。台帳: versions/ledger.json"""
import os
import sys,os,json,datetime,multiprocessing as mp
import h2h
W=os.path.dirname(os.path.abspath(__file__)); D=os.path.join(W,"versions"); L=os.path.join(D,"ledger.json"); os.makedirs(D,exist_ok=True)
def ini2(a,b):
    h2h.ini(b,a); h2h.gen.ai_nn.NETS  # X=候補, N=旧版
def match(a,b,n,seed):
    pa,pb=[None if f=="-" else os.path.join(D,f) for f in(a,b)]
    with mp.Pool(2,initializer=ini2,initargs=(pa,pb)) as ex: return h2h.run(ex,"_X" if pa else "_s","_N" if pb else "_s",n,seed)
if __name__=="__main__":
    V=json.load(open(L)) if os.path.exists(L) else []
    if sys.argv[1]=="show":
        for v in V: print(v["name"],v["status"],{k:x[0] for k,x in v["vs"].items()})
        sys.exit()
    nm,f,desc=sys.argv[2:5]; n=int(os.environ.get("PAIRS","200"))
    if f!="-":
        d=json.load(open(f)); f=nm+".json"; json.dump(d,open(os.path.join(D,f),"w"),separators=(",",":"))
    vs={}
    for k,o in enumerate(V):
        if o["status"]!="正式": continue
        mu,se,by=match(f,o["file"],n,(len(V)+1)*10**7+k*10**5); vs[o["name"]]=[round(mu*100,1),round(se*196,1),n*4,by]; print(nm,"対",o["name"],f"{mu*100:.1f}% ±{se*196:.1f}",by,flush=True)
        if mu<.5: print("50%未満のため打ち切り",flush=True); break
    ok=all(x[0]>=50 for x in vs.values()); V.append({"name":nm,"file":f,"desc":desc,"date":datetime.date.today().isoformat(),"vs":vs,"status":"正式" if ok else "不採用"}); json.dump(V,open(L,"w"),ensure_ascii=False,indent=1); print(nm,"→",V[-1]["status"],flush=True)
