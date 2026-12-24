"""カードの文章と実装の突き合わせ検査（文に出てくる要素が、実装側にも有るか）: audit.py → 食い違いの候補を表示"""
import json,re,os,sys
R=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); D=json.load(open(R+"/data/cards_gcg.json")); D=D["cards"] if isinstance(D,dict) else D
def walk(o):
    yield o
    for x in (o.values() if isinstance(o,dict) else o if isinstance(o,list) else ()): yield from walk(x)
def audit(c):
    t=re.sub(r"\((?=[A-Z][^()]*\.\))[^()]*(?:\([^()]*\)[^()]*)*\)","",c["text"]); L=t.lower(); s=json.dumps([c.get("effects",[]),c.get("static",[]),c.get("flags",[]),c.get("keywords",{})],ensure_ascii=False); S=s.replace(" ",""); w=[]
    N=list(walk([c.get("effects",[]),c.get("static",[])])); d=[x for x in N if isinstance(x,dict)]; ops={x.get("op") for x in d}|{x.get("a") for x in d}; has=lambda *k:any(x in ops for x in k)
    ck=lambda r,ok,m:w.append(m) if re.search(r,L) and not ok else None
    for x in d:
        if x.get("do")==[] : w.append("処理が空")
    ck(r"\bdraw \d",has("draw"),"ドロー"); ck(r"\bdiscard",has("discard") or "discard" in S,"捨てる"); ck(r"\bexile",has("exile") or "exile" in S,"除外"); ck(r"destroy (it|them|all|that|this|the|1|\d)",has("destroy") or "destroy" in S,"破壊")
    ck(r"set (it|them|this|that|1|\d).{0,40}as active",has("active","res_active") or "active" in S,"アクティブ"); ck(r"\brest (it|them|this|all|\d)",has("rest","op_choose") or "rest_self" in S or '"a":"rest"' in S,"レスト")
    ck(r"recover",has("heal") or "repair" in S or "heal" in S,"回復"); ck(r"owners?'? ?hands?",has("bounce") or "bounce" in S or "hand" in S,"手札に戻す"); ck(r"ex resource",'"ex' in S or "ex_" in S,"EXリソース"); ck(r"once per turn",'"once"' in S,"ターン1回")
    ck(r"\bother (friendly )?\(|another|other friendly|your other|other units?",'"other"' in S or "support" in S,"他の"); ck(r"\d to \d",'"upto"' in S or "token" in S,"1~2枚"); ck(r"\brested (enemy|friendly|unit)",'"rested"' in S,"レスト中の"); ck(r"\bactive (enemy|friendly)",'"rested":0' in S,"アクティブの"); ck(r"damaged",'damaged' in S,"ダメージを受けた")
    ck(r"you may",'"opt":1' in S or "main_if" in S or "as_unit" in S or "pair_self" in S or "dig" in S or "rush" in S or "aim" in S,"任意"); ck(r"during this battle",'battle' in S,"バトル中"); ck(r"highest|lowest",'"ext"' in S or "ext" in S,"最大・最小"); ck(r"during your opponent's turn|your opponent's turn",'op_turn' in S,"相手ターン"); ck(r"during your turn",'my_turn' in S or "breach" in S,"自分のターン")
    for k in("Blocker","Repair","Breach","Support","High-Maneuver","First Strike","Suppression"):
        if re.search("<"+k,t) and k.lower().replace("-","_").replace(" ","_") not in S: w.append(k)
    for tr in re.findall(r"\(([A-Z][^()･]*)\)",t):
        if tr in ("AP","HP") or tr.endswith(".") : continue
        if tr not in s and tr not in c["name"]: w.append("特徴"+tr)
    body=re.sub(r"\[[^\]]*\](\(\([^)]*\)[^)]*\))?|lv\.? ?-?\d","",L)
    nums=lambda x:set(re.findall(r"(?<![\w.])\d+",x)); lv={m for m in re.findall(r"lv\.? ?-?(\d+)",L)}
    circ={str("①②③④⑤⑥⑦⑧⑨".index(ch)+1) for ch in L if ch in "①②③④⑤⑥⑦⑧⑨"}
    SN=set(re.findall(r"\d+",S))
    miss=[n for n in (nums(L)|lv|circ) if n not in SN and n!="1"]
    if miss: w.append("数字"+",".join(sorted(miss)))
    if "may" not in L and re.search(r'"opt":1',S) : w.append("任意の付けすぎ")
    if '"other":1' in S and "other" not in L: w.append("他の、の付けすぎ")
    return w
OK=R+"/tools/audit_ok.json"      # 人が読んで問題なしと確かめたカード {番号: 指摘の内容}
if __name__=="__main__":
    ok=json.load(open(OK)) if os.path.exists(OK) else {}; new={}
    for c in D:
        if c["text"] in("","-"): continue
        w=audit(c)
        if w and ok.get(c["id"])!=w: new[c["id"]]=w; print("::warning::" if os.environ.get("GITHUB_ACTIONS") else "",c["id"],c["name"],w)
    if "--accept" in sys.argv: json.dump({**ok,**new},open(OK,"w"),ensure_ascii=False,indent=0)
    print("文章と実装の食い違い候補（未確認のもの）",len(new),"/",len(D))
