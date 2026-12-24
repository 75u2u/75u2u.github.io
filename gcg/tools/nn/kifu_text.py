"""別の対戦ソフトの文字の棋譜（"• Player 1 played ..." 形式）を、学習用の棋譜 JSON に変える
  kifu_text.py 出力.json 人の番号(1/2) P1デッキ.txt P2デッキ.txt 棋譜.txt [標本数]
手札は書かれていないので、「後で使ったカード」を優先し、残りをデッキの未公開カードから補った標本を複数作る"""
import sys,os,re,json,random,collections
OUT,ME,DA,DB,TXT=[os.path.abspath(a) if i!=1 else a for i,a in enumerate(sys.argv[1:6])]; K=int(sys.argv[6]) if len(sys.argv)>6 else 6; ME=int(ME)-1
R=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); os.chdir(R); sys.path.insert(0,R+"/py")
import sim,engine,ai_search,ai_learn,ai_nn,play
from ai import make_ai
from engine import Unit,EX_BASE
sim._init(["data/cards_gcg.json"]); P=sim._POOL
DK=[]
for f in(DA,DB):
    d=collections.Counter()
    for l in open(f):
        l=l.split("#")[0]; m=re.search(r"((?:GD|ST|EB)\d+-\d+)",l); n=re.search(r"(?:^|\s|x)(\d)(?:\s|$)",l.replace(m.group(1)," ") if m else "")
        if m: d[m.group(1)]+=int(n.group(1)) if n else 1
    DK.append(d)
ID=r"\(((?:GD|ST|EB)\d+-\d+|T-\d+|EXB-\d+)\)"; U=ID+r" \((\d+)\)"
class S:
    def __init__(s): s.units={}; s.base=None; s.sh=6; s.hand=5; s.trash=[]; s.lv=0; s.ex=0; s.av=0
def tok(name,t):
    z={"Wire-Guided Arm":(3,1,{}),"Zeong (Head)":(3,1,{})}
    for c in P.values():
        for e in c.effects:
            for st in e.get("do",[]) if isinstance(e.get("do"),list) else []:
                k=st.get("k") if st.get("op")=="token" else None
                if k and k["name"]==name: return engine.token_card(k["name"],k["ap"],k["hp"],k["traits"],k["keywords"],"unit")
    a,h,kw=z.get(name,(1,1,{})); return engine.token_card(name,a,h,[],kw,"unit")
L=[l.strip().lstrip("•").strip() for l in open(TXT) if l.strip()]
p=[S(),S()]; own={}; act=None; rnd=0; snaps=[]; uses=[[],[]]; seen=[collections.Counter(),collections.Counter()]; paid=None; win=None; first=None; draws=[0,0]
def snap(kind):
    f=lambda s:dict(units={k:dict(v) for k,v in s.units.items()},base=dict(s.base) if s.base else None,sh=s.sh,hand=max(0,s.hand),trash=list(s.trash),lv=s.lv,ex=s.ex,av=s.av)
    snaps.append(dict(kind=kind,who=act,t=rnd,s=[f(p[0]),f(p[1])],n=[len(uses[0]),len(uses[1])],dr=list(draws)))
def use(w,c): uses[w].append((c,rnd,draws[w])); p[w].hand-=1; seen[w][c]+=1
for l in L:
    m=re.match(r"Player (\d)",l); w=int(m.group(1))-1 if m else None
    if x:=re.match(r"Player (\d) is starting the game",l): first=int(x.group(1))-1; p[1-first].ex=1; [setattr(q,"base",{"id":"EX","dmg":0}) for q in p]
    elif x:=re.search(r"\*\*\* Round (\d+) begins",l): rnd=int(x.group(1))
    elif "Start Phase begins" in l:
        act=w; p[w].lv+=1; p[w].hand+=1; draws[w]+=1
        for u in p[w].units.values(): u["r"]=False
    elif "turn begins" in l: p[w].av=p[w].lv; snap("start")
    elif "main phase is now over" in l: snap("main")
    elif "Action step begins" in l: pass
    elif x:=re.search(r"exhausted (\d+) resources? to pay for .*?"+ID+"$",l): paid=x.group(2); p[w].av=max(0,p[w].av-int(x.group(1)))
    elif "EX Resource was removed" in l: p[act].ex=max(0,p[act].ex-1)
    elif x:=re.search(r"sets (\d) of their rested Resources as active",l): p[w].av+=int(x.group(1))
    elif x:=re.match(r"Player \d played (.*) "+U+" to the battle area",l):
        c=x.group(2); p[w].units[x.group(3)]={"id":c,"name":x.group(1),"pilot":None,"dmg":0,"r":False,"t":rnd}; own[x.group(3)]=w
        if not c.startswith("T-"): use(w,c)
    elif x:=re.match(r"Player \d pairs .*?"+ID+r"(?: from their trash)? (?:to|with) .*?"+U+"$",l):
        if x.group(3) in p[w].units: p[w].units[x.group(3)].update(pilot=x.group(1),pt=rnd)
        if "from their trash" in l:
            if x.group(1) in p[w].trash: p[w].trash.remove(x.group(1))
        else: use(w,x.group(1))
    elif x:=re.match(r"Player \d played .*?"+ID+" as their base",l):
        if p[w].base and p[w].base["id"]!="EX": p[w].trash.append(p[w].base["id"])
        p[w].base={"id":x.group(1),"dmg":0}; use(w,x.group(1))
    elif x:=re.match(r"Player \d deploys .*?"+ID+" from its Burst",l): p[w].base={"id":x.group(1),"dmg":0}; seen[w][x.group(1)]+=1
    elif x:=re.match(r"Player \d plays .*?"+ID,l):
        c=x.group(1)
        if P[c].type=="command": use(w,c); p[w].trash.append(c)
    elif x:=re.match(r"Player \d discarded .*?"+ID,l): use(w,x.group(1)); p[w].trash.append(x.group(1))
    elif x:=re.match(r"Player \d draws (\d)",l): p[w].hand+=int(x.group(1)); draws[w]+=int(x.group(1))
    elif x:=re.match(r"Player \d adds (\d) shield",l): k=min(int(x.group(1)),p[w].sh); p[w].sh-=k; p[w].hand+=k
    elif re.match(r"Player \d (put|adds|returned) .*"+ID+".*hand",l):
        c=re.search(ID,l).group(1); p[w].hand+=1
        if "returned" in l and c in p[w].trash: p[w].trash.remove(c)
    elif x:=re.search(r"places the top (\d) cards of their deck into trash",l): pass
    elif x:=re.match(r"(.*) is dealing (\d+) damage to Player (\d)'s Shields",l):
        o=int(x.group(3))-1; a=re.search(U,x.group(1)); sup=False
        if a and a.group(1) in P: sup=bool(P[a.group(1)].keywords.get("suppression"))
        p[o].sh=max(0,p[o].sh-(2 if sup else 1))
    elif x:=re.match(r"(.*) is dealing (\d+) damage to .*?"+ID+r"(?: \((\d+)\))?$",l):
        if x.group(4):
            for q in p:
                if x.group(4) in q.units: q.units[x.group(4)]["dmg"]+=int(x.group(2))
        elif p[1-act].base: p[1-act].base["dmg"]+=int(x.group(2))
    elif x:=re.match(r".*? "+U+r" prevents (\d) damage",l):
        for q in p:
            if x.group(2) in q.units: q.units[x.group(2)]["dmg"]=max(0,q.units[x.group(2)]["dmg"]-int(x.group(3)))
    elif x:=re.match(r"(.*?) "+ID+r"(?: \((\d+)\))? is destroyed",l):
        if x.group(3):
            for q in p:
                u=q.units.pop(x.group(3),None)
                if u: q.trash+=[c for c in(u["id"],u["pilot"]) if c and not c.startswith("T-")]
        else:
            for q in(p[1-act],p[act]):
                if q.base and (q.base["id"]==x.group(2) or q.base["id"]=="EX" and x.group(2).startswith("EXB")):
                    if q.base["id"]!="EX": q.trash.append(q.base["id"])
                    q.base=None; break
    elif x:=re.match(r".*? "+U+" is rested",l):
        for q in p:
            if x.group(2) in q.units: q.units[x.group(2)]["r"]=True
    elif x:=re.match(r"Player (\d) wins",l): win=int(x.group(1))-1
for i in(0,1):
    miss=[c for c in seen[i] if c not in DK[i]]; print(f"P{i+1} 使った札 {sum(seen[i].values())}種類{len(seen[i])} デッキに無い札 {miss}")
def build(sn,must,rng):
    """記録の場面をエンジンの局面に組み立てる"""
    g=engine.Game([P[c] for c in DK[0].elements()],[P[c] for c in DK[1].elements()],make_ai("default"),make_ai("default"),seed=rng.randrange(10**9),first=first)
    g.turn=sn["t"]; g.active=sn["who"]
    for i,(q,s) in enumerate(zip(g.players,sn["s"])):
        z=collections.Counter(DK[i]); T=lambda c:P.get(c)
        def take(c):
            if z[c]>0: z[c]-=1
        q.units=[]
        for u in s["units"].values():
            c=P[u["id"]] if u["id"] in P else tok(u["name"],u["id"]); v=Unit(c,u["t"],q); v.damage=min(u["dmg"],99); v.rested=u["r"]; take(u["id"])
            if u["pilot"]: v.pilot=P[u["pilot"]]; v.paired_turn=u.get("pt",u["t"]); take(u["pilot"])
            q.units.append(v)
        q.units=[v for v in q.units if v.hp>0][:6]
        q.base=None if not s["base"] else Unit(EX_BASE if s["base"]["id"]=="EX" else P[s["base"]["id"]],0,q)
        if q.base: q.base.damage=s["base"]["dmg"]; take(s["base"]["id"])
        if q.base and q.base.hp<=0: q.base=None
        q.trash=[P[c] for c in s["trash"] if c in P]; [take(c) for c in s["trash"]]
        H=list(must[i])[:s["hand"]]
        for c,t,d in uses[i][sn["n"][i]:]:            # これから使う札は、近いほど今すでに持っている見込みが高い
            if len(H)>=s["hand"]: break
            if c in must[i] and H.count(c)>=must[i].count(c) and t==sn["t"]: continue
            if rng.random()<s["hand"]/(s["hand"]+max(0,d-sn["dr"][i])+1e-9): H.append(c)
        [take(c) for c in H]; rest=[c for c in z.elements()]; rng.shuffle(rest)
        while len(H)<s["hand"] and rest: H.append(rest.pop())
        q.hand=[P[c] for c in H]; q.shields=[P[rest.pop()] for _ in range(min(s["sh"],len(rest)))]; q.deck=[P[c] for c in rest]
        dr=sn["dr"][i]+11; q.deck=q.deck[:max(1,50-dr)]
        q.res_active=min(s["av"],s["lv"]); q.res_rested=s["lv"]-q.res_active; q.ex_res=s["ex"]; q.level if hasattr(type(q),"level") else None
    return g
out=[]
for k in range(K):
    rng=random.Random(k+1); ev=make_ai("default_s"); T=[]; st=None
    for sn in snaps:
        if sn["kind"]=="start": st=sn; continue
        w=sn["who"]; n0,n1=(st["n"][w],sn["n"][w]) if st else (0,0); cards=[c for c,t,d in uses[w][n0:n1]]
        g=build(sn,[[],[]],rng); r={"t":sn["t"],"who":0 if w==ME else 1,"s":play.enc(g,ME,ev),"o":play.enc(g,1-ME,ev)}
        if w==ME and st:
            must=[[],[]]; must[w]=cards+[c.id for c in g.players[w].hand]
            g0=build(st,must,rng); r["alt"]=play.alternatives(g0,ME,ev,r["s"],"default")
        T.append(r)
    out.append({"v":1,"win":int(win==ME),"first":int(first==ME),"turn":(rnd+1)//2,"opp_ai":"外部の対戦ソフト","src":os.path.basename(TXT),"copies":K,"deck":dict(DK[ME]),"opp":dict(DK[1-ME]),"turns":T})
json.dump(out,open(OUT,"w"),ensure_ascii=False); q=snaps[-1]
print("勝者 P%d"%(win+1),"場面",len(out[0]["turns"]),"比べる手",sum(len(t.get("alt",[])) for t in out[0]["turns"]),"標本",K)
for i in(0,1): s=q["s"][i]; print(f"  最後の場面 P{i+1}: 盾{s['sh']} 基地{s['base']} 手札{s['hand']} Lv{s['lv']} 場",[(P[u['id']].name if u['id'] in P else u['name'],u['dmg']) for u in s['units'].values()])
