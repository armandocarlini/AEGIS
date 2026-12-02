// AEGIS · operations room
// - Isolation Forest inference in JavaScript from the exported trees (same math as src/detector.py)
// - The store, its database, the incidents and the pytest suite run in the browser (Pyodide), using the
//   same Python files as the local project. Orchestrator rules mirror src/pipeline.py.
// - Developer agent: live through the local studio (python -m src.studio) or replay of real recordings.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
const J = (s) => JSON.stringify(s);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const nf = (v, d = 1) => Number(v).toLocaleString("pt-BR", { minimumFractionDigits: d, maximumFractionDigits: d });
const pct = (v, d = 0) => nf(v * 100, d) + "%";
let M, MET, HIST, BUNDLE, AGENT_RUNS, LIVE = false;

// ---------------- Isolation Forest ----------------
function cFactor(n) { if (n <= 1) return 0; if (n === 2) return 1; return 2 * (Math.log(n - 1) + 0.5772156649015329) - 2 * (n - 1) / n; }
function score(win) {
  const x = M.features.map((f) => Math.fround(Number(win[f])));
  let total = 0;
  for (const t of M.trees) {
    let node = 0, depth = 0;
    while (t.left[node] !== -1) { node = x[t.feature_map[t.feature[node]]] <= t.threshold[node] ? t.left[node] : t.right[node]; depth++; }
    total += depth + cFactor(t.n_samples[node]);
  }
  return Math.pow(2, -(total / M.trees.length) / cFactor(M.max_samples));
}
const isAnom = (s) => s > M.threshold;

// ---------------- Pyodide ----------------
let py = null, BR = null;
const ROOTDIR = "/home/pyodide/aegis";
async function initPython() {
  try {
    py = await loadPyodide();
    $("pyst").textContent = "carregando numpy, sqlite3, pytest…";
    await py.loadPackage(["numpy", "sqlite3"]);
    try { await py.loadPackage(["pytest"]); } catch (e) { await py.loadPackage("micropip"); await py.pyimport("micropip").install("pytest"); }
    for (const [path, text] of Object.entries(BUNDLE)) {
      const full = `${ROOTDIR}/${path}`;
      py.FS.mkdirTree(full.slice(0, full.lastIndexOf("/")));
      py.FS.writeFile(full, text);
    }
    py.runPython(`import os, sys\nos.chdir(${J(ROOTDIR)})\nsys.path.insert(0, ${J(ROOTDIR)})\nimport src.browser_runtime as br`);
    BR = py.globals.get("br");
    $("pyst").textContent = "Python pronto";
    render();
  } catch (e) {
    console.error(e);
    $("pyst").textContent = "Python indisponível";
    out("mon", "# Não foi possível carregar o Python no navegador (rede bloqueada?). Recarregue a página.", "r");
  }
}
const pyCall = (fn, ...args) => JSON.parse(BR[fn](...args));
const pySha = (p) => BR.sha256(p);
function pyDiff(a, b) {
  return py.runPython(`import difflib\n"".join(difflib.unified_diff(open(${J(a)}).read().splitlines(True), open(${J(b)}).read().splitlines(True), "a/orders_service.py", "b/orders_service.py"))`);
}

// ---------------- terminals ----------------
const TERM = { agent: "tAgent", mon: "tMon", test: "tTest", dep: "tDep" };
function out(t, text, cls = "") {
  const el = $(TERM[t]), d = document.createElement("div");
  d.className = "l " + cls; d.textContent = text; el.appendChild(d);
  while (el.children.length > 500) el.firstChild.remove();
  el.scrollTop = el.scrollHeight; return d;
}
function pane(t, dot, status) {
  const ids = { agent: ["dAgent", "sAgent"], mon: ["dMon", "sMon"], test: ["dTest", "sTest"], dep: ["dDep", "sDep"] }[t];
  $(ids[0]).className = "dot " + (dot || ""); if (status !== undefined) $(ids[1]).textContent = status;
}
function intro() {
  for (const t of Object.keys(TERM)) $(TERM[t]).innerHTML = "";
  out("mon", "# Avalia cada 10 s de acessos. Vermelho = anormal.", "c");
  out("agent", "# Investiga o alerta e escreve a correção numa cópia.", "c");
  out("agent", LIVE ? "# Claude Code ao vivo." : "# Respostas gravadas de execuções reais do Claude Code.", "c");
  out("test", "# 8 testes automáticos validam cada correção.", "c");
  out("dep", "# Publica só o código aprovado. Desfaz se o problema voltar.", "c");
  pane("agent", "", "aguardando alerta"); pane("mon", "", "desligado"); pane("test", "", ""); pane("dep", "", "");
}

// ---------------- scenario & state ----------------
const SC = {
  growth: { title: "Crescimento do uso", trigger: "Começar uma promoção", story: "uma promoção traz muitos pedidos novos a cada instante", test: "test_regression_query_count_is_constant", testName: "consultas não podem crescer com o número de pedidos" },
  gift: { title: "Dado inesperado", trigger: "Cliente faz um pedido com brinde", story: "um cliente faz um pedido com um brinde, um item que não tem preço", test: "test_regression_item_without_price", testName: "pedido com item sem preço (brinde)" },
  dblock: { title: "Banco instável", trigger: "Iniciar a rotina de backup", story: "uma rotina de backup começa a travar o banco de dados por instantes", test: "test_regression_transient_lock_is_retried", testName: "banco travado por instantes" },
};
const TESTNAMES = { test_contract_and_values: "resposta correta e no formato combinado", test_empty_database: "loja sem pedidos", test_order_without_items_and_multiple_orders: "pedido sem itens",
  test_item_order_preserved: "ordem dos itens", test_regression_query_count_is_constant: SC.growth.testName, test_regression_item_without_price: SC.gift.testName, test_regression_transient_lock_is_retried: SC.dblock.testName };
const OPEN_AFTER = 2, VERIFY_WINDOWS = 4, TICK_MS = 1100, VERSION = "2.4.0";
let S, chart;
function fresh(sc) {
  return { sc, state: "OFF", active: null, prev: null, w: 0, timer: null, busy: false, pts: [], logs: [], triggered: false, tTrigW: null,
    consecutive: 0, incident: null, cand: null, validation: null, before: null, approval: null, verify: null, edited: false,
    refinedUsed: false, agentBusy: false, tIncW: null, tIncMs: null, tFixMs: null, seenErr: new Set(), normal: [] };
}
function release(version, src, note) {
  if (S.active) S.prev = { ...S.active };
  const path = `prod/releases/${version}/orders_service.py`;
  if (src !== path) BR.write_file(path, BR.read_file(src));
  S.active = { version, path, sha: pySha(path) };
  out("dep", `→ versão ${version} no ar (${note})`, "h");
}

// ---------------- monitoring loop ----------------
function startSystem() {
  py.runPython(`import src.browser_runtime as br\nbr.start(${J(S.sc)})`);
  release(VERSION, `src/scenarios/${S.sc}/orders_service.py`, "produção");
  S.state = "MONITORING"; pane("mon", "run", "observando");
  out("mon", `$ monitor orders-api   # ${SC[S.sc].title}`, "h");
  out("mon", `# Machine Learning · Isolation Forest · limite calibrado ${nf(M.threshold, 4)}`, "c");
  S.timer = setInterval(tick, TICK_MS);
  render();
}
const clock = (w) => new Date(Date.UTC(2026, 10, 26, 10, 0, 0) + w * 10000).toISOString().slice(11, 19);
function tick() {
  if (S.busy || !BR) return;
  S.busy = true;
  try {
    const r = pyCall("serve_window", S.active.path, S.w, S.active.version);
    const f = r.features, s = score(f), a = isAnom(s);
    S.logs.push(...r.logs); if (S.logs.length > 20000) S.logs.splice(0, S.logs.length - 20000);
    const p = { w: S.w, s, f, v: S.active.version }; S.pts.push(p); if (S.pts.length > 50) S.pts.shift();
    if (!S.triggered) S.normal.push(f);
    setChart();
    out("mon", `${clock(S.w)}  ${nf(f.latency_mean_ms, 0).padStart(3)} ms  ${nf(f.db_queries_mean).padStart(4)} consultas  erros ${pct(f.error_rate).padStart(4)}   nível ${nf(s, 4)} · ${a ? "ANORMAL" : "normal"}`, a ? "r" : "g");
    for (const l of r.logs) {
      const m = l.error || (l.warnings && l.warnings[0]);
      if (m && !S.seenErr.has(m.slice(0, 60))) { S.seenErr.add(m.slice(0, 60)); out("mon", `   ↳ ${l.status} ${m}`, l.error ? "r" : "y"); }
    }
    $("hLat").textContent = nf(f.latency_mean_ms, 0) + " ms"; $("hQ").textContent = nf(f.db_queries_mean); $("hErr").textContent = pct(f.error_rate); $("hVer").textContent = S.active.version;
    for (const id of ["hLat", "hQ", "hErr"]) $(id).className = a ? "bad" : "";
    $("opsTitle").textContent = `orders-api · produção ${S.active.version} · ${r.orders} pedidos hoje`;
    S.w++;
    if (S.state === "MONITORING") {
      S.consecutive = a ? S.consecutive + 1 : 0;
      if (S.triggered && S.consecutive >= OPEN_AFTER) openIncident(f, s, r.logs);
      else if (S.w === 3 && !S.triggered) render();
    } else if (S.state === "VERIFYING") verifyStep(a);
  } catch (e) { console.error(e); out("mon", "erro: " + e.message, "r"); clearInterval(S.timer); S.timer = null; }
  finally { S.busy = false; }
}
function trigger() {
  S.triggered = true; S.tTrigW = S.w;
  py.runPython("import src.browser_runtime as br\nbr.trigger()");
  out("mon", `## EVENTO: ${SC[S.sc].story}. Código não mudou.`, "y");
  render();
}
function avg(list, k) { return list.reduce((a, f) => a + f[k], 0) / Math.max(list.length, 1); }
function openIncident(f, s, logs) {
  S.tIncW = S.w; S.tIncMs = Date.now();
  const base = {}; for (const k of M.features) base[k] = +avg(S.normal.slice(-6), k).toFixed(3);
  const errors = [...new Set(logs.filter((l) => l.error).map((l) => l.error))];
  S.incident = { id: "INC-" + new Date().toISOString().replace(/[-:]/g, "").slice(0, 15), service: "orders-api GET /orders/summary (resumo dos pedidos do dia)",
    version: S.active.version, version_sha256: S.active.sha, deploys_during_period: "none (the active version did not change)",
    anomaly_score: +s.toFixed(4), threshold: +M.threshold.toFixed(4), consecutive_anomalous_windows: OPEN_AFTER,
    features: f, baseline_features: base, http_status_observed: [...new Set(logs.map((l) => l.status))].sort(),
    error_messages: errors, sample_logs: [...logs.filter((l) => l.error).slice(0, 3), ...logs.filter((l) => !l.error).slice(0, 3)] };
  out("mon", `!! ALERTA aberto em ${(S.tIncW - S.tTrigW) * 10} s. ${OPEN_AFTER} intervalos seguidos acima do limite de ${nf(M.threshold, 4)}. Métricas e logs reunidos para investigação.`, "r h");
  pane("mon", "bad", "alerta aberto");
  pane("agent", "warn", "alerta recebido");
  S.state = "ANOMALY_DETECTED"; itab = followDemoCode ? "code" : "inc"; render();
}

// ---------------- agent ----------------
function wsPath() { return `workspaces/${S.incident.id}/orders_service.py`; }
async function playTrace(rec) {
  const trace = rec.trace || [], total = Math.max(rec.duration_s || 1, 1), scale = Math.min(1, 6 / total);
  let last = 0;
  for (const e of trace) {
    await sleep(Math.max(120, (e.t - last) * 1000 * scale)); last = e.t;
    const tt = `[${String(Math.floor(e.t / 60)).padStart(2, "0")}:${String(Math.floor(e.t % 60)).padStart(2, "0")}]`;
    if (e.kind === "tool") {
      const verb = { Read: "Lendo", Edit: "Editando", Write: "Escrevendo", MultiEdit: "Editando" }[e.tool] || e.tool;
      out("agent", `${tt} ● ${verb} ${e.target}`, "o");
      if (e.tool === "Read" && e.target === "INCIDENT.md") {
        const i = S.incident;
        for (const m of i.error_messages.slice(0, 1)) out("agent", `        ${m}`, "c");
      }
    }
  }
}
function resumoOf(md) { const m = md.match(/##\s*Resumo\s*\n([\s\S]*?)(\n##\s|$)/i); return (m ? m[1] : "").trim(); }
function revisionOf(md) { const m = md.match(/##\s*Revis[ãa]o solicitada\s*\n([\s\S]*?)(\n##\s|$)/i); return m ? m[1].trim() : ""; }
async function applyProposal(rec, label) {
  const ws = wsPath();
  BR.write_file(ws, rec.code);
  S.cand = { path: ws, sha: pySha(ws), code: rec.code, diagnosis: rec.diagnosis, kind: label, diff: pyDiff(S.active.path, ws) };
  S.validation = null; S.approval = null; S.edited = false;
  const add = (S.cand.diff.match(/^\+(?!\+\+)/gm) || []).length, del = (S.cand.diff.match(/^-(?!--)/gm) || []).length;
  out("agent", `        +${add} −${del} linhas`, "c");
  const resumo = label === "refined" ? revisionOf(rec.diagnosis) || resumoOf(rec.diagnosis) : resumoOf(rec.diagnosis);
  if (resumo) out("agent", resumo, "th");
  out("agent", label === "bad" ? "✓ correção errada pronta" : `✓ pronta em ${nf(rec.duration_s, 0)} s${LIVE ? "" : " (gravação real)"}`, "g");
  pane("agent", "ok", "proposta pronta");
  out("dep", `nova correção #${S.cand.sha.slice(0, 8)} (produção não mudou)`, "c");
  S.state = "PATCH_PROPOSED"; itab = followDemoCode ? "code" : "diag"; render();
}
async function callLive(payload) {
  const r = await fetch("api/agent", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  const j = await r.json(); if (!r.ok) throw new Error(j.error || r.statusText); return j;
}
async function runAgent(kind) {
  if (S.agentBusy) return;
  S.agentBusy = true; S.state = "INVESTIGATING"; render();
  pane("agent", "run", kind === "bad" ? "correção errada" : "depurando");
  try {
    if (kind === "bad") {
      out("agent", "$ correção errada (demonstração, não é do agente)", "h");
      await sleep(400);
      const code = BR.read_file(S.active.path).replace("def get_orders_summary(db):", "def get_orders_summary(db):  # micro-otimização sem efeito");
      out("agent", "● Só muda um comentário. O bug continua.", "y");
      await applyProposal({ code, diagnosis: "## Resumo\nCorreção errada de demonstração. Só muda um comentário; o bug continua.\n", duration_s: 0, trace: [] }, "bad");
    } else if (LIVE) {
      out("agent", `$ claude "investigue o alerta e corrija o código"`, "h");
      const wait = out("agent", "● trabalhando…", "o cursor");
      const r = await callLive({ mode: "propose", incident: S.incident, code: BR.read_file(S.active.path) });
      wait.classList.remove("cursor");
      await playTrace({ trace: r.trace, duration_s: r.duration_s });
      await applyProposal(r, "agent");
    } else {
      const rec = AGENT_RUNS[S.sc].proposal;
      out("agent", `$ claude "investigue o alerta e corrija o código"`, "h");
      await playTrace(rec);
      await applyProposal(rec, "agent");
    }
  } catch (e) { out("agent", "erro do agente: " + e.message, "r"); pane("agent", "bad", "erro"); S.state = S.cand ? "PATCH_PROPOSED" : "ANOMALY_DETECTED"; }
  finally { S.agentBusy = false; render(); }
}
async function askAgent(text) {
  text = text.trim(); if (!text || S.agentBusy) return;
  out("agent", "› " + text, "b");
  const rec = AGENT_RUNS[S.sc].refined;
  const isRecorded = rec.request && text === rec.request;
  if (!LIVE && !isRecorded) {
    out("agent", "# Aqui o agente é gravado. Use a sugestão abaixo.", "c");
    out("agent", "# Para pedidos livres: python -m src.studio", "c");
    return;
  }
  S.agentBusy = true; S.state = "INVESTIGATING"; S.approval = null; S.validation = null; render();
  pane("agent", "run", "revisando a correção");
  out("dep", "aprovação anterior cancelada", "y");
  try {
    if (LIVE) {
      const wait = out("agent", "● revisando…", "o cursor");
      const r = await callLive({ mode: "refine", incident: S.incident, code: BR.read_file(S.cand.path), diagnosis: S.cand.diagnosis, request: text });
      wait.classList.remove("cursor");
      await playTrace({ trace: r.trace, duration_s: r.duration_s });
      await applyProposal(r, "refined");
    } else {
      await playTrace(rec);
      await applyProposal(rec, "refined");
      S.refinedUsed = true;
    }
  } catch (e) { out("agent", "erro do agente: " + e.message, "r"); pane("agent", "bad", "erro"); S.state = "PATCH_PROPOSED"; }
  finally { S.agentBusy = false; render(); }
}

// ---------------- tests, review, publish ----------------
async function runTests() {
  S.state = "VALIDATING"; render(); pane("test", "run", "rodando");
  await sleep(60);
  if (!S.before) {
    out("test", `$ pytest   # versão no ar`, "h");
    S.before = pyCall("run_tests", S.active.path);
    printTests(S.before);
  }
  out("test", `$ pytest   # ${S.cand.kind === "bad" ? "correção errada" : S.edited ? "sua edição" : "correção"}`, "h");
  S.validation = pyCall("run_tests", S.cand.path);
  printTests(S.validation);
  const passedIncident = !S.validation.failed.some((n) => n.startsWith(SC[S.sc].test));
  if (S.validation.passed) {
    out("test", `✓ o teste do problema agora passa`, "g");
    pane("test", "ok", S.validation.summary.replace(/ in .*/, ""));
    out("dep", "testes OK, aguardando sua revisão", "g");
    S.state = "AWAITING_APPROVAL"; itab = "code";
  } else {
    const names = [...new Set(S.validation.failed.map((n) => TESTNAMES[n.split("[")[0]] || n))];
    out("test", `✗ barrada: ${names.join("; ")}`, "r");
    pane("test", "bad", S.validation.summary.replace(/ in .*/, ""));
    out("dep", "testes falharam: nada é publicado", "r");
    S.state = "TESTS_FAILED";
  }
  render();
}
function printTests(r) {
  const fails = r.output_tail.split("\n").filter((l) => l.startsWith("FAILED ")).map((l) => l.split("::")[1].split(" ")[0]);
  for (const n of [...new Set(fails.map((x) => TESTNAMES[x.split("[")[0]] || x))]) out("test", `  ✗ ${n}`, "r");
  out("test", r.summary, r.passed ? "g" : "r");
}
function approve() {
  const now = pySha(S.cand.path);
  if (S.state !== "AWAITING_APPROVAL" || !S.validation?.passed || now !== S.validation.service_sha256) { out("dep", "aprovação recusada: o código não é o que foi testado", "r"); return; }
  S.approval = { sha: now, at: new Date().toISOString() };
  out("dep", `✓ APROVADO por você (código #${now.slice(0, 8)})`, "g h");
  pane("dep", "warn", "aprovado, aguardando publicação");
  render();
}
function reject() {
  S.approval = null; out("dep", "✗ REJEITADO: nada publicado", "y h");
  pane("dep", "", "rejeitado"); S.state = "REJECTED"; render();
}
function promote() {
  const now = pySha(S.cand.path);
  if (!S.approval || now !== S.approval.sha) { S.approval = null; out("dep", "PUBLICAÇÃO RECUSADA: o código mudou depois da aprovação", "r h"); S.state = "PATCH_PROPOSED"; render(); return; }
  release("2.4.1", S.cand.path, "correção aprovada");
  pane("dep", "run", "verificando");
  const smoke = pyCall("smoke_test", S.active.path);
  out("dep", smoke.ok ? "teste rápido OK" : "teste rápido falhou", smoke.ok ? "g" : "r");
  if (!smoke.ok) { rollback("smoke test falhou"); return; }
  S.verify = { flags: [] }; S.state = "VERIFYING";
  out("dep", "verificando em produção…", "c");
  render();
}
function verifyStep(a) {
  S.verify.flags.push(a);
  const f = S.verify.flags, n = f.length;
  out("dep", `  ${n}/${VERIFY_WINDOWS} ${a ? "anormal" : "normal"}`, a ? "r" : "g");
  if (n >= OPEN_AFTER && f.slice(-OPEN_AFTER).every(Boolean)) { rollback("o problema continuou"); return; }
  if (n >= VERIFY_WINDOWS) {
    S.tFixMs = Date.now(); S.state = "VERIFIED";
    out("dep", "✓ VERIFICADO: tudo normal", "g h");
    pane("dep", "ok", "verificado"); pane("mon", "run", "observando"); pane("agent", "ok", "concluído");
  }
  render();
}
function rollback(why) {
  const bad = S.active.version;
  release(S.prev.version, S.prev.path, "rollback automático");
  out("dep", `↺ DESFEITO: ${why}`, "r h");
  pane("dep", "bad", "rollback"); S.approval = null; S.validation = null; S.state = "ROLLED_BACK"; render();
}
let CM = null;  // CodeMirror editor instance (IDE-like editor with line numbers, highlighting and soft wrap)
function editorValue() { return CM ? CM.getValue() : ($("codeEdit")?.value ?? ""); }
function saveEdit() {
  const text = editorValue();
  if (text === S.cand.code) return;
  const sha = BR.write_file(S.cand.path, text);
  S.cand.code = text; S.cand.sha = sha; S.cand.diff = pyDiff(S.active.path, S.cand.path); S.edited = true; S.cand.kind = "edited";
  const hadApproval = !!S.approval; S.approval = null; S.validation = null;
  out("dep", `você editou o código${hadApproval ? " (aprovação cancelada)" : ""}`, "y");
  pane("test", "", "rodar de novo");
  S.state = "PATCH_PROPOSED"; render();
}

// ---------------- rendering: pipeline, need panel, inspector, chart ----------------
let itab = "diag", followDemoCode = false, seenDemoPatch = null;
function stageStatus() {
  const st = S.state, s = {};
  s.monitor = S.active ? ["run", S.triggered ? "evento em curso" : "uso normal"] : ["", "desligado"];
  s.detect = S.incident ? ["ok", `alerta em ${(S.tIncW - S.tTrigW) * 10} s`] : S.triggered ? ["run", "observando o evento"] : ["", "sem alerta"];
  s.debug = st === "INVESTIGATING" ? ["run", "agente trabalhando"] : S.cand ? ["ok", { bad: "correção errada", edited: "editada por você", refined: "revisada a pedido", agent: "proposta pronta" }[S.cand.kind]] : S.incident ? ["warn", "aguardando"] : ["", ""];
  s.test = st === "VALIDATING" ? ["run", "rodando"] : S.validation ? (S.validation.passed ? ["ok", "8 de 8"] : ["bad", "barrada"]) : S.cand ? ["warn", "pendente"] : ["", ""];
  s.review = S.approval ? ["ok", "aprovado"] : st === "REJECTED" ? ["bad", "rejeitado"] : st === "AWAITING_APPROVAL" ? ["warn", "precisa de você"] : ["", ""];
  s.publish = ["VERIFYING", "VERIFIED"].includes(st) ? ["ok", "versão 2.4.1"] : st === "ROLLED_BACK" ? ["bad", "desfeito"] : S.approval ? ["warn", "pronto para publicar"] : ["", ""];
  s.verify = st === "VERIFYING" ? ["run", `${S.verify.flags.length}/${VERIFY_WINDOWS} intervalos`] : st === "VERIFIED" ? ["ok", "normal"] : st === "ROLLED_BACK" ? ["bad", "problema persistiu"] : ["", ""];
  return s;
}
const STAGES = [["monitor", "Monitorar"], ["detect", "Detectar"], ["debug", "Depurar"], ["test", "Testar"], ["review", "Revisão humana"], ["publish", "Publicar"], ["verify", "Verificar"]];
function renderStages() {
  const s = stageStatus();
  const cur = STAGES.findIndex(([k]) => k !== "monitor" && ["run", "warn"].includes(s[k][0]));
  $("stages").innerHTML = STAGES.map(([k, name], i) => `<li class="${i === cur ? "cur" : ""}"><span class="dot ${s[k][0]}"></span><div><b>${name}</b><span>${esc(s[k][1])}</span></div></li>`).join("");
}
let NEED_ACTS = [];
function btn(label, fn, cls = "") { NEED_ACTS.push(fn); return `<button class="btn ${cls}" data-a="${NEED_ACTS.length - 1}">${label}</button>`; }
// The "Precisa de você" panel: ONE recommended action at a time (with what it does). Real choices
// only appear in the human review, each with "when to use". Failure simulations live apart.
function choice(label, fn, cls, when) { return `<div class="choice">${btn(label, fn, cls)}<span>${esc(when)}</span></div>`; }
function canAskRecorded() { return LIVE || !S.refinedUsed; }
function askSuggested() {
  if (LIVE) { $("askInput").focus(); out("agent", "# Escreva o pedido no campo abaixo e envie.", "c"); return; }
  askAgent(AGENT_RUNS[S.sc].refined.request);
}
function editMyself() { itab = "code"; renderInsp(); $("codeEdit")?.focus(); }
function renderNeed() {
  const st = S.state, sc = SC[S.sc];
  let step = "", p = "", why = "", main = "", hint = "", extra = "", count = false;
  NEED_ACTS = [];
  const ask = AGENT_RUNS?.[S.sc]?.refined?.request;
  if (st === "OFF") {
    step = "1 de 7 · Ligar"; p = "Ligue o sistema.";
    why = `Situação escolhida: ${sc.title}. Troque no topo se quiser.`;
    main = BR ? btn("Ligar o sistema", startSystem, "primary") : `<span class="small muted">preparando…</span>`;
    hint = "A loja entra no ar e o Isolation Forest começa a avaliar a telemetria.";
  } else if (st === "MONITORING" && !S.triggered) {
    step = "2 de 7 · Provocar o problema"; p = S.w < 3 ? "Sistema funcionando." : "Tudo normal. Agora provoque o problema.";
    why = S.w < 3 ? "Aguarde alguns pontos verdes no gráfico." : `Simula algo comum em produção: ${sc.story}.`;
    if (S.w >= 3) { main = btn(sc.trigger, trigger, "primary"); hint = "Ninguém mexe no código. Veja se o AEGIS percebe."; }
  } else if (st === "MONITORING") {
    step = "3 de 7 · Machine Learning"; p = "Isolation Forest avaliando os acessos.";
    why = `O modelo calcula o nível de anomalia a cada intervalo de 10 s. ${OPEN_AFTER} intervalos seguidos acima do limite abrem um incidente.`;
  } else if (st === "ANOMALY_DETECTED") {
    const i = S.incident;
    step = "3 de 7 · Machine Learning"; p = `O Isolation Forest sinalizou o problema em ${(S.tIncW - S.tTrigW) * 10} s.`;
    const symptom = i.features.error_rate > .05 ? `${pct(i.features.error_rate)} dos acessos estão com erro.` : `Consultas ao banco por acesso: ${nf(i.baseline_features.db_queries_mean, 0)} → ${nf(i.features.db_queries_mean, 0)}.`;
    why = `Nível de anomalia ${nf(i.anomaly_score, 4)}, acima do limite ${nf(i.threshold, 4)} por ${i.consecutive_anomalous_windows} intervalos. ${symptom}`;
    main = btn("Acionar o agente", () => runAgent("agent"), "primary"); hint = "O agente usa as métricas e os logs do incidente para investigar e propor uma correção. A proposta passa por testes e revisão humana.";
    extra = `<details class="sim"><summary>Testar as proteções (opcional)</summary><div class="choice">${btn("Simular erro do agente", () => runAgent("bad"), "ghost")}<span>Envia uma correção ruim de propósito para ver os testes barrando.</span></div></details>`;
  } else if (st === "INVESTIGATING") {
    step = "4 de 7 · Corrigir"; p = "O agente está trabalhando."; why = "Acompanhe no terminal agente-debug.";
  } else if (st === "PATCH_PROPOSED") {
    step = "5 de 7 · Testar"; p = S.edited ? "Você mudou o código." : "A correção está pronta.";
    why = S.edited ? "Todo código novo precisa passar pelos testes de novo." : "Antes de chegar a você, ela passa por 8 testes automáticos.";
    main = btn("Rodar os testes", runTests, "primary"); hint = "Se falhar, a correção é barrada.";
  } else if (st === "VALIDATING") {
    step = "5 de 7 · Testar"; p = "Rodando os testes…";
  } else if (st === "TESTS_FAILED") {
    step = "5 de 7 · Testar"; p = "Os testes barraram a correção."; why = "Ela não resolve o problema. Nada foi publicado.";
    main = btn("Pedir nova correção", () => runAgent("agent"), "primary"); hint = "O agente tenta de novo.";
  } else if (st === "AWAITING_APPROVAL" && !S.approval) {
    count = true; step = "6 de 7 · Sua revisão"; p = "Passou nos testes. Agora você decide.";
    why = "Leia o resumo e o código ao lado. Escolha uma opção:";
    main = choice("Aprovar", approve, "go", "A correção faz sentido.")
      + (ask && canAskRecorded() ? choice("Pedir ajuste", askSuggested, "", LIVE ? "Você quer uma melhoria. Escreva o pedido no terminal." : `Pede ao agente: “${ask}”`) : "")
      + choice("Editar eu mesmo", editMyself, "", "Você quer mudar um detalhe no código.")
      + choice("Rejeitar", reject, "stop", "Você não confia na correção. Nada é publicado.");
  } else if (st === "AWAITING_APPROVAL") {
    count = true; step = "7 de 7 · Publicar"; p = "Aprovado. Pode publicar.";
    main = btn("Publicar a correção", promote, "primary"); hint = "O AEGIS publica e confere se o problema sumiu. Se não sumir, desfaz.";
  } else if (st === "VERIFYING") {
    step = "7 de 7 · Verificar"; p = "Publicado. Conferindo em produção…"; why = "O Isolation Forest avalia a telemetria da versão nova. Se a anomalia persistir, o AEGIS desfaz a mudança.";
  } else if (st === "VERIFIED") {
    const bef = S.pts.filter((q) => q.v === VERSION && q.w >= S.tTrigW).map((q) => q.f), aft = S.pts.filter((q) => q.v === "2.4.1").map((q) => q.f);
    const ch = [];
    if (Math.abs(avg(bef, "error_rate") - avg(aft, "error_rate")) > .02) ch.push(`Erros ${pct(avg(bef, "error_rate"))} → ${pct(avg(aft, "error_rate"))}`);
    if (Math.abs(avg(bef, "db_queries_mean") - avg(aft, "db_queries_mean")) > 1) ch.push(`Consultas ${nf(avg(bef, "db_queries_mean"))} → ${nf(avg(aft, "db_queries_mean"))}`);
    if (Math.abs(avg(bef, "latency_mean_ms") - avg(aft, "latency_mean_ms")) > 3) ch.push(`Tempo ${nf(avg(bef, "latency_mean_ms"), 0)} → ${nf(avg(aft, "latency_mean_ms"), 0)} ms`);
    step = "Concluído"; p = "Problema resolvido."; why = `${ch.join(". ")}. Detectado em ${(S.tIncW - S.tTrigW) * 10} s.`;
    main = btn("Ver o próximo problema", () => { const ks = Object.keys(SC); selectScenario(ks[(ks.indexOf(S.sc) + 1) % ks.length]); }, "primary");
    hint = "Ou troque a situação no topo.";
  } else if (st === "ROLLED_BACK") {
    step = "7 de 7 · Verificar"; p = "A correção não resolveu e foi desfeita.";
    why = "Ela passou nos testes, mas em produção o problema continuou. A versão anterior voltou ao ar.";
    if (ask && canAskRecorded()) { main = btn("Pedir ajuste ao agente", askSuggested, "primary"); hint = LIVE ? "Escreva no terminal o que melhorar." : `Pede: “${ask}”`; }
    else { main = btn("Editar eu mesmo", editMyself, "primary"); hint = "Ajuste o código e teste de novo."; }
  } else if (st === "REJECTED") {
    step = "6 de 7 · Sua revisão"; p = "Você rejeitou. Nada foi publicado.";
    main = btn("Pedir nova correção", () => runAgent("agent"), "primary"); hint = "O agente faz outra proposta.";
  }
  $("need").innerHTML = `${step ? `<div class="stepno">${esc(step)}</div>` : ""}<p>${esc(p)}</p>${why ? `<div class="why">${esc(why)}</div>` : ""}
    <div class="acts${main.includes('class="choice"') ? " list" : ""}">${main}</div>${hint ? `<div class="hint">${esc(hint)}</div>` : ""}${extra}`;
  $("needCount").hidden = !count;
}
function md2html(md) {
  let html = "", inList = false;
  const inline = (t) => esc(t).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
  for (const l of md.split("\n")) {
    if (/^\s*([-*]|\d+\.) /.test(l)) { if (!inList) { html += "<ul>"; inList = true; } html += `<li>${inline(l.replace(/^\s*([-*]|\d+\.) /, ""))}</li>`; continue; }
    if (inList) { html += "</ul>"; inList = false; }
    if (/^### /.test(l)) html += `<h3>${inline(l.slice(4))}</h3>`;
    else if (/^## /.test(l)) html += `<h2>${inline(l.slice(3))}</h2>`;
    else if (/^# /.test(l)) html += `<h1>${inline(l.slice(2))}</h1>`;
    else if (/^```/.test(l)) continue;
    else if (l.trim()) html += `<p>${inline(l)}</p>`;
  }
  return html + (inList ? "</ul>" : "");
}
function colorDiff(d) { return d.split("\n").map((l) => `<span class="${l.startsWith("@@") ? "hunk" : l.startsWith("+") ? "add" : l.startsWith("-") ? "del" : ""}">${esc(l)}</span>`).join("\n"); }
const EDITABLE = ["PATCH_PROPOSED", "TESTS_FAILED", "AWAITING_APPROVAL", "REJECTED", "ROLLED_BACK"];
function demoChangeLines(diff) {
  const changes = [];
  let line = null;
  for (const text of diff.split("\n")) {
    const match = /^@@ .* \+(\d+)(?:,\d+)? @@/.exec(text);
    if (match) line = Number(match[1]) - 1;
    else if (line !== null && text.startsWith("+")) changes.push(line++);
    else if (line !== null && text.startsWith(" ")) line++;
  }
  return changes;
}
function renderInsp() {
  $("bDemoCode").setAttribute("aria-pressed", followDemoCode);
  document.querySelectorAll("#itabs button").forEach((b) => b.classList.toggle("on", b.dataset.it === itab));
  const body = $("ibody");
  $("opsGrid").classList.toggle("code-open", itab === "code");
  if (itab === "code" && CM?.hasFocus() && S.cand && EDITABLE.includes(S.state) && editorValue() !== S.cand.code) return;
  if (itab !== "code") { CM = null; $("opsGrid").classList.remove("full"); }
  if (itab === "diag") {
    if (!S.cand) { body.innerHTML = `<div class="empty">O diagnóstico do agente aparece aqui quando ele terminar.</div>`; return; }
    const res = resumoOf(S.cand.diagnosis), rest = S.cand.diagnosis.replace(/^#[^\n]*\n/, "").replace(/##\s*Resumo\s*\n[\s\S]*?(?=\n##\s|$)/i, "");
    const rev = revisionOf(S.cand.diagnosis);
    body.innerHTML = `<div class="kicker">Diagnóstico${S.cand.kind === "refined" ? " · revisado" : S.cand.kind === "edited" ? " · editado por você" : ""}</div>
      <div class="md">${res ? `<div class="resumo">${md2html(res)}</div>` : ""}${rev ? `<div class="resumo">${md2html("**Revisão pedida:** " + rev)}</div>` : ""}</div>
      <div class="kicker" style="margin-top:14px">O que mudou no código</div><pre class="diff">${colorDiff(S.cand.diff || "(sem diferença)")}</pre>
      ${rest.trim() ? `<details><summary>Diagnóstico completo</summary><div class="md">${md2html(rest)}</div></details>` : ""}`;
  } else if (itab === "code") {
    const editable = S.cand && EDITABLE.includes(S.state) && !S.agentBusy;
    const code = S.cand ? S.cand.code : S.active && BR ? BR.read_file(S.active.path) : BUNDLE?.[`src/scenarios/${S.sc}/orders_service.py`] ?? "";
    const full = $("opsGrid").classList.contains("full");
    const published = S.cand && S.active?.sha === S.cand.sha;
    const version = published ? `em execução ${S.active.version}` : S.cand ? `proposta #${S.cand.sha.slice(0, 8)}` : S.active ? `em execução ${S.active.version}` : "versão inicial";
    const phase = S.cand ? (published ? (S.state === "VERIFIED" ? "A versão publicada foi verificada pelo Monitor." : "A versão publicada está sendo avaliada pelo Monitor.") : "O diff mostra a mudança proposta pelo agente ou pelo revisor.") :
      S.triggered ? `Evento em produção · ${SC[S.sc].title}. Versão em execução: ${S.active.version}.` : S.active ? "Código em execução na loja." : "Código que a loja vai executar ao iniciar.";
    const scroll = followDemoCode ? CM?.getScrollInfo() : null;
    body.innerHTML = `<div class="edbar"><div class="edtab"><span class="pyico">py</span>orders_service.py<span class="faint"> · ${esc(version)}</span></div>
        <span class="edstate ${editable ? "ok" : ""}">${S.cand ? (editable ? "editável" : "somente leitura") : "somente leitura"}</span>
        <button class="btn ghost small" id="bFull">${full ? "Sair da tela cheia" : "Tela cheia"}</button></div>
      ${followDemoCode ? `<p class="small muted demo-code-status" id="demoCodePhase">${esc(phase)}</p>` : ""}
      <div id="cmHost" class="cmhost"></div>
      <div class="edfoot">${editable ? `<button class="btn primary" id="bSave" disabled>Salvar edição</button><button class="btn ghost" id="bUndo" disabled>Desfazer</button><span class="small muted">Ao salvar, a correção volta para os testes.</span>` : ""}</div>
      ${followDemoCode && S.cand?.diff ? `<details open><summary>Mudanças nesta correção</summary><pre class="diff" id="demoCodeDiff">${colorDiff(S.cand.diff)}</pre></details>` : ""}`;
    $("bFull").onclick = () => { $("opsGrid").classList.toggle("full"); CM = null; renderInsp(); };
    if (window.CodeMirror) {
      CM = CodeMirror($("cmHost"), { value: code, mode: "python", theme: "aegis", lineNumbers: true, lineWrapping: true, readOnly: !editable,
        indentUnit: 4, tabSize: 4, indentWithTabs: false, viewportMargin: Infinity,
        extraKeys: { Tab: (cm) => cm.replaceSelection("    "), "Ctrl-S": () => $("bSave") && !$("bSave").disabled && saveEdit() } });
      if (followDemoCode) {
        const lines = demoChangeLines(S.cand?.diff || "");
        lines.forEach((line) => CM.addLineClass(line, "background", "cm-line-change"));
        if (lines.length && seenDemoPatch !== S.cand.sha) {
          seenDemoPatch = S.cand.sha;
          CM.scrollIntoView({ line: lines[0], ch: 0 }, 70);
        } else if (scroll) CM.scrollTo(scroll.left, scroll.top);
      }
    } else {
      $("cmHost").innerHTML = `<textarea class="code" id="codeEdit" spellcheck="false" ${editable ? "" : "readonly"}>${esc(code)}</textarea>`;
    }
    if (editable) {
      const sv = $("bSave"), un = $("bUndo");
      const sync = () => { sv.disabled = un.disabled = editorValue() === S.cand.code; };
      if (CM) CM.on("change", sync); else $("codeEdit").oninput = sync;
      sv.onclick = saveEdit; un.onclick = () => { if (CM) CM.setValue(S.cand.code); else $("codeEdit").value = S.cand.code; sync(); };
    }
  } else {
    const i = S.incident;
    if (!i) { body.innerHTML = `<div class="empty">Nenhum alerta aberto.</div>`; return; }
    body.innerHTML = `<div class="kicker">${esc(i.id)}</div>
      <p class="small muted">O alerta do Isolation Forest reúne a telemetria, a referência normal e exemplos dos logs para orientar o agente de debug.</p>
      <table class="kv" style="margin-top:8px">
      <tr><td>Serviço</td><td>${esc(i.service)}</td></tr><tr><td>Versão no ar</td><td>${esc(i.version)} (sem deploy no período)</td></tr>
      <tr><td>Nível de anomalia</td><td>${nf(i.anomaly_score, 3)} &gt; limite ${nf(i.threshold, 3)}</td></tr>
      <tr><td>HTTP observado</td><td>${i.http_status_observed.join(", ")}</td></tr>
      ${M.features.map((k) => `<tr><td>${k}</td><td>${nf(i.features[k], 2)} <span class="faint">(normal ${nf(i.baseline_features[k], 2)})</span></td></tr>`).join("")}
      <tr><td>Erros nos logs</td><td>${i.error_messages.length ? i.error_messages.map((m) => `<code>${esc(m)}</code>`).join("<br>") : "nenhum"}</td></tr></table>
      <div class="kicker" style="margin-top:14px">Logs de exemplo</div><pre class="diff">${esc(i.sample_logs.map((l) => JSON.stringify(l)).join("\n"))}</pre>`;
  }
}
function renderPrompt() {
  const can = !S.agentBusy && S.cand && EDITABLE.includes(S.state);
  $("askInput").disabled = $("askBtn").disabled = !can;
  $("askInput").placeholder = can ? "Peça uma mudança ao agente" : "Disponível depois da correção";
  const rec = AGENT_RUNS?.[S.sc]?.refined;
  $("chips").innerHTML = LIVE && rec?.request ?`<span class="tiny muted" style="align-self:center">Sugestão:</span><button class="chip" id="chip0" ${can && !(S.refinedUsed && !LIVE) ? "" : "disabled"}>${esc(rec.request)}</button>` : "";
  if ($("chip0")) $("chip0").onclick = () => askAgent(rec.request);
}
function render() {
  if (!S) return;
  renderStages(); renderNeed(); renderInsp(); renderPrompt();
  document.querySelectorAll("#scen button").forEach((b) => { b.classList.toggle("on", b.dataset.sc === S.sc); b.disabled = S.agentBusy; });
}
function setChart() {
  const pts = S.pts;
  chart.data.labels = pts.map((p) => clock(p.w));
  chart.data.datasets = [
    { label: "nível de anomalia", data: pts.map((p) => p.s), borderColor: "#ece5d8", borderWidth: 1.5, tension: .3, pointRadius: 3.5, pointBorderWidth: 0, pointBackgroundColor: pts.map((p) => (isAnom(p.s) ? "#ef6363" : "#4ecb8d")) },
    { label: "limite", data: pts.map(() => M.threshold), borderColor: "#ff9b4a", borderDash: [5, 5], borderWidth: 1, pointRadius: 0 },
  ];
  chart.$pts = pts; chart.update();
}
function makeChart(canvas, legend = false) {
  return new Chart(canvas, { type: "line", data: { labels: [], datasets: [] },
    options: { maintainAspectRatio: false, animation: false, interaction: { mode: "index", intersect: false },
      plugins: { legend: { display: legend, labels: { color: "#a59b8e", boxWidth: 10 } },
        tooltip: { callbacks: { afterBody: (it) => { const p = it[0]?.chart.$pts?.[it[0].dataIndex]; return p ? [`consultas/acesso: ${nf(p.f.db_queries_mean)}`, `tempo: ${nf(p.f.latency_mean_ms)} ms`, `erros: ${pct(p.f.error_rate)}`] : []; } } } },
      scales: { x: { ticks: { color: "#72695f", maxTicksLimit: 8, maxRotation: 0 }, grid: { display: false } },
        y: { suggestedMin: .35, suggestedMax: .75, ticks: { color: "#72695f", maxTicksLimit: 4 }, grid: { color: "#211c1a" } } } } });
}
function selectScenario(sc) {
  if (S?.timer) clearInterval(S.timer);
  S = fresh(sc); seenDemoPatch = null; itab = followDemoCode ? "code" : "diag"; intro(); setChart();
  for (const id of ["hLat", "hQ", "hErr", "hVer"]) { $(id).textContent = "·"; $(id).className = ""; }
  $("opsTitle").textContent = `orders-api · ${SC[sc].title.toLowerCase()}`;
  render();
}

// ---------------- logs page ----------------
const PICK = { latency: ["latency_ms", "latency", "duration_ms", "response_time_ms", "elapsed_ms"], status: ["status", "status_code", "http_status"], db: ["db_queries", "queries", "db_query_count", "query_count"] };
const pick = (o, ks) => { for (const k of ks) if (o[k] !== undefined && o[k] !== "") return o[k]; };
function parseLogs(text) {
  const t = text.trim(); if (!t) return [];
  if (t.startsWith("[")) return JSON.parse(t);
  if (t.startsWith("{")) return t.split(/\r?\n/).filter((l) => l.trim()).map((l, i) => { try { return JSON.parse(l); } catch { throw new Error(`a linha ${i + 1} não é um JSON válido`); } });
  const lines = t.split(/\r?\n/).filter((l) => l.trim()), sep = lines[0].includes(";") ? ";" : ",", head = lines[0].split(sep).map((h) => h.trim().replace(/^"|"$/g, ""));
  return lines.slice(1).map((l) => { const c = l.split(sep), o = {}; head.forEach((h, i) => (o[h] = (c[i] ?? "").trim().replace(/^"|"$/g, ""))); return o; });
}
const percentile = (arr, p) => { const a = [...arr].sort((x, y) => x - y), i = (a.length - 1) * p / 100, lo = Math.floor(i), hi = Math.ceil(i); return a[lo] + (a[hi] - a[lo]) * (i - lo); };
let logChart;
function analyzeLogs(text) {
  $("logResult").hidden = true;
  const msg = $("logMsg"); msg.className = "small"; msg.textContent = "";
  let recs; try { recs = parseLogs(text); } catch (e) { msg.className = "small bad"; msg.textContent = "Não consegui ler os logs: " + e.message; return; }
  const rows = [], errs = new Map();
  for (const r of recs) {
    if (!r || typeof r !== "object") continue;
    const lat = parseFloat(pick(r, PICK.latency)), db = parseFloat(pick(r, PICK.db)), st = pick(r, PICK.status) ?? 200;
    if (isFinite(lat) && isFinite(db)) rows.push({ lat, db, st: parseInt(st, 10), w: r.window, ts: r.ts ?? r.timestamp ?? r.time });
    if (r.error) errs.set(r.error, (errs.get(r.error) || 0) + 1);
  }
  if (!rows.length) { msg.className = "small bad"; msg.textContent = "Os registros precisam ter os campos latency_ms e db_queries com números."; return; }
  const mode = rows.every((r) => r.ts && !isNaN(Date.parse(r.ts))) ? "ts" : rows.every((r) => r.w !== undefined && r.w !== "") ? "window" : "chunk";
  const groups = new Map();
  rows.forEach((r, i) => {
    let key, label;
    if (mode === "ts") { const b = Math.floor(Date.parse(r.ts) / 10000) * 10000; key = b; label = new Date(b).toISOString().slice(11, 19); }
    else if (mode === "window") { key = r.w; label = "intervalo " + r.w; } else { key = Math.floor(i / 30); label = `acessos ${key * 30 + 1} a ${key * 30 + 30}`; }
    if (!groups.has(key)) groups.set(key, { label, rows: [] }); groups.get(key).rows.push(r);
  });
  const wins = [...groups.values()].filter((g) => g.rows.length >= 5).map((g) => {
    const lat = g.rows.map((r) => r.lat);
    const f = { latency_mean_ms: lat.reduce((a, b) => a + b, 0) / lat.length, latency_p95_ms: percentile(lat, 95), error_rate: g.rows.filter((r) => r.st >= 500).length / g.rows.length,
      db_queries_mean: g.rows.reduce((a, r) => a + r.db, 0) / g.rows.length, request_count: g.rows.length };
    return { label: g.label, f, s: score(f) };
  });
  if (!wins.length) { msg.className = "small bad"; msg.textContent = "Poucos registros: cada intervalo precisa de pelo menos 5 acessos."; return; }
  const nA = wins.filter((w) => isAnom(w.s)).length, first = wins.find((w) => isAnom(w.s));
  $("logResult").hidden = false;
  $("logHeadline").innerHTML = nA ? `<span class="bad">${nA} de ${wins.length} intervalos fora do normal</span>${first ? `, a partir de ${esc(first.label)}` : ""}` : `<span class="ok">Nenhum intervalo fora do normal</span>`;
  const grouping = mode === "chunk" ? "grupos de até 30 acessos" : mode === "ts" ? "intervalos de 10 s" : "os intervalos informados nos logs";
  $("logSub").textContent = `${rows.length} acessos agrupados em ${grouping}. O Isolation Forest avalia cada grupo. A linha tracejada indica o limite ${nf(M.threshold, 4)}. Pontos vermelhos estão acima dele.`;
  logChart.data.labels = wins.map((w) => w.label);
  logChart.data.datasets = [{ label: "nível de anomalia", data: wins.map((w) => w.s), borderColor: "#ece5d8", borderWidth: 1.5, tension: .3, pointRadius: 4, pointBackgroundColor: wins.map((w) => (isAnom(w.s) ? "#ef6363" : "#4ecb8d")) },
    { label: "limite", data: wins.map(() => M.threshold), borderColor: "#ff9b4a", borderDash: [5, 5], borderWidth: 1, pointRadius: 0 }];
  logChart.$pts = wins; logChart.update();
  $("logErrors").innerHTML = errs.size ? `<div class="box badb">Erros nos logs:<br>${[...errs].map(([m, n]) => `<code>${esc(m)}</code> <span class="faint">× ${n}</span>`).join("<br>")}</div>` : "";
  $("logTable").innerHTML = `<tr><th>intervalo</th><th>acessos</th><th>tempo médio</th><th>consultas</th><th>erros</th><th>nível</th><th></th></tr>` +
    wins.map((w) => `<tr><td>${esc(w.label)}</td><td class="n">${w.f.request_count}</td><td class="n">${nf(w.f.latency_mean_ms)} ms</td><td class="n">${nf(w.f.db_queries_mean)}</td><td class="n">${pct(w.f.error_rate)}</td><td class="n">${nf(w.s, 3)}</td><td class="${isAnom(w.s) ? "bad" : "ok"}">${isAnom(w.s) ? "anormal" : "normal"}</td></tr>`).join("");
}

// ---------------- model page ----------------
// Home: the exact specification of the models in use, read from the shipped artifacts.
function fillSpec(studio) {
  const P = M.params, T = MET.test, S = MET.splits;
  const feats = { latency_mean_ms: "tempo médio", latency_p95_ms: "tempo p95", error_rate: "taxa de erros", db_queries_mean: "consultas ao banco por acesso", request_count: "nº de acessos" };
  const row = (k, v) => `<tr><td>${k}</td><td>${v}</td></tr>`;
  $("specMlName").textContent = `Isolation Forest · ${M.version}`;
  $("specMl").innerHTML = [
    row("Algoritmo", `${M.algorithm} (scikit-learn ${esc(M.sklearn_version)}), não supervisionado`),
    row("Hiperparâmetros", `n_estimators ${P.n_estimators} · max_samples ${P.max_samples} · max_features ${P.max_features} · bootstrap ${P.bootstrap ? "sim" : "não"} · contamination ${P.contamination} · random_state ${P.random_state}`),
    row("Entrada", `${M.features.length} métricas por janela de 10 s: ${M.features.map((f) => feats[f] || f).join(", ")}`),
    row("Treino", `${S.train.n_normal.toLocaleString("pt-BR")} janelas normais (dados sintéticos, seed ${S.train.seed})`),
    row("Limite", `${nf(M.threshold, 4)} = quantil 0,98 de ${S.calibration.n_normal} janelas normais de calibração`),
    row("Saída", "nível de anomalia = −score_samples (não é probabilidade)"),
    row("Teste", `${S.test.n} janelas novas: F1 ${nf(T.f1, 3)} · recall ${pct(T.recall, 1)} · alarmes falsos ${pct(T.false_positive_rate, 1)}`),
    row("Alerta", "2 janelas anormais seguidas abrem o incidente"),
    row("Execução", "árvores exportadas em JSON (sem pickle); no navegador a inferência roda em JavaScript, com paridade ao Python"),
  ].join("");
  if (LIVE) {
    $("specAgentName").textContent = "Claude Code CLI · ao vivo";
    $("specAgent").rows[0].cells[1].innerHTML = `<code>${esc(studio.model)}</code>, fixado com <code>--model</code> em todas as chamadas`;
    $("specAgent").rows[1].cells[0].textContent = "Agora";
    $("specAgent").rows[1].cells[1].textContent = "o Estúdio local está conectado: propostas e pedidos vão ao Claude Code desta máquina";
  }
}
function fillModel() {
  const T = MET.test, B = MET.baseline_latency_p95_rule;
  $("kAcc").textContent = pct(T.accuracy, 1); $("kRec").textContent = pct(T.recall, 1); $("kFp").textContent = pct(T.false_positive_rate, 1); $("kBase").textContent = pct(B.recall, 1);
  const rows = [["Acurácia", "accuracy"], ["Precisão", "precision"], ["Recall (detecção)", "recall"], ["F1", "f1"], ["Taxa de alarmes falsos", "false_positive_rate"], ["ROC-AUC", "roc_auc"], ["PR-AUC", "pr_auc"]];
  $("mtable").innerHTML = `<tr><th></th><th>Isolation Forest</th><th>Regra simples</th></tr>` + rows.map(([n, k]) => `<tr><td>${n}</td><td class="n">${T[k] !== undefined ? nf(T[k], 3) : ""}</td><td class="n">${B[k] !== undefined ? nf(B[k], 3) : ""}</td></tr>`).join("") +
    `<tr><td>Matriz (VN, FP, FN, VP)</td><td class="n">${Object.values(T.confusion_matrix).join(", ")}</td><td class="n">${Object.values(B.confusion_matrix).join(", ")}</td></tr>`;
  const tn = { n_plus_one: "Consultas em excesso (N+1)", slow_dependency: "Dependência lenta", error_burst: "Rajada de erros", mixed: "Problemas combinados" };
  $("ptype").innerHTML = `<tr><th>Tipo de problema no teste</th><th>quantidade</th><th>detectados</th></tr>` + Object.entries(MET.test_recall_by_anomaly_type).map(([k, v]) => `<tr><td>${tn[k] || k}</td><td class="n">${v.n}</td><td class="n">${pct(v.recall, 1)}</td></tr>`).join("");
  $("params").innerHTML = Object.entries(M.params).map(([k, v]) => `<tr><td>${k}</td><td class="n">${v}</td></tr>`).join("") + `<tr><td>limite de alerta</td><td class="n">${nf(M.threshold, 4)}</td></tr><tr><td>scikit-learn</td><td class="n">${M.sklearn_version}</td></tr>`;
  const mids = HIST.bins.slice(0, -1).map((b, i) => nf((b + HIST.bins[i + 1]) / 2, 2));
  new Chart($("cHist"), { type: "bar", data: { labels: mids, datasets: [{ label: "períodos normais", data: HIST.normal, backgroundColor: "#4ecb8d" }, { label: "períodos com problema", data: HIST.anomalous, backgroundColor: "#ef6363" }] },
    options: { maintainAspectRatio: false, plugins: { legend: { labels: { color: "#a59b8e", boxWidth: 10 } } },
      scales: { x: { stacked: true, ticks: { color: "#72695f", maxTicksLimit: 8 }, grid: { display: false }, title: { display: true, text: `nível de anomalia (limite ${nf(M.threshold, 2)})`, color: "#72695f" } }, y: { stacked: true, ticks: { color: "#72695f" }, grid: { color: "#211c1a" } } } } });
  const rq = $("rq"), rl = $("rl"), re = $("re");
  const upd = () => {
    const q = +rq.value, l = +rl.value, e = +re.value;
    $("lq").textContent = q; $("ll").textContent = nf(l) + " ms"; $("le").textContent = pct(e);
    const s = score({ latency_mean_ms: l, latency_p95_ms: l + 3.5, error_rate: e, db_queries_mean: q, request_count: 30 }), a = isAnom(s);
    $("tryOut").innerHTML = `<div class="box ${a ? "badb" : "okb"}"><b>${a ? "Anormal" : "Normal"}</b>. Nível ${nf(s, 3)} (limite ${nf(M.threshold, 3)}).</div>`;
  };
  rq.oninput = () => { rl.value = (6.6 + .8 * +rq.value).toFixed(1); upd(); }; rl.oninput = upd; re.oninput = upd; upd();
}
async function parity() {
  const P = await (await fetch("parity_samples.json")).json();
  let maxd = 0, agree = 0;
  for (const p of P) { const s = score(p.x); maxd = Math.max(maxd, Math.abs(s - p.py_score)); agree += isAnom(s) === isAnom(p.py_score); }
  $("parity").textContent = `Treinado em Python, recalculado aqui em JavaScript: ${agree}/${P.length} classificações iguais (diferença máxima ${maxd.toExponential(1)}).`;
}


// ---------------- floating panels (detach / dock, like ATLAS) ----------------
let ZTOP = 60;
function setDetachBtn(el, floating) {
  const b = el.querySelector(":scope .detach");
  if (b) {
    b.title = floating ? "Encaixar de volta" : "Destacar como janela";
    b.setAttribute("aria-label", b.title);
    b.innerHTML = `<svg class="i" aria-hidden="true"><use href="#${floating ? "i-dock" : "i-popout"}"/></svg>`;
  }
}
function afterMove(el) {
  setTimeout(() => {
    el.querySelectorAll(".CodeMirror").forEach((editor) => editor.CodeMirror.refresh());
    el.querySelectorAll(".term").forEach((t) => (t.scrollTop = t.scrollHeight));
  }, 60);
}
function undock(el, label) {
  const r = el.getBoundingClientRect();
  const slot = document.createElement(el.tagName.toLowerCase());
  slot.className = el.className + " dockslot";
  if (el.dataset.column) { slot.dataset.column = el.dataset.column; slot.dataset.place = el.dataset.place; }
  slot.innerHTML = `<div class="slotmsg"><span>${esc(label)} está numa janela</span><button class="btn small">Encaixar</button></div>`;
  slot.querySelector("button").onclick = () => dock(el);
  el._slot = slot; el._style = el.getAttribute("style") || "";
  el.parentNode.insertBefore(slot, el);
  document.body.appendChild(el);
  el.classList.add("floating");
  const w = Math.round(Math.min(innerWidth - 24, Math.max(460, Math.min(r.width + 120, 900))));
  const h = Math.round(Math.min(innerHeight - 68, Math.max(320, Math.min(r.height, 640))));
  el.style.left = Math.max(12, Math.min(r.left + 30, innerWidth - w - 12)) + "px";
  el.style.top = Math.max(56, Math.min(r.top + 24, innerHeight - h - 12)) + "px";
  el.style.width = w + "px"; el.style.height = h + "px"; el.style.zIndex = ++ZTOP;
  setDetachBtn(el, true); afterMove(el);
}
function dock(el) {
  if (!el._slot) return;
  el.classList.remove("floating");
  el.setAttribute("style", el._style);
  el._slot.replaceWith(el); el._slot = null;
  setDetachBtn(el, false); afterMove(el);
}
function makeDetachable(el, handle, label) {
  const b = document.createElement("button");
  b.className = "detach"; b.type = "button";
  handle.appendChild(b); setDetachBtn(el, false);
  b.onclick = (e) => { e.stopPropagation(); el.classList.contains("floating") ? dock(el) : undock(el, label); };
  el.addEventListener("pointerdown", () => { if (el.classList.contains("floating")) el.style.zIndex = ++ZTOP; });
  handle.addEventListener("pointerdown", (e) => {
    if (!el.classList.contains("floating") || e.target.closest("button,input,a,textarea")) return;
    const sx = e.clientX, sy = e.clientY, ox = el.offsetLeft, oy = el.offsetTop;
    handle.setPointerCapture(e.pointerId);
    const move = (ev) => {
      el.style.left = Math.max(-el.offsetWidth + 80, Math.min(innerWidth - 80, ox + ev.clientX - sx)) + "px";
      el.style.top = Math.max(48, Math.min(innerHeight - 40, oy + ev.clientY - sy)) + "px";
    };
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("lostpointercapture", up);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("lostpointercapture", up);
  });
  let width = 0, height = 0;
  new ResizeObserver(() => {
    if (!el.classList.contains("floating") || (width === el.clientWidth && height === el.clientHeight)) return;
    width = el.clientWidth; height = el.clientHeight;
    el.querySelectorAll(".CodeMirror").forEach((editor) => editor.CodeMirror.refresh());
  }).observe(el);
}
function setupFloating(root = $("opsGrid")) {
  const labels = ["O agente", "O monitor", "Os testes", "O deploy"];
  root.querySelectorAll(".grid > .pane").forEach((panel, i) => makeDetachable(panel, panel.querySelector(".ph"), labels[i]));
  const inspector = root.querySelector(".insp");
  makeDetachable(inspector, inspector.querySelector(".tabs"), "O editor");
}


// ---------------- resizable sections (dividers you can drag; sizes remembered) ----------------
function setupResizers(ops = $("opsGrid"), key = "aegis.layout", afterResize = () => { CM?.refresh(); chart?.resize(); }) {
  const grid = ops.querySelector(".grid"), side = ops.querySelector(".side"),
    center = ops.querySelector(".center"), insp = ops.querySelector(".insp"), strip = ops.querySelector(".strip");
  const [agent, monitor, tests] = grid.querySelectorAll(".pane");
  let L = {}; try { L = JSON.parse(localStorage.getItem(key) || "{}"); } catch { L = {}; }
  const save = () => { try { localStorage.setItem(key, JSON.stringify(L)); } catch { /* private mode */ } };
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const columns = { side, center, insp };
  const positions = ["left", "middle", "right"];
  const original = Object.keys(columns);
  let order = Array.isArray(L.columns) && L.columns.length === 3 && new Set(L.columns).size === 3 &&
    L.columns.every((name) => Object.hasOwn(columns, name)) ? L.columns : original;
  function reorder() {
    order.forEach((name, i) => {
      const el = columns[name], slot = el._slot || el;
      el.dataset.place = slot.dataset.place = positions[i];
      ops.appendChild(slot);
    });
    ops.dataset.inspector = insp.dataset.place;
    afterResize();
  }
  function dragColumn(event, name, header) {
    if (event.button !== 0 || !event.isPrimary) return;
    const source = columns[name];
    if (source.classList.contains("floating") || source._slot) return;
    const start = order.indexOf(name);
    const panels = order.map((key) => columns[key]._slot || columns[key]);
    const rects = panels.map((panel) => panel.getBoundingClientRect());
    const desktop = rects.every((rect) => Math.abs(rect.top - rects[start].top) < 5);
    const x = event.clientX, y = event.clientY;
    let target = start, active = false;
    function onMove(ev) {
      if (ev.pointerId !== event.pointerId) return;
      const dx = ev.clientX - x, dy = ev.clientY - y;
      if (!active && Math.hypot(dx, dy) < 7) return;
      if (!active) {
        active = true;
        header.setPointerCapture(ev.pointerId);
        ops.classList.add("moving-columns");
        source.classList.add("dragging-column");
      }
      ev.preventDefault();
      const at = desktop ? ev.clientX : ev.clientY;
      const dist = (rect) => {
        const lo = desktop ? rect.left : rect.top, hi = desktop ? rect.right : rect.bottom;
        return at < lo ? lo - at : at > hi ? at - hi : 0;
      };
      target = rects.reduce((best, rect, i) => dist(rect) < dist(rects[best]) ? i : best, start);
      panels.forEach((panel, i) => {
        panel.style.order = i === start ? target : i === target ? start : i;
        panel.classList.toggle("column-preview", i === target && target !== start);
      });
      source.style.transform = "";
      const base = source.getBoundingClientRect();
      source.style.transform = `translate3d(${dx + rects[start].left - base.left}px,${dy + rects[start].top - base.top}px,0)`;
    }
    function finish(ev) {
      if (ev.pointerId !== event.pointerId) return;
      document.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerup", finish);
      document.removeEventListener("pointercancel", finish);
      if (!active) return;
      panels.forEach((panel) => { panel.style.order = ""; panel.classList.remove("column-preview"); });
      source.style.transform = "";
      source.classList.remove("dragging-column");
      ops.classList.remove("moving-columns");
      ops.addEventListener("click", (click) => { click.preventDefault(); click.stopImmediatePropagation(); }, { capture: true, once: true, signal: AbortSignal.timeout(40) });
      if (ev.type === "pointerup") moveColumn(name, target);
    }
    document.addEventListener("pointermove", onMove, { passive: false });
    document.addEventListener("pointerup", finish);
    document.addEventListener("pointercancel", finish);
  }
  function moveColumn(name, destination) {
    const from = order.indexOf(name);
    if (from === destination) return;
    order = [...order];
    [order[from], order[destination]] = [order[destination], order[from]];
    L.columns = order;
    save();
    reorder();
  }
  const apply = () => {
    if (L.c1) ops.style.setProperty("--c1", L.c1 + "px");
    if (L.c3) ops.style.setProperty("--c3", L.c3 + "px");
    if (L.c3e) ops.style.setProperty("--c3e", L.c3e + "px");
    if (L.strip) ops.style.setProperty("--strip", L.strip + "px");
    if (L.gl) ops.style.setProperty("--gl", L.gl + "px");
    (L.rows || [1, 1, 1]).forEach((w, i) => ops.style.setProperty(`--r${i + 1}`, w + "fr"));
  };
  const handle = (parent, axis, begin, move, extraClass = "") => {
    const el = document.createElement("div");
    el.className = `rz ${axis} ${extraClass}`; el.title = "Arraste para redimensionar";
    parent.appendChild(el);
    el.addEventListener("pointerdown", (e) => {
      e.preventDefault(); el.setPointerCapture(e.pointerId);
      const start = axis === "x" ? e.clientX : e.clientY, base = begin();
      el.classList.add("on"); document.body.classList.add("resizing"); document.body.style.cursor = axis === "x" ? "col-resize" : "row-resize";
      const mv = (ev) => { move((axis === "x" ? ev.clientX : ev.clientY) - start, base); apply(); };
      const up = () => {
        el.removeEventListener("pointermove", mv); el.removeEventListener("pointerup", up);
        el.classList.remove("on"); document.body.classList.remove("resizing"); document.body.style.cursor = "";
        save(); afterResize();
      };
      el.addEventListener("pointermove", mv); el.addEventListener("pointerup", up);
    });
    el.addEventListener("dblclick", () => { L = { columns: order }; save(); ops.removeAttribute("style"); afterResize(); });
  };
  const columnHeaders = { side: ".kicker", center: ".toolbar", insp: ".tabs" };
  for (const [name, el] of Object.entries(columns)) {
    el.dataset.column = name;
    const header = el.querySelector(columnHeaders[name]);
    header.classList.add("column-header");
    header.title = "Arraste o topo para trocar a posição. No teclado, use Alt + setas.";
    header.tabIndex = 0;
    header.addEventListener("pointerdown", (ev) => {
      if (!ev.target.closest(".detach,input,a")) dragColumn(ev, name, header);
    });
    header.addEventListener("keydown", (ev) => {
      if (ev.target !== header || !ev.altKey || !["ArrowLeft", "ArrowRight"].includes(ev.key)) return;
      ev.preventDefault();
      const direction = ev.key === "ArrowLeft" ? -1 : 1;
      moveColumn(name, clamp(order.indexOf(name) + direction, 0, order.length - 1));
      header.focus();
    });
    handle(el, "x", () => el.offsetWidth, (delta, width) => {
      if (el.dataset.place === "left") L.c1 = clamp(width + delta, 200, innerWidth * 0.6);
      if (el.dataset.place === "right") {
        const codeAtRight = ops.dataset.inspector === "right" && ops.classList.contains("code-open");
        L[codeAtRight ? "c3e" : "c3"] = clamp(width - delta, 250, innerWidth * 0.65);
      }
    }, "column-rz");
  }
  handle(strip, "y", () => strip.offsetHeight, (d, hgt) => { L.strip = clamp(hgt + d, 70, 460); });
  handle(agent, "x", () => agent.offsetWidth, (d, w) => { L.gl = clamp(w + d, 260, grid.offsetWidth - 240); });
  const rowDrag = (i) => () => ({ h: [...grid.children].filter((c) => !c.classList.contains("main")).map((c) => c.offsetHeight), w: (L.rows || [1, 1, 1]).slice() });
  const rowMove = (i) => (d, b) => {
    const tot = b.h[i] + b.h[i + 1], a = clamp(b.h[i] + d, 80, tot - 80), sumW = b.w[i] + b.w[i + 1];
    const w = b.w.slice(); w[i] = +(sumW * a / tot).toFixed(3); w[i + 1] = +(sumW - w[i]).toFixed(3); L.rows = w;
  };
  handle(monitor, "y", rowDrag(0), rowMove(0));
  handle(tests, "y", rowDrag(1), rowMove(1));
  apply();
  reorder();
}

// ---------------- navigation & init ----------------
function go(p) {
  document.querySelectorAll("#nav button").forEach((b) => b.classList.toggle("on", b.dataset.p === p));
  document.querySelectorAll(".page").forEach((s) => s.classList.toggle("on", s.id === p));
  window.scrollTo(0, 0);
  if (p === "lab" && BUNDLE) setTimeout(() => window.labShow?.(), 0);
  if (p === "ops") window.syncProjectOperation?.();
}
window.go = go;
(async function init() {
  const get = async (f) => (await fetch(f)).json();
  [M, MET, HIST, BUNDLE, AGENT_RUNS] = await Promise.all(["model.json", "metrics.json", "score_hist.json", "py_bundle.json", "agent_runs.json"].map(get));
  let studio = null;
  try { const r = await fetch("api/ping", { cache: "no-store" }); if (r.ok) { studio = await r.json(); LIVE = !!studio.agent; } } catch { /* public Space: no studio */ }
  $("modeLabel").textContent = LIVE ? `AGENTE AO VIVO · ${studio.model}` : "AGENTE GRAVADO";
  $("modeLabel").title = LIVE ? `Claude Code CLI com o modelo ${studio.model}` : "Respostas gravadas de execuções reais do Claude Code CLI";
  fillSpec(studio);
  document.querySelectorAll("#nav button").forEach((b) => (b.onclick = () => go(b.dataset.p)));
  document.querySelectorAll("#scen button").forEach((b) => (b.onclick = () => selectScenario(b.dataset.sc)));
  document.querySelectorAll("#itabs button").forEach((b) => (b.onclick = () => {
    itab = b.dataset.it;
    if (itab !== "code") followDemoCode = false;
    renderInsp();
  }));
  $("bDemoCode").onclick = () => {
    followDemoCode = !followDemoCode;
    itab = followDemoCode ? "code" : "diag";
    renderInsp();
  };
  $("bReset").onclick = () => selectScenario(S.sc);
  $("need").onclick = (e) => { const b = e.target.closest("button[data-a]"); if (b && !b.disabled) { b.disabled = true; NEED_ACTS[+b.dataset.a]?.(); } };
  $("askForm").onsubmit = (e) => { e.preventDefault(); const v = $("askInput").value; $("askInput").value = ""; askAgent(v); };
  chart = makeChart($("cLive")); logChart = makeChart($("cLogs"));
  setupFloating();
  setupResizers();
  selectScenario("growth");
  document.querySelectorAll("[data-ex]").forEach((b) => (b.onclick = async () => { const t = await (await fetch(`logs_${b.dataset.ex}.jsonl`)).text(); $("logText").value = t; analyzeLogs(t); }));
  $("bFromLive").onclick = () => { if (!S.logs.length) { $("logMsg").className = "small warn"; $("logMsg").textContent = "Ligue o sistema na sala de operação primeiro."; return; } const t = S.logs.map((l) => JSON.stringify(l)).join("\n"); $("logText").value = t; analyzeLogs(t); };
  $("logFile").onchange = async (e) => { const f = e.target.files[0]; if (f) { const t = await f.text(); $("logText").value = t; analyzeLogs(t); } };
  $("bAnalyze").onclick = () => analyzeLogs($("logText").value);
  fillModel(); parity();
  initPython();
})();
