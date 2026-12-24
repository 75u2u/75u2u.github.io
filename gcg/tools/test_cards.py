"""カード効果の検証: 局面を作り、公式テキストどおりの結果になるかを確かめる"""
import os,sys
R=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); os.chdir(R); sys.path.insert(0,"py")
import sim,engine,fx
from ai import make_ai,_QuietAI
from engine import Unit
sim._init(["data/cards_gcg.json"]); P=sim._POOL
V=[c for c in P.values() if c.type=="unit" and not c.effects and not c.static and not c.keywords]
def van(lv=None,ap=None,hp=None,trait=None,color=None):
    return next(c for c in V if (lv is None or c.level==lv) and (ap is None or c.ap==ap) and (hp is None or c.hp==hp) and (trait is None or trait in c.traits) and (color is None or c.color==color))
FILL=van(2)
def G(extra=()):
    d=[FILL]*(50-len(extra))+[P[i] for i in extra]
    g=engine.Game(d,[FILL]*50,_QuietAI(),_QuietAI(),seed=1); g.setup(); g.turn=5
    for q in g.players: q.res_active=10; q.hand.clear()
    return g,g.players[0],g.players[1]
def put(g,p,c,pilot=None,rested=False,old=True):
    c=P[c] if isinstance(c,str) else c; u=Unit(c,0 if old else g.turn,p); p.units.append(u); u.pilot=P[pilot] if pilot else None; u.rested=rested; return u
def play(g,p,i,u=None):
    c=P[i]; p.hand.append(c)
    return {"unit":g.play_unit,"command":g.play_command,"base":g.play_base}[c.type](p,c) if u is None else g.pair_pilot(p,c,u)
def act(g,p,u,n=0,t="activate_main"):
    L=[a for a in g.list_activations(p,t) if a[0] is u]; assert L,"起動できない"; g.activate(p,L[n][0],L[n][3],L[n][1],L[n][2])
def pilot_for(card): return next(c.id for c in P.values() if c.pilot_name and engine.link_ok(P[card],c))
T=[]
def t(f): T.append(f); return f
@t
def corsica():
    "ST02-016 コルシカ基地: シールド1枚を手札に、自分のターンならトールギス4/2。トラッシュに同名があればリーオー1/1を2体"
    g,p,o=G(["ST02-016"]*2); n=len(p.shields); play(g,p,"ST02-016"); assert len(p.shields)==n-1 and len(p.hand)==1 and [(u.card.name,u.ap,u.hp) for u in p.units]==[("Tallgeese",4,2)]
    p.trash.append(P["ST02-016"]); play(g,p,"ST02-016"); assert [u.card.name for u in p.units]==["Tallgeese","Leo","Leo"]
@t
def hp_now():
    "「HP2以下」は受けたダメージを引いた現在のHPで見る（公式Q&A Q96）"
    g,p,o=G(); e=put(g,o,van(hp=4)); x=fx.X(g,p); assert not fx.match(x,{"side":"op","hp_le":2},e); e.damage=2; assert fx.match(x,{"side":"op","hp_le":2},e)
@t
def aegu_bonus():
    "GD06-033 ZZ: 自分の(AEUG)カードが敵ユニットに与えるダメージ+1"
    g,p,o=G(["GD06-033"]); z=put(g,p,"GD06-033"); e=put(g,o,van(hp=4)); x=fx.X(g,p,z,z.card); fx.fx_damage(x,e,2); assert e.damage==3
@t
def quess():
    "GD05-053: 自分の(Neo Zeon)カードの効果で破壊されたら手札に戻る"
    g,p,o=G(["GD05-053"]); q=put(g,p,"GD05-053"); fx.kill(fx.X(g,p,None,P["GD05-057"]),q); assert P["GD05-053"] in p.hand
    q=put(g,p,"GD05-053"); p.hand.clear(); fx.kill(fx.X(g,o,None,FILL),q); assert P["GD05-053"] not in p.hand
@t
def gyunei():
    "GD05-057: ほかの自分のユニットを破壊し、このユニットをアクティブに。このターン相手プレイヤーは攻撃できない"
    g,p,o=G(["GD05-057"]); q=put(g,p,"GD05-057",rested=True); put(g,p,FILL); act(g,p,q); assert not q.rested and len(p.units)==1 and q.kw("no_face")
@t
def core_fighter():
    "GD06-039: Lv3の(Gundam Team)2種とこのユニットを破壊 → 手札のLv8以上の(Gundam Team)を配備"
    g,p,o=G(["GD06-039"]); L=[c for c in P.values() if c.type=="unit" and "Gundam Team" in c.traits]; a=[c for c in L if c.level==3 and c.id!="GD06-039"]; b=next(c for c in L if c.level>=8)
    nm=[]; [nm.append(c) for c in a if c.name not in [y.name for y in nm]]; u=put(g,p,"GD06-039"); put(g,p,nm[0]); put(g,p,nm[1]); p.hand.append(b); act(g,p,u); assert [y.card for y in p.units]==[b],p.units
@t
def mobile_worker():
    "ST05-003: レストして自分のユニット1体に1ダメージ、AP+1"
    g,p,o=G(["ST05-003"]); u=put(g,p,"ST05-003"); w=put(g,p,van(ap=3,hp=4)); act(g,p,u); assert u.rested and (w.damage,w.ap)==(1,4) or (u.damage,)==(1,)
@t
def peacemaker():
    "GD02-011: 破壊して、戦闘中の敵ベース／シールドに6ダメージ"
    g,p,o=G(["GD02-011"]); u=put(g,p,"GD02-011"); g._batt_on,g._attacker,g._battling=True,u,None; act(g,p,u,0,"activate_action"); assert o.base is None and u not in p.units
@t
def copy_kw():
    "GD04-067: トラッシュのユニットのキーワードを得てAP+1"
    g,p,o=G(["GD04-067"]); u=put(g,p,"GD04-067"); o.trash.append(next(c for c in P.values() if c.type=="unit" and c.keywords.get("suppression"))); a=u.ap; act(g,p,u); assert u.kw("suppression") and u.ap==a+1
@t
def titans_active():
    "GD03-102: 敵ユニットと戦闘中の(Titans)リンクユニットをアクティブに"
    c=next(c for c in P.values() if c.type=="unit" and "Titans" in c.traits and c.link and any(engine.link_ok(c,q) for q in P.values() if q.type=="pilot")); g,p,o=G(); u=put(g,p,c,pilot_for(c.id),True); e=put(g,o,FILL,rested=True); g._batt_on,g._attacker,g._battling=True,u,e; p.res_active=10; play(g,p,"GD03-102"); assert not u.rested
@t
def cost_down():
    "GD04-039: トラッシュの条件枚数で手札のコストが下がる"
    c=P["GD04-039"]; s=c.static[0]; g,p,o=G(["GD04-039"]); a=fx.cost_of(g,p,c)[1]; k=s["if"][0]; tr=k[2]["traits"][0]; q=next(x for x in P.values() if tr in x.traits); p.trash+= [q]*k[1]; assert a==c.cost and fx.cost_of(g,p,c)[1]==c.cost+s["cost"]
@t
def alt_cost():
    "GD01-002: Lv5のユニコーンモードのリンクユニットを破壊すれば、Lv0・コスト0…（文の値）で出せる"
    c=P["GD01-002"]; s=next(s for s in c.static if s["who"]=="cost"); g,p,o=G(["GD01-002"]); f=s["alt"]["destroy"]; h=next(x for x in P.values() if x.type=="unit" and any(n in x.name for n in f["name"]) and x.level==f["lv_eq"] and x.link); p.res_active=max(1,s["set_cost"]); p.res_rested=max(0,s["set_lv"]-p.res_active)
    assert not g.can_pay(p,c); put(g,p,h,pilot_for(h.id)); assert g.can_pay(p,c); play(g,p,"GD01-002"); assert [u.card.id for u in p.units]==["GD01-002"]
@t
def breach_tie():
    "突破は相打ちでも働く（Q55）。相手のターンには働かない"
    b=next(c for c in P.values() if c.type=="unit" and c.keywords.get("breach")); g,p,o=G([b.id]); u=put(g,p,b); e=put(g,o,van(ap=5),rested=True); e.damage=e.max_hp-1; u.damage=u.max_hp-1; h=o.base.hp; g.attack(p,u,e); assert not p.units and not o.units and (o.base is None or o.base.hp<h)
@t
def ex_cap():
    "EXリソースは5枚まで（Q19）"
    g,p,o=G(); p.res_active=2; g.add_ex(p,9); assert p.ex_res==5
@t
def freeze_():
    "GD05-073: レスト中の敵1体は、相手の次のスタートフェイズにアクティブにならない"
    g,p,o=G(["GD05-073"]); e=put(g,o,FILL,rested=True); play(g,p,"GD05-073"); g.end_phase(p); g.active=1; g.turn+=1; g.start_phase(o); assert e.rested; g.end_phase(o); g.active=0; g.turn+=1; g.start_phase(p); g.end_phase(p); g.active=1; g.turn+=1; g.start_phase(o); assert not e.rested
@t
def taunt_():
    "GD06-019: 敵ユニットは、できる限りレスト中のトークンを攻撃対象に選ぶ"
    g,p,o=G(["GD06-019"]); put(g,p,"GD06-019"); k=put(g,p,engine.token_card("X",1,1),rested=True); a=put(g,o,van(ap=3)); g.active=1; g.attack(o,a,None); assert k not in p.units and p.base is not None
@t
def eot_():
    "EB01-003: 自分のターン終了時、レスト中なら全ユニットをレスト。3体以上レストしたら1ドロー"
    g,p,o=G(["EB01-003"]); put(g,p,"EB01-003",rested=True); L=[put(g,o,FILL) for _ in range(3)]; n=len(p.hand); g.end_phase(p); assert all(u.rested for u in L) and len(p.hand)==n+1
@t
def cannot_low_ap():
    "GD01-091: 突破を持つ間、AP3以下の敵から戦闘ダメージを受けない（自分のターン）"
    b=next(c for c in P.values() if c.type=="unit" and c.keywords.get("breach") and c.hp>=2 and c.ap>=2); g,p,o=G(); u=put(g,p,b,"GD01-091"); e=put(g,o,van(ap=3,hp=4) ,rested=True); g.attack(p,u,e); assert u.damage==0
@t
def modes():
    "GD05-106: 2つの効果から1つを選ぶ"
    g,p,o=G(["GD05-106"]); r=p.level; h=len(p.hand); play(g,p,"GD05-106"); assert p.level==r+1 or len(p.hand)==h+1
@t
def dev():
    "ST10-002: (G Generation)2枚を除外したら、HP4以下の敵1体をレスト"
    g,p,o=G(["ST10-002"]); e=put(g,o,van(hp=3)); play(g,p,"ST10-002"); assert not e.rested; q=next(c for c in P.values() if "G Generation" in c.traits); p.trash+=[q,q]; play(g,p,"ST10-002"); assert e.rested and len(p.exile)==2
@t
def guard_():
    "GD04-053: 1ターンに1回、敵から受けるダメージを軽減（リンク中）"
    c=P["GD04-053"]; s=next(s for s in c.static if "dr" in s); g,p,o=G([c.id]); u=put(g,p,c,pilot_for(c.id)); x=fx.X(g,o,None,FILL); fx.fx_damage(x,u,s["dr"]+1); assert u.damage==1; fx.fx_damage(x,u,1); assert u.damage==2
@t
def aura_():
    "GD04-002: 自分のターン中、自分の(特徴)ユニットすべてAP+"
    c=P["GD04-002"]; s=next(s for s in c.static if s.get("ap")); g,p,o=G([c.id]); put(g,p,c); y=next(v for v in V if set(v.traits)&set(s["who"]["traits"])); u=put(g,p,y); assert u.ap==y.ap+s["ap"]; g.active=1; assert u.ap==y.ap
@t
def banlist():
    "禁止・制限: コルシカ基地3枚、アンクシャ、禁止ペアを弾く"
    e=lambda d:sim.banlist_errors(d,P); assert e({"ST02-016":3}) and not e({"ST02-016":2}) and e({"GD01-020":1}) and e({"ST01-010":1,"ST05-010":1}) and e({"GD01-008":1,"GD05-015":1}) and e({"ST01-005":4,"ST11-008":1})
@t
def harry():
    "GD06-097 ハリー・オード: <ブロッカー>を発動したらアクティブに戻る（1ターンに1回）"
    b=min((c for c in P.values() if c.type=="unit" and c.keywords.get("blocker") and not c.effects and not c.static),key=lambda c:(c.ap,-c.hp)); g,p,o=G(["GD06-097"]); u=put(g,p,b,"GD06-097"); a=put(g,o,max((c for c in V if c.hp>u.ap),key=lambda c:-c.ap)); assert u.hp>a.ap; g.active=1
    g.ais[p.idx].choose_blocker=lambda *k:u; g.attack(o,a,None); assert not u.rested; a.rested=False; a.damage=u.damage=0; g.attack(o,a,None); assert u.rested
@t
def flag_custom():
    "GD03-069: リンク中、ペアしたターンの終わりにアクティブになる"
    g,p,o=G(["GD03-069"]); u=put(g,p,"GD03-069",rested=True); i=pilot_for("GD03-069"); play(g,p,i,u); g.end_phase(p); assert not u.rested
@t
def drei():
    "GD04-041: 効果でレストしたらアクティブになる（1ターンに1回）"
    g,p,o=G(["GD04-041"]); u=put(g,p,"GD04-041"); x=fx.X(g,o,None,FILL); fx.act(x,u,{"a":"rest"}); assert not u.rested; fx.act(x,u,{"a":"rest"}); assert u.rested
@t
def zeta_ex():
    "ST10-001: 戦闘ダメージでシールドを破壊したらアクティブになり、そのターンは相手プレイヤーを攻撃できない"
    g,p,o=G(["ST10-001"]); o.base=None; u=put(g,p,"ST10-001"); u.rested=False; n=len(o.shields); g.attack(p,u,None); assert len(o.shields)==n-1 and not u.rested and u.kw("no_face")
@t
def clan_base():
    "ST06-015: リンクした(Clan)ユニットが<突破3>を得る（ベースではなく、そのユニット）"
    g,p,o=G(["ST06-015"]); play(g,p,"ST06-015"); c=next(c for c in P.values() if c.type=="unit" and "Clan" in c.traits and c.link and not c.keywords.get("breach") and any(z.pilot_name and engine.link_ok(c,z) for z in P.values())); u=put(g,p,c); play(g,p,pilot_for(c.id),u); assert u.is_link and u.kw("breach")>=3
@t
def deploy_or_attack():
    "GD05-060: 【配備時】と【アタック時】の両方でLv2以下を破壊"
    g,p,o=G(["GD05-060"]); a,b=put(g,o,van(2)),put(g,o,van(2)); play(g,p,"GD05-060"); assert len(o.units)==1; u=p.units[0]; u.deployed_turn=0; g.turn+=2; g.attack(p,u,None); assert not o.units
@t
def five_enemies():
    "GD03-117: 敵が5体以上なら4/4、1～4体なら2/2（自分のユニットは数えない）"
    g,p,o=G(["GD03-117"]*2); put(g,o,FILL); [put(g,p,FILL) for _ in range(4)]; play(g,p,"GD03-117"); assert p.units[-1].ap==2 and len(p.units)==5
@t
def it_instead():
    "GD04-039: 1ダメージ。相手が<リペア>持ちなら3ダメージ"
    r=next(c for c in P.values() if c.type=="unit" and c.keywords.get("repair") and c.hp>=4 and not c.static); g,p,o=G(["GD04-039"]*2); e=put(g,o,r); play(g,p,"GD04-039"); assert e.damage==3; g,p,o=G(["GD04-039"]); e=put(g,o,van(hp=4)); play(g,p,"GD04-039"); assert e.damage==1
@t
def aerial_rebuild():
    "GD05-026: 名前が合うユニットの数＋このユニット以下のLvの敵はレストで配備"
    g,p,o=G(["GD05-026"]); put(g,p,"GD05-026"); g.active=1; c1,c2=van(1),van(2); o.hand+=[c1,c2]; g.play_unit(o,c1); g.play_unit(o,c2); assert o.units[0].rested and not o.units[1].rested
@t
def did_reset():
    "GD02-125: 相手のターンにバーストで出たときは、捨てていないので引けない"
    g,p,o=G(["GD02-125"]); g.active=1; n=len(p.shields); p.hand.append(P["GD02-125"]); g.play_base(p,P["GD02-125"]); assert len(p.hand)==1 and len(p.shields)==n-1
@t
def epyon_once():
    "ST12-001: 2026年9月の公式エラッタで1ターンに1回になった"
    assert [e.get("once") for e in P["ST12-001"].effects if e["trigger"]=="ev:kill"]==[1]
@t
def pay_with_self():
    "ST13-006: コスト「味方ユニット1体をレスト」は自分自身でも払える"
    g,p,o=G(["ST13-006"]); u=put(g,p,"ST13-006"); put(g,o,van(2)); assert [a for a in g.list_activations(p,"activate_action") if a[0] is u]
@t
def that_unit():
    "GD03-002: ほかの<リペア>持ちがアタックしたとき、そのユニットのLv以下の敵をレスト（自分のLvではない）"
    r=min((c for c in P.values() if c.type=="unit" and c.keywords.get("repair") and not c.effects and c.level<=4),key=lambda c:c.level); g,p,o=G(["GD03-002"]); s=put(g,p,"GD03-002",pilot_for("GD03-002")); u=put(g,p,r); hi=put(g,o,van(5)); g.attack(p,u,None); assert s.card.level>=5 and not hi.rested
bad=0
for f in T:
    try: f()
    except Exception as x:
        import traceback; bad+=1; print("×",f.__name__,f.__doc__,"\n   ",repr(x),traceback.format_exc().strip().split("\n")[-3:-1])
print(f"カード検証 {len(T)-bad}/{len(T)} 合格"); sys.exit(1 if bad else 0)
