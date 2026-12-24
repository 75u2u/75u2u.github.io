// カードの日本語表示。名前と特徴は data/ja.json、効果文は「シミュレータが実際に実行する処理」から組み立てる
//（公式の文面はカード画像で読める。ここの文は処理の説明なので、言い回しは公式と少し違う）
const JA = (() => {
  let REF = "このユニット", D = { names: {}, traits: {}, words: {} }, E2J = {}, RX = null;
  const KW = { blocker: "ブロッカー", breach: "突破", repair: "リペア", first_strike: "先制攻撃", high_maneuver: "高機動", support: "援護", suppression: "制圧" };
  const KWX = { blocker: "レストにすると、相手のアタック先を自分に変えられる", breach: "アタックで敵ユニットを破壊すると、シールドエリアの先頭にも指定の数だけダメージ", repair: "自分のターンの終わりに指定の数だけ回復", first_strike: "アタック中、相手より先にダメージを与える", high_maneuver: "ブロックされない", support: "レストにすると、味方の別のユニット1つのAPをこのターン中、指定の数だけ上げる", suppression: "アタックでシールドを2枚同時に攻撃する" };
  const COLJ = { blue: "青", green: "緑", red: "赤", white: "白", purple: "紫" }, TY = { unit: "ユニット", pilot: "パイロット", command: "コマンド", base: "ベース" };
  const tr = (t) => D.traits[t] || t, word = (n) => E2J[n] || D.words[n] || n;
  const trs = (L) => (L || []).map((t) => `〔${tr(t)}〕`).join("/"), nms = (L) => L.map((n) => `「${word(n)}」`).join("/");
  const kwt = (k, v) => `《${KW[k] || k}${typeof v === "number" && v > 1 || ["breach", "repair", "support"].includes(k) ? (typeof v === "number" ? v : "") : ""}》`;
  const COLN = (c) => `${COLJ[c]}の`;

  // ---- 場のカードの条件 → 「レストの相手のユニット」
  function adj(f, ref) {
    const r = ref || REF, o = [];
    if (f.anyof) o.push(f.anyof.map((y) => adj(y, ref).replace(/の$/, "")).join("、または") + "の");
    if (f.attacked) o.push("アタックされている"); if (f.battling === 1) o.push("バトル中の"); if (f.battling === 0) o.push("バトルしていない");
    if (f.vs_self) o.push("このユニットとバトル中の"); if (f.vs) o.push(sel(f.vs) + "とバトル中の");
    if (f.other) o.push("他の"); if (f.ext) o.push({ lv_max: "最もLv.が高い", lv_min: "最もLv.が低い", hp_min: "最もHPが低い" }[f.ext]);
    if (f.unique) o.push("カード名が異なる"); if (f.rested === 1) o.push("レストの"); if (f.rested === 0) o.push("アクティブの");
    if (f.damaged === 1) o.push("ダメージを受けている"); if (f.damaged === 0) o.push("ダメージを受けていない");
    for (const [k, n] of [["lv", "Lv."], ["ap", "AP"], ["hp", "HP"]]) { if (f[k + "_le"] != null) o.push(`${n}${f[k + "_le"]}以下の`); if (f[k + "_ge"] != null) o.push(`${n}${f[k + "_ge"]}以上の`); if (f[k + "_eq"] != null) o.push(`${n}${f[k + "_eq"]}の`); }
    if (f.lv_le_ref) o.push(`Lv.が${r}以下の`); if (f.ap_le_ref) o.push(`APが${r}以下の`);
    if (f.kw) o.push(f.kw.map((k) => `《${KW[k]}》`).join("/") + "を持つ"); if (f.nokw) o.push(`《${KW[f.nokw]}》を持たない`); if (f.anykw) o.push("キーワード効果を持つ"); if (f.trig) o.push("【破壊時】を持つ");
    if (f.pf) o.push(cardf({ ...f.pf, type: "pilot" }, 1) + "がセットされた"); if (f.pilot === 1) o.push("パイロットがセットされた"); if (f.pilot === 0) o.push("パイロットのいない");
    if (f.name) o.push(`カード名に${nms(f.name)}を含む`); if (f.linkname) o.push(`リンク条件が${nms(f.linkname)}の`);
    if (f.color) o.push(COLN(f.color)); if (f.traits) o.push(trs(f.traits) + "の"); if (f.nolink) o.push("リンクユニット以外の"); if (f.notoken) o.push("ユニットトークン以外の");
    return o.join("");
  }
  function sel(f, ref) {
    const n = f.kind === "base" ? "ベース" : f.kind === "both" ? "ユニットかベース" : f.kind === "area" ? "バトル中のシールドかベース" : f.token ? "ユニットトークン" : f.link ? "リンクユニット" : "ユニット";
    return adj(f, ref) + ({ me: "自分の", op: "相手の" }[f.side] || "") + n + (f.or ? "か、" + sel(f.or, ref) : "");
  }
  // ---- 手札・トラッシュなどのカードの条件
  function cardf(f, bare) {
    const o = [];
    if (f.anyof) return f.anyof.map((y) => cardf(y)).join("か、");
    if (f.lv_le != null) o.push(`Lv.${f.lv_le}以下の`); if (f.lv_ge != null) o.push(`Lv.${f.lv_ge}以上の`); if (f.lv_eq != null) o.push(`Lv.${f.lv_eq}の`); if (f.lv_le_ref) o.push("Lv.がこのユニット以下の");
    if (f.kw) o.push(f.kw.map((k) => `《${KW[k]}》`).join("/") + "を持つ"); if (f.name) o.push(`カード名に${nms(f.name)}を含む`); if (f.notname) o.push(`カード名に${nms(f.notname)}を含まない`);
    if (f.color) o.push(COLN(f.color)); if (f.notcolor) o.push(COLJ[f.notcolor] + "以外の"); if (f.traits) o.push(trs(f.traits) + "の");
    const t = f.types ? f.types.map((x) => TY[x]).join("/") : f.type ? TY[f.type] : "";
    return o.join("") + (bare ? t : t + "カード");
  }
  function num(n) {
    if (typeof n === "number") return String(n); if (n.neg) return num(n.neg);
    const m = n.mul && n.mul > 1 ? `×${n.mul}` : "", k = n.n;
    return k === "hand" ? "自分の手札の枚数" : k === "trash" ? `トラッシュの${cardf(n.f)}の${n.f.unique ? "種類" : "枚数"}${m}` : k === "units" ? `${sel(n.f)}の数${m}` : k === "milled" ? `これで置いた${cardf(n.f)}の枚数` : k === "chosen" ? "レストにした数" : k === "damage" ? "受けているダメージの数" : k === "self_ap" ? `このユニットのAP${n.div}につき1` : k === "paid" ? "支払ったコストの数" : "?" + k;
  }
  // ---- 条件。[文, 名詞か]
  function cond(c, ctx) {
    const a = c[1], b = c[2];
    switch (c[0]) {
      case "units_ge": return a === 1 ? `${sel(b)}がいる` : `${sel(b)}が${a}つ以上いる`;
      case "units_eq0": return `${sel(a)}がいない`; case "units_rng": return `${sel(c[3])}が${a}～${b}ついる`;
      case "link": return "リンク中"; case "my_turn": return "自分のターン"; case "op_turn": return "相手のターン"; case "never": return "相手プレイヤーが2人以上";
      case "self": { const me = ctx === "base" ? "このベース" : "このユニット"; if (a.pilot === 0) return me + "にパイロットがセットされていない"; if (a.damaged === 1 && Object.keys(a).length > 2) return me + "がダメージを受けていて、" + adj({ ...a, damaged: null }).replace(/の$/, "");
        const s = adj({ ...a, traits: null, color: null }).replace(/の$/, ""), t = a.link ? "リンクユニット" : a.traits ? trs(a.traits) : a.color ? COLJ[a.color] : ""; return me + "が" + [s, t].filter(Boolean).join("で、"); }
      case "it": { const s = adj({ ...a, traits: null }).replace(/の$/, ""); return "それが" + (a.traits ? trs(a.traits) : s); }
      case "did": return a ? `これで${a}つ以上そうした` : "そうした"; case "not_did": return "そうしなかった"; case "did_link": return "それがリンクユニット";
      case "op_hand_ge": return `相手の手札が${a}枚以上`; case "hand_le": return `自分の手札が${a}枚以下`; case "plv_ge": return `自分がLv.${a}以上`;
      case "by_battle": return "バトルダメージで破壊された"; case "by_own": return `自分の${trs(a.traits)}のカードの効果で破壊された`;
      case "paired": return Object.keys(a || {}).length ? `${cardf({ ...a, type: "pilot" }, 1)}がセットされている` : "パイロットがセットされている"; case "paired_now": return "このターンにパイロットをセットした";
      case "trash_ge": return `自分のトラッシュに${cardf(b || {})}が${a}枚以上ある`; case "trash_le": return `自分のトラッシュが${a}枚以下`; case "op_trash_ge": return `相手のトラッシュが${a}枚以上`;
      case "op_ex": return "相手のEXリソースがある"; case "no_ex": return "自分のEXリソースがない"; case "used_ex": return "EXリソースを使ってプレイした";
      case "battling": return `このユニットが${sel(a)}とバトル中`; case "milled": return `これで${cardf(a)}を置いた`;
      case "atk_unit": return a.damaged ? "ダメージを受けている相手のユニットにアタックしている" : "相手のユニットにアタックしている"; case "atk_face": return "相手プレイヤーにアタックしている";
      case "op_shields_le": return `相手のシールドが${a}枚以下`; case "any_shields_le": return `シールドが${a}枚以下のプレイヤーがいる`; case "shields_ge": return "自分のシールドがある";
      case "pilot_in_play": return `${cardf({ ...a, type: "pilot" }, 1)}が自分の場にいる`; case "from_trash": return "トラッシュから配備した";
      case "not": return a[0] === "deployed_now" ? `このターンに${sel(a[1])}を配備していない` : cond(a) + "のでない"; case "deployed_now": return `このターンに${sel(a)}を配備した`;
      case "paid_by": return `このターンに他の${trs(b)}の自分のユニットの効果でコストを${a}以上支払った`; case "paid_ge": return `このターンに自分のユニットの効果で合計${a}以上支払った`;
      case "op_discarded": return "このターンに自分の効果で相手が手札を捨てた"; case "cmd_used": return `このターンに${cardf({ ...a, type: "command" }, 1)}の効果を発動した`; case "own_fx_destroyed": return `このターンに自分の${trs(a.traits)}のカードの効果で自分のユニットが破壊された`;
      case "drew_fx": return "このターンに効果でドローした"; case "no_enemy_atk": return "このターンに相手のユニットがアタックしていない"; case "at_start": return `このターンの開始時に他の〔${tr(a)}〕の味方のユニットがいた`;
      case "paired_killed": return "このターンにパイロットをセットした味方のユニットがバトルダメージで相手のユニットを破壊した"; case "no_res_set": return "このターンに効果で自分のリソースをアクティブにしていない";
    }
    return "?" + c[0];
  }
  const NOUN = /(ターン|リンク中|バトル中|以上|以下)$/;
  const ifs = (cs, ctx) => (cs || []).map((c) => cond(c, ctx)).join("、かつ") + "なら、";
  const whiles = (cs, ctx) => { let s = ""; for (const c of cs || []) { if (c[0] === "link" || c[0] === "paired") continue; const t = cond(c, ctx); s += /ターン$/.test(t) ? t + "中、" : NOUN.test(t) ? t + "の間、" : c[0] === "self" && !/(いる|いない|持つ)$/.test(t) ? t + "の間、" : t + "間、"; } return s; };
  // ---- 与える変化（S = 主語）
  const DUR = { turn: "このターン中、", battle: "このバトル中、" }, DM = { battle: "バトルダメージ", effect: "効果ダメージ", any: "ダメージ" };
  function kws(o) { return Object.entries(o).map(([k, v]) => k === "no_face" ? null : kwt(k, v) + (typeof v === "object" ? `（${num(v)}）` : "")).filter(Boolean).join("と"); }
  function gain(S, a) {
    const p = []; if (a.ap != null) p.push(typeof a.ap === "number" ? `AP${a.ap > 0 ? "+" : ""}${a.ap}` : (a.ap.neg ? `AP-（${num(a.ap)}）` : `AP+（${num(a.ap)}）`)); if (a.hp) p.push(`HP+${a.hp}`);
    const k = a.kw ? kws(a.kw) : ""; let s = "";
    if (p.length) s += `${S}を${p.join("・")}する。`; if (k) s += `${S}は${k}を得る。`; if (a.kw && a.kw.no_face) s += `${S}は相手プレイヤーをアタック先に選べない。`; return s;
  }
  const imm = (S, i) => `${S}は${i.f && Object.keys(i.f).some((k) => k !== "side") ? sel(i.f) + "からの" : i.cmd ? "相手のコマンドからの" : i.f ? "相手のユニットからの" : "相手からの"}${i.max ? i.max + "以下の" : ""}${DM[i.src]}を受けない。`;
  const FLAG = { fx_undestroy: (S) => `このターン中、${S}は相手の効果で破壊されない。`, no_attack: (S) => `このターン中、${S}はアタックできない。`, no_block: (S) => `このターン中、${S}は《ブロッカー》を発動できない。`, no_block_b: (S) => `このバトル中、${S}は《ブロッカー》を発動できない。`, no_target: (S) => `このターン中、相手のユニットは${S}をアタック先に選べない。`, rush_all: (S) => `${S}は配備したターンでもアタックできる。`, taunt: (S) => `このターン中、相手のユニットはアタックするとき${S}を選ばなければならない。` };
  function act(a, S) {
    switch (a.a) {
      case "rest": return `${S}をレストにする。`; case "active": return `${S}をアクティブにする。`; case "freeze": return `${S}は、相手の次のターンの開始時にアクティブにならない。`;
      case "dmg": return typeof a.n === "number" ? `${S}に${a.n}ダメージを与える。` : `${S}に、${num(a.n)}と同じダメージを与える。`; case "dmg_self": return `このユニットにも${a.n}ダメージを与える。`;
      case "heal": return `${S}を${a.n}回復する。`; case "destroy": return `${S}を破壊する。`; case "bounce": return `${S}を持ち主の手札に戻す。`; case "bottom": return `${S}を持ち主のデッキの下に戻す。`;
      case "mod": return (DUR[a.dur] || "") + gain(S, a); case "flag": return FLAG[a.f] ? FLAG[a.f](S) : "?" + a.f;
      case "aim": return `このターン中、${S}は${sel(a.f, S === "それ" ? "それ" : null)}もアタック先に選べる。`; case "redirect": return `バトルしている相手のユニットのアタック先を${S}に変える。`;
      case "immune": return (DUR[a.dur] || "") + imm(S, a); case "dr": return `${DUR[a.dur] || ""}${S}が${a.f ? sel(a.f) + "から" : "相手から"}受ける${a.next ? "次の" : ""}${DM[a.src]}を${a.n}軽減する。`;
      case "guard": return (DUR[a.dur] || "") + (a.from ? `このユニットが受けるバトルダメージは、かわりに${S}が受ける。` : `${S}が受けるバトルダメージは、かわりにこのユニットが受ける。`);
      case "if": return ifs(a.c) + a.do.map((x) => act(x, S)).join("") + (a.else ? "そうでなければ、" + a.else.map((x) => act(x, S)).join("") : ""); case "if_dead": return "これで破壊したなら、" + steps(a.do);
      case "grant": return `${DUR[a.dur || "turn"]}${S}は次の効果を得る。『${eff(a.e, "")}』`; case "slay": return `このターン中、${S}がバトルダメージを与えた${sel(a.f).replace(/^/, "")}を破壊する。`;
      case "duel": return `このユニットと${S}で、ダメージステップだけのバトルを行う。`; case "duel2": return `${S}で、ダメージステップだけのバトルを行う。`; case "copy": return `${S}と同じユニットトークン1つをレストで配備する。`;
    }
    return "?" + a.a;
  }
  // ---- 手順
  const tok = (k) => `「${word(k.name)}」（${[trs(k.traits), "AP" + k.ap, "HP" + k.hp, ...Object.entries(k.keywords || {}).map(([q, v]) => ({ no_pair: "パイロットをセットできない", no_untap: "アクティブにできない", no_attack: "アタックできない", no_face: "相手プレイヤーにアタックできない" }[q] || kwt(q, v)))].filter(Boolean).join("・")}）`;
  const may = (o, yes, no) => (o ? no : yes);
  const TO = { hand: "手札に加える", field: "配備する", pair: "このユニットにセットする", top: "デッキの上に戻す" }, TOM = { hand: "手札に加えてもよい", field: "配備してもよい", pair: "このユニットにセットしてもよい", top: "デッキの上に戻してもよい" };
  const REST = { bottom: "デッキの下に戻す", topbottom: "デッキの上か下に戻す", toptrash: "デッキの上かトラッシュに置く", trash: "トラッシュに置く" };
  function step(s) {
    const o = s.opt;
    switch (s.op) {
      case "if": { const c = s.c || [], pre = ifs(c), d = steps(s.do); if (!c.length) return d; return pre + d + (s.else ? "そうでなければ、" + steps(s.else) : ""); }
      case "on": {
        const two = s.sel2, dyn = typeof s.n !== "number", n = dyn ? `${num(s.n)}まで` : s.upto ? `1～${s.n}つ` : `${s.n}つ`, many = two || dyn || s.n > 1, S = many ? "それら" : "それ", x0 = s.pilot_only ? sel({ ...s.sel, pilot: undefined }) + "のパイロット" : sel(s.sel);
        const x = x0, out = `${x}${n}${two ? `と、${sel(two)}${s.n2}つ` : ""}を${may(o, "選ぶ", "選んでもよい")}。` + s.acts.map((a) => act(a, S)).join("");
        if (s.sel.side === "me" && !two && s.acts.some((a) => a.a === "rest")) REF = "そのユニット";
        return out;
      }
      case "all": return s.acts.map((a) => act(a, `${sel(s.sel, s.sel.lv_le_ref ? "そのユニット" : null)}すべて`)).join("");
      case "self": case "foe": case "ref": { const S = { self: "このカード", foe: "その相手のユニット", ref: "そのユニット" }[s.op].replace("このカード", CTX === "base" ? "このベース" : "このユニット"), t = s.acts.map((a) => act(a, S)).join(""); return o ? t.replace(/(にする|与える|する|戻す)。$/, (m, v) => ({ にする: "にしてもよい。", 与える: "与えてもよい。", する: "してもよい。", 戻す: "戻してもよい。" }[v])) : t; }
      case "draw": return s.all ? `プレイヤー全員が${s.n}枚ドローする。` : s.opt ? `相手は${s.n}枚ドローしてもよい。` : s.who === "op" ? `相手は${s.n}枚ドローする。` : `${s.n}枚ドローする。`;
      case "discard": return `手札${s.f ? "の" + cardf(s.f) : ""}${s.n}枚を${may(o, "捨てる", "捨ててもよい")}。` + (s.main_if ? `${cardf({ ...s.main_if, type: "command" })}を捨てたなら、その【メイン】を発動してもよい。` : "");
      case "exile": return `トラッシュの${s.f && Object.keys(s.f).length ? cardf(s.f) : "カード"}${s.n}枚${s.f2 ? `と${cardf(s.f2)}${s.n2}枚` : ""}を${may(o, "除外する", "除外してもよい")}。`;
      case "op_choose": return `相手は、${sel({ ...s.sel, side: "any" })}を自分で1つ選んで${s.a === "rest" ? "レストにする" : "破壊する"}。`; case "op_discard": return `相手は手札${s.n}枚を${s.may ? "捨ててもよい" : "捨てる"}。`; case "op_exile": return `相手は自身のトラッシュの${cardf(s.f)}${s.n}枚を選んで除外する。`; case "op_player": return s.c && s.c.length ? ifs(s.c) : "";
      case "res_rested": return `リソース${s.n}つをレストで置く。`; case "res_active": return `${s.all ? "プレイヤー全員は、それぞれ自身の" : "自分の"}リソース${s.n}つをアクティブにする。`; case "ex": return `${s.all ? "プレイヤー全員は" : ""}EXリソース${s.n}つを${s.rested ? "レストで" : ""}置く。`; case "ex_base": return "EXベースを配備する。";
      case "token": return `${s.who === "op" ? "相手は" : ""}${tok(s.k)}の${s.base ? "ベース" : "ユニット"}トークン${s.n}つを${s.rested ? "レストで" : ""}配備する。`;
      case "dig": return `${s.all ? "プレイヤー全員は、それぞれ自身の" : ""}デッキの上から${s.n}枚を見る。その中の${Object.keys(s.f || {}).length ? cardf(s.f) : "カード"}${s.take}枚を${TOM[s.to]}。残りは${REST[s.rest]}。`;
      case "look": return `デッキの上から${s.n}枚を見る。${s.n === 1 ? `それを${REST[s.rest]}。` : `${s.top}枚を上に戻し、残りを${REST[s.rest]}。`}`; case "mill": return `デッキの上から${s.n}枚をトラッシュに置く。`; case "milled_hand": return `これで置いた${cardf(s.f)}1枚を手札に加える。`;
      case "trash": return `トラッシュの${cardf(s.f)}${s.n}枚を${s.pay ? "コストを支払って" : ""}${may(o, TO[s.to], TOM[s.to])}${s.rested ? "（レストで）" : ""}。`; case "trash_deck": return `トラッシュのカード${s.n}枚を選び、デッキに戻してシャッフルする。`;
      case "hand_deploy": return `手札の${cardf(s.f)}1枚を${may(o, "配備する", "配備してもよい")}。`; case "hand_pair": return `手札の${cardf(s.f)}1枚をこのユニットに${may(o, "セットする", "セットしてもよい")}。`; case "hand_bottom": return `手札の${cardf(s.f)}1枚を公開し、デッキの下に戻す。`;
      case "self_hand": return s.from ? "このカードをトラッシュから手札に加える。" : "このカードを手札に加える。"; case "self_deploy": return "このカードを配備する。"; case "self_main": return "このカードの効果を発動する。"; case "self_exile": return "このカードを除外してもよい。";
      case "pilot_hand": return `セットされている${s.color ? COLN(s.color) : ""}パイロットを${s.top ? "デッキの上" : "手札"}に${may(o, "戻す", "戻してもよい")}。`; case "pilot_main": return "セットされているカードのコマンド効果を発動する。"; case "shield_hand": return `自分のシールド${s.n}つを手札に加える。`;
      case "area_immune": return `このバトル中、自分のシールドエリアは${sel(s.f)}からダメージを受けない。`; case "area_dmg": return `相手のシールドエリアの先頭のカードに${s.n}ダメージを与える。`; case "break_area": return `相手のシールドエリアの先頭から${s.n}枚を破壊する。`;
      case "pair_self": return `その後、このカードをトラッシュから${sel({ ...s.f, side: "me" })}にセットしてもよい。`; case "pair_ref": return `そのカードをトラッシュから${sel(s.f)}にセットしてもよい。`;
      case "copy_kw": return `いずれかのトラッシュの、キーワード効果を持つユニットカード1枚を選ぶ。このターン中、このユニットをAP+${s.ap}し、そのカードのキーワード効果をすべて得る。`; case "pay": return `コスト${s.n}を${may(o, "支払う", "支払ってもよい")}。`;
      case "as_unit": return `このカードを手札に加える。${ifs(s.c)}かわりにAP${s.ap}・HP${s.hp}のユニットとして配備してもよい。`; case "mode": return "次から1つを選んで発動する。" + s.of.map((m) => "\n■" + steps(m)).join(""); case "last_flag": return `このターン中、それらはアタックできない。`; case "duel_each": return "自分と相手が、それぞれ自身のユニット1つを選ぶ。それらでダメージステップだけのバトルを行う。";
    }
    return "?" + s.op;
  }
  const steps = (L) => L.map(step).join("");
  // ---- きっかけ
  const TAG = { deploy: "配備時", attack: "アタック時", destroyed: "破壊時", paired: "セット時", linked: "リンク時", burst: "バースト", main: "メイン", activate_main: "起動・メイン", activate_action: "起動・アクション" };
  function when(e) {
    const f = e.ev || {}, me = CTX === "base" ? "このベース" : "このユニット", w = f.who ? (f.orself ? "このユニットか、" : "") + sel(f.who) : me, foe = f.foe ? sel({ ...f.foe, side: "op" }) : "相手のユニット", bd = f.any ? "ダメージ" : "バトルダメージ";
    const t = { attacks: `${w}が${f.vs_unit ? "相手のユニットに" : ""}アタックしたとき`, deployed: `${w}が配備されたとき`, links: `${w}がリンクしたとき`, kill: `${w}が${bd}で${foe}を破壊したとき`, kill_card: `${w}が${bd}で相手のカードを破壊したとき`, break: `${w}が${bd}で相手のシールドエリアのカードを破壊したとき`,
      hit: `${w}が${foe}にバトルダメージを与えたとき`, hurt: `${w}が${f.enemy ? "相手から" : ""}${DM[f.src || "any"]}を受けたとき`, healed: `${me}が回復したとき`, support_used: `このユニットの《援護》で${sel(f.foe || {})}のAPを上げたとき`, pairs: `${f.pilot && Object.keys(f.pilot).length ? cardf({ ...f.pilot, type: "pilot" }, 1) : "パイロット"}を${w}にセットしたとき`,
      kill_while: f.fx ? "このユニットのアタック中に、効果ダメージで相手のユニットが破壊されたとき" : `このユニットのアタック中に、ダメージで${foe}が破壊されたとき`, weakened: "このユニットのAPが相手の効果で下がったとき", ex: "自分がEXリソースを置いたとき", ex_spent: "自分のEXリソースが除外されたとき", fx_rested: `${w}が${f.enemy ? "相手の" : ""}効果でレストになったとき`, fx_active: "レストのこのユニットが効果でアクティブになったとき",
      command: `自分が${f.ex ? "EXリソースを使って" : ""}${f.f && f.f.traits ? trs(f.f.traits) + "の" : ""}コマンドの効果を発動したとき`, blocked: `このユニットが${foe}にブロックされたとき`, blocks: "このユニットが《ブロッカー》を発動したとき", paid: "自分のユニットの効果でコストを1以上支払ったとき", base_hit: `このベースが${f.foe ? foe + "から" : ""}バトルダメージを受けたとき`, fx_destroyed: `${w}が効果で破壊されたとき`, attacked: "このユニットがアタックされたとき", fx_draw: "自分が効果でドローしたとき" }[e.trigger.slice(3)];
    return (f.if ? ifs(f.if).replace(/なら、$/, "間に、") : "") + (t || "?" + e.trigger) + "、";
  }
  let CTX = "";
  function cost(e) {
    const p = []; if (e.cost) p.push(`コスト${e.cost}`); if (e.rest_self) p.push((CTX === "base" ? "このベース" : "このユニット") + "をレスト"); if (e.discard) p.push(`手札${e.discard}枚を捨てる`);
    for (const s of e.x || []) p.push(step(s).replace(/を選ぶ。それら?を/, "を").replace(/。$/, "")); if (e.destroy_self) p.push("このユニットを破壊"); if (e.bottom_self) p.push("このユニットをデッキの下に戻す"); return p.length ? p.join("、") + "：" : "";
  }
  function eff(e, type, tags) {
    let h = "", cs = [], tg = ""; REF = e.ev && e.ev.who ? "そのユニット" : "このユニット";
    for (const c of e.if || []) { if (c[0] === "link") h += "【リンク中】"; else if (c[0] === "paired") { const q = Object.keys(c[1] || {}).length ? "・" + cardf({ ...c[1], type: "pilot" }, 1) : ""; if (e.trigger === "paired") tg = q; else h += `【セット中${q}】`; } else cs.push(c); }
    const main = e.trigger === "main" && tags ? tags : TAG[e.trigger] ? `【${TAG[e.trigger]}${tg}】` : "", ev = e.trigger.startsWith("ev:");
    h += main; if (e.once) h += "【ターン1回】";
    if (e.trigger === "eot") { const mine = cs.some((c) => c[0] === "my_turn"); cs = cs.filter((c) => c[0] !== "my_turn"); return h + (cs.length ? ifs(cs) : "") + (mine ? "自分のターンの終わりに、" : "ターンの終わりに、") + steps(e.do); }
    const turn = cs.filter((c) => /_turn$/.test(c[0])).map((c) => cond(c) + "中、").join(""), oth = cs.filter((c) => !/_turn$/.test(c[0]));
    return h + (ev ? turn + (oth.length ? ifs(oth) : "") + when(e) : cs.length ? ifs(cs) : "") + (ev ? (e.rest_self ? "このベースをレストにしてもよい。そうしたなら、" : "") : cost(e)) + steps(e.do);
  }
  function stat(s) {
    REF = "このユニット"; const link = (s.if || []).some((c) => c[0] === "link"), pr = (s.if || []).find((c) => c[0] === "paired"); let h = link ? "【リンク中】" : pr ? `【セット中${Object.keys(pr[1] || {}).length ? "・" + cardf({ ...pr[1], type: "pilot" }, 1) : ""}】` : ""; if (s.once) h += "【ターン1回】";
    const me = CTX === "base" ? "このベース" : "このユニット", w = whiles(s.if, CTX);
    if (s.who === "cost") {
      const z = s.zone === "trash" ? "トラッシュのこのカード" : "手札のこのカード", set = s.set_cost != null ? `${s.set_lv != null ? "Lv.とコストを" : "コストを"}${s.set_cost}としてプレイする` : null;
      if (s.alt) return h + `${z}をプレイするとき、${s.alt.destroy ? sel(s.alt.destroy) + "1つを破壊してもよい" : `手札の${cardf(s.alt.discard)}1枚を捨ててもよい`}。そうしたなら、${set}。`;
      const d = [s.lv ? `Lv.${s.lv}` : "", s.cost ? (typeof s.cost === "number" ? `コスト${s.cost}` : `コスト-（${num(s.cost)}）`) : ""].filter(Boolean).join("・");
      return h + w + (s.per ? `${sel(s.per)}1つにつき、` : "") + `${z}${s.pair ? `を${sel(s.pair)}にセットするとき、` : "を"}${set || d + "する"}。`;
    }
    if (s.who === "shields") return h + w + (s.immune ? imm("自分のシールド", s.immune) : `自分のシールドエリアが相手から受ける${DM[s.src]}を${s.dr}軽減する。`);
    if (s.who === "dmg_bonus") return h + `${trs(s.f.traits)}の自分のカードが相手のユニットに与えるダメージを+${s.n}する。`;
    if (s.who === "deploy") return h + w + (typeof s.rest_lv === "number" ? `Lv.${s.rest_lv}以下のユニット（トークン以外）はすべてレストで配備される。` : `カード名に${nms(s.rest_lv.f.name)}を含む自分のユニットとこのユニットの合計以下のLv.の相手のユニットは、レストで配備される。`);
    if (s.who === "start") return h + "相手のターンの開始時、レストの相手のユニットのうち最もLv.が低いものはアクティブにならない。";
    const S = s.who === "self" ? me : s.who === "foe" ? "このユニットとバトル中の相手のユニット" : sel(s.who) + "すべて"; let t = "";
    if (s.ap != null || s.hp || s.kw) t += gain(S, s); if (s.immune) t += imm(S, s.immune); if (s.dr) t += `${S}が相手から受ける${DM[s.src]}を${s.dr}軽減する。`; if (s.aim) t += `${S}は${sel(s.aim)}もアタック先に選べる。`;
    if (s.taunt) t += `${s.taunt === 2 ? "リンクユニット以外の" : ""}相手のユニットは、アタックするとき、できるだけ${S.replace(/すべて$/, "")}を選ぶ。`; if (s.trait) t += `${S}は${trs(s.trait)}を得る。`;
    if (s.flag) t += { ap_guard: `${S}のAPは相手の効果で下がらない。`, no_attack: `${S}はアタックできない。`, no_fx_active: "相手のユニットは、相手の効果でアクティブにならない。", no_target: `相手のユニットは${S}をアタック先に選べない。`, rest_for_base: "自分のユニットの効果でベースをレストにするとき、かわりにこのユニットをレストにしてもよい。", rest_for_unit: `${trs(s.by)}の味方のユニットの効果でユニットをレストにするとき、かわりにこのベースをレストにしてもよい。`, rush: `${S}は、配備したターンでもレストの相手のユニットにアタックできる。` }[s.flag] || "?" + s.flag;
    return h + w + t;
  }
  const memo = {};
  // カード1枚の効果文（1効果1行）
  function lines(c) {
    if (!c) return []; if (memo[c.id] && memo[c.id].t === c.text) return memo[c.id].L;
    CTX = c.type; const L = [], k = c.keywords || {};
    for (const q of Object.keys(KW)) if (k[q]) L.push(kwt(q, k[q]) + `（${KWX[q]}）`);
    const mt = k.action_only ? "【アクション】" : k.action ? "【メイン】/【アクション】" : "【メイン】";
    for (const s of c.static || []) L.push(stat(s));
    for (const e of c.effects || []) L.push(e.trigger === "burst" && e.do.length === 1 && e.do[0].op === "self_main" ? "【バースト】このカードの" + mt + "を発動する。" : eff(e, c.type, mt));
    if (c.type === "command" && c.pilot && c.pilot.name) L.push(`【パイロット】「${word(c.pilot.name)}」（AP+${c.pilot.ap || 0}・HP+${c.pilot.hp || 0}のパイロットとしてもセットできる）`);
    if (c.also_named && c.also_named.length) L.push(`カード名を${nms(c.also_named)}としても扱う。`);
    memo[c.id] = { t: c.text, L }; return L;
  }
  function load(d, cards) {
    D = { names: {}, traits: {}, words: {}, ...d }; E2J = {}; for (const k in memo) delete memo[k];
    for (const c of cards) { c.en = c.en || c.name; if (!(c.en in E2J) && D.names[c.id]) E2J[c.en] = D.names[c.id]; }
    for (const c of cards) c.name = D.names[c.id] || E2J[c.en] || c.en;
    const all = { ...D.words, ...E2J }, ks = Object.keys(all).filter((k) => all[k] !== k && k.length > 2).sort((a, b) => b.length - a.length), q = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    RX = ks.length ? { r: new RegExp("(^|[^A-Za-z])(" + ks.map(q).join("|") + ")(?![A-Za-z])", "g"), m: all } : null;
  }
  // 経過やボタンの文に混ざる英語のカード名を日本語へ
  const conv = (s) => (RX && s ? String(s).replace(RX.r, (m, a, b) => a + RX.m[b]) : s);
  return { load, conv, word, tr, lines, KW, KWX, text: (c) => lines(c).join("\n") };
})();
if (typeof module !== "undefined") module.exports = JA;
