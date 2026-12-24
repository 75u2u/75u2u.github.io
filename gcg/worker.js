// 対戦エンジン（Python）をブラウザ内で動かすワーカー（モジュール型）。
import { loadPyodide } from "./pyodide/pyodide.mjs";
const PYODIDE = new URL("./pyodide/", self.location.href).href;
let api = null, play = null;
// Python 標準ライブラリは stdlib.json（[パス, ソース] の配列）で配り、起動時に無圧縮 zip に組み立てて渡す。
const CRC = (() => { const t = new Uint32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } return t; })();
function crc32(b) { let c = 0xffffffff; for (let i = 0; i < b.length; i++) c = CRC[(c ^ b[i]) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; }
function zipStore(entries) {
  const enc = new TextEncoder(), parts = [], cen = []; let off = 0;
  for (const [name, text] of entries) {
    const nm = enc.encode(name), data = enc.encode(text), crc = crc32(data);
    const lh = new DataView(new ArrayBuffer(30));
    lh.setUint32(0, 0x04034b50, true); lh.setUint16(4, 20, true); lh.setUint16(6, 0x0800, true); lh.setUint16(8, 0, true);
    lh.setUint32(14, crc, true); lh.setUint32(18, data.length, true); lh.setUint32(22, data.length, true); lh.setUint16(26, nm.length, true);
    parts.push(new Uint8Array(lh.buffer), nm, data);
    const ch = new DataView(new ArrayBuffer(46));
    ch.setUint32(0, 0x02014b50, true); ch.setUint16(4, 20, true); ch.setUint16(6, 20, true); ch.setUint16(8, 0x0800, true);
    ch.setUint32(16, crc, true); ch.setUint32(20, data.length, true); ch.setUint32(24, data.length, true); ch.setUint16(28, nm.length, true); ch.setUint32(42, off, true);
    cen.push(new Uint8Array(ch.buffer), nm);
    off += 30 + nm.length + data.length;
  }
  const csize = cen.reduce((a, b) => a + b.length, 0), n = entries.length;
  const eo = new DataView(new ArrayBuffer(22));
  eo.setUint32(0, 0x06054b50, true); eo.setUint16(8, n, true); eo.setUint16(10, n, true); eo.setUint32(12, csize, true); eo.setUint32(16, off, true);
  return new Blob([...parts, ...cen, new Uint8Array(eo.buffer)], { type: "application/zip" });
}
async function getText(src) {     // 配布先によっては .py を置けないので、同じ中身の .txt も探す
  let r = await fetch(src, { cache: "no-cache" }).catch(() => null);
  if (!r || !r.ok) r = await fetch(src + ".txt", { cache: "no-cache" });
  if (!r.ok) throw new Error(src + " を読み込めません (" + r.status + ")");
  return new Uint8Array(await r.arrayBuffer());
}
let post = () => {};
async function boot(opt) {
  const lib = await (await fetch("pyodide/stdlib.json")).json();
  const stdLibURL = URL.createObjectURL(zipStore(lib));
  const py = await loadPyodide({ indexURL: PYODIDE, stdLibURL });
  URL.revokeObjectURL(stdLibURL);
  py.FS.mkdirTree("/app/data");
  const files = [["py/engine.py", "/app/engine.py"], ["py/ai.py", "/app/ai.py"], ["py/ai_search.py", "/app/ai_search.py"],
    ["py/fastclone.py", "/app/fastclone.py"], ["py/sim.py", "/app/sim.py"], ["py/webapi.py", "/app/webapi.py"], ["py/play.py", "/app/play.py"], ["py/ai_learn.py", "/app/ai_learn.py"], ["py/ai_nn.py", "/app/ai_nn.py"], ["py/deck_nn.py", "/app/deck_nn.py"], ["py/ai_value_feat.py", "/app/ai_value_feat.py"], ["py/fx.py", "/app/fx.py"], ["tools/import_cards.py", "/app/import_cards.py"], ["tools/cardtext.py", "/app/cardtext.py"],
    ["data/cards_gcg.json", "/app/data/cards_gcg.json"], ["data/banlist.json", "/app/data/banlist.json"]];
  await Promise.all(files.map(async ([src, dst]) => { py.FS.writeFile(dst, await getText(src)); }));
  if (opt.banText) py.FS.writeFile("/app/data/banlist.json", opt.banText);        // 最新の禁止・制限
  if (opt.cardsText) py.FS.writeFile("/app/data/cards_gcg.json", opt.cardsText);   // 先に起動したエンジンが最新化した内容
  py.runPython('import sys, os\nsys.path.insert(0, "/app"); os.chdir("/app")');
  let sync = null;
  if (opt.sync) {           // 公式カードリスト（非公式データセット経由）を取得して、カードDBを最新にする
    try {
      post("最新のカードリストを取得中…");
      const r = await fetch(opt.sync, { cache: "no-cache" });
      if (!r.ok) throw new Error("HTTP " + r.status);
      const raw = await r.text();
      post("カードリストを変換中…");
      py.globals.set("RAW", raw);
      const res = JSON.parse(py.runPython('import import_cards\nimport_cards.merge_texts(RAW, open("data/cards_gcg.json", encoding="utf-8").read())'));
      py.globals.delete("RAW");
      py.FS.writeFile("/app/data/cards_gcg.json", res.db);
      sync = { ok: true, added: res.added, total: res.total, db: res.db };
    } catch (e) { sync = { ok: false, err: String(e && e.message || e) }; }
  }
  py.runPython("import webapi");
  api = py.pyimport("webapi");
  play = py.pyimport("play");
  const info = JSON.parse(api.init());
  api.set_nn(txt(await getText("data/ai_nn.json")));      // 対戦AIの専用ニューラルネット
  return { ...info, sync };
}
const txt = (b) => (typeof b === "string" ? b : new TextDecoder().decode(b));
let ready = null, deckNN = false;
self.onmessage = async (ev) => {
  const m = ev.data;
  try {
    if (m.type === "boot") { post = (t) => postMessage({ id: m.id, progress: t }); ready = boot(m); postMessage({ id: m.id, ok: true, res: await ready }); return; }
    await ready;
    let res;
    if (m.type === "validate") res = JSON.parse(api.validate(JSON.stringify(m.deck)));
    else if (m.type === "batch") res = JSON.parse(api.batch(JSON.stringify(m.deck), m.ai, JSON.stringify(m.opp), m.oppAi, m.n, m.seed));
    else if (m.type === "replay") res = JSON.parse(api.replay(JSON.stringify(m.deck), m.ai, JSON.stringify(m.opp), m.oppAi, m.seed, JSON.stringify(m.names)));
    else if (m.type === "selfplay") res = JSON.parse(api.selfplay(JSON.stringify(m.deck), m.ai, JSON.stringify(m.opp), m.oppAi, m.n, m.seed));
    else if (m.type === "propose") {
      if (!deckNN) { api.set_deck_nn(txt(await getText("data/deck_nn.json"))); deckNN = true; }      // デッキ構築用NNは使うときに読む
      res = JSON.parse(api.propose(JSON.stringify(m)));
    } else if (m.type === "models") res = JSON.parse(api.set_models(JSON.stringify(m.models || {}), m.cand ? 1 : 0));
    else if (m.type === "play_new") res = JSON.parse(play.new_game(JSON.stringify(m.deck), JSON.stringify(m.opp), m.oppAi, m.seed, m.first, m.myAi || "default"));
    else if (m.type === "play_do") res = JSON.parse(play.do(m.kind, JSON.stringify(m.arg ?? null)));
    postMessage({ id: m.id, ok: true, res });
  } catch (e) {
    postMessage({ id: m.id, ok: false, err: String(e && e.message || e).slice(-600) });
  }
};
