// The same workspace serves the Studio and the hosted Static Space.
(() => {
  let connection = null, state = null, view = "demo", opened = null, chart = null, proposal = null;
  let pending = false, refreshing = false;
  let inspectorTab = "diag", pyEditor = null, projectEditor = null, pyFile = "app.py";
  let pyValidated = null, pyApproved = null, pyDeploy = "";
  const work = cloneOperation();
  const inspectorBody = work.el("ibody");
  const realBuckets = [], pyBuckets = [];
  const pyNeed = bucket(work.el("need"), pyBuckets);
  const pyStress = bucket(work.el("need"), []);
  const realNeed = bucket(work.el("need"), realBuckets, $("realUnpaired"), $("realOpsGrid"));
  const pyMon = bucket(work.el("tMon"), pyBuckets);
  bucket(work.el("tMon"), realBuckets, $("realModel"), $("realMetrics"));
  const pyAgent = bucket(work.el("tAgent"), pyBuckets);
  const realAgent = bucket(work.el("tAgent"), realBuckets, $("realDiff"), $("realUseProposal"));
  const pyTests = bucket(work.el("tTest"), pyBuckets);
  bucket(work.el("tTest"), realBuckets, $("realTests"));
  const pyDeployTerm = bucket(work.el("tDep"), pyBuckets);
  const realVerification = document.createElement("p");
  realVerification.className = "small";
  bucket(work.el("tDep"), realBuckets, realVerification, $("realProcess"));
  const realCodeBox = bucket(inspectorBody, [], $("realFiles").closest("label"), $("realCode"));
  realCodeBox.classList.add("project-editor");
  const pyCodeBox = bucket(inspectorBody, []);
  pyCodeBox.classList.add("project-editor");
  const pyFiles = document.createElement("select"), pyHost = document.createElement("div");
  pyFiles.setAttribute("aria-label", "Arquivo Python");
  const pyLabel = document.createElement("label");
  pyLabel.className = "real-field";
  pyLabel.append("Arquivo do projeto", pyFiles);
  pyCodeBox.append(pyLabel, pyHost);
  const realIncidentBox = bucket(inspectorBody, [], $("realIncident"), $("realIncidentDetails"));
  const pyIncidentBox = bucket(inspectorBody, []);
  const diagnostic = bucket(inspectorBody, []);
  const actionButtons = [...$("opsReal").querySelectorAll("[data-real-action]"), ...work.root.querySelectorAll("[data-real-action]")];
  const revision = $("realRevision");
  const chartBox = $("realChartBox");
  const realActions = document.createElement("div");
  realActions.className = "acts";
  const guide = document.createElement("div");
  guide.className = "why";
  $("realOpsGrid").replaceChildren(guide, $("realSource"), $("realFeedback"), realActions);
  const codeActions = document.createElement("div");
  codeActions.className = "acts";
  realCodeBox.append(codeActions);
  actionButtons.forEach((button) => {
    const action = button.dataset.realAction;
    const parent = ["save", "diff", "agent", "context"].includes(action) ? codeActions : realActions;
    parent.appendChild(button);
  });
  realNeed.prepend(revision);
  const outline = document.createElement("details");
  outline.className = "ml-context";
  outline.innerHTML = "<summary>Machine Learning na detecção</summary><p>O Isolation Forest separa janelas por cortes nas métricas. Janelas isoladas com poucos cortes têm nível maior. O alerta usa dois intervalos anormais seguidos e abre a revisão do código.</p>";
  work.el("stages").after(outline);
  const strip = work.root.querySelector(".strip");
  strip.querySelector(".chartbox").replaceWith(chartBox);
  $("opsReal").remove();
  const stressSettings = document.createElement("details");
  stressSettings.className = "sim";
  const stressTitle = document.createElement("summary");
  stressTitle.textContent = "Simular estresse";
  const stressActions = document.createElement("div");
  stressActions.className = "acts";
  for (const [label, setting, value] of [
    ["Pico de acessos", "sRate", 200], ["Banco lento", "sSlow", 40],
    ["Falhas no banco", "sLock", 40], ["Dados estranhos", "sBad", 50], ["Tudo normal", null, 0],
  ]) {
    const button = document.createElement("button");
    button.className = "btn small ghost";
    button.textContent = label;
    button.onclick = () => {
      if (setting === null) { $("labCalm").click(); return; }
      $(setting).value = value;
      labStress();
    };
    stressActions.appendChild(button);
  }
  stressSettings.append(stressTitle, stressActions);
  pyStress.appendChild(stressSettings);

  function cloneOperation() {
    const root = $("opsGrid").cloneNode(true);
    root.removeAttribute("style");
    root.removeAttribute("data-inspector");
    root.querySelectorAll(".detach,.rz,.move-column,.dockslot").forEach((el) => el.remove());
    const elements = new Map();
    for (const el of root.querySelectorAll("[id]")) {
      elements.set(el.id, el);
      el.id += "Project";
    }
    const el = (id) => elements.get(id);
    root.id = "projectOpsGrid";
    root.classList.remove("code-open", "full");
    el("bDemoCode").remove();
    for (const id of ["need", "stages", "tMon", "tAgent", "tTest", "tDep", "ibody", "scen"]) el(id).replaceChildren();
    el("bReset").textContent = "Preparar no Laboratório";
    el("bReset").onclick = () => go("lab");
    root.querySelector(".toolbar .kicker").textContent = "Operação · projeto";
    el("pAgent").querySelector(".cli").textContent = "diagnóstico";
    el("pTest").querySelector(".cli").textContent = "testes";
    el("pDep").querySelector(".cli").textContent = "revisão e publicação";
    $("opsProject").appendChild(root);
    setupFloating(root);
    setupResizers(root, "aegis.project.layout", () => { projectEditor?.refresh(); pyEditor?.refresh(); chart?.resize(); });
    return { root, el };
  }

  function bucket(host, collection, ...nodes) {
    const div = document.createElement("div");
    if (host.classList.contains("term")) div.className = "project-terminal";
    if (host.classList.contains("tabbody")) div.className = "project-inspector-panel";
    div.append(...nodes);
    host.appendChild(div);
    collection.push(div);
    return div;
  }

  function openInspector(tab) {
    inspectorTab = tab;
    syncOperation();
  }

  function paintStatuses(status, features, version) {
    for (const [suffix, key] of [["Mon", "monitor"], ["Agent", "agent"], ["Test", "tests"], ["Dep", "deploy"]]) {
      work.el("s" + suffix).textContent = status[key];
      work.el("d" + suffix).className = "dot " + (status[key].startsWith("aguardando") ? "" : "run");
    }
    work.el("hLat").textContent = features ? nf(features.latency_mean_ms) + " ms" : "·";
    work.el("hQ").textContent = features?.db_queries_mean === undefined ? "·" : nf(features.db_queries_mean);
    work.el("hErr").textContent = features ? pct(features.error_rate) : "·";
    work.el("hVer").textContent = version || "·";
    const copy = [
      [status.monitor, status.monitor.includes("ativo")],
      [status.incident ? "incidente aberto" : "sem alerta", status.incident],
      [status.agent, status.incident],
      [status.tests, status.tested],
      [status.approved ? "aprovada" : "aguardando revisão", status.approved],
      [status.deploy, status.published],
      [status.published ? "acompanhe o Monitor" : "aguardando publicação", false],
    ];
    work.el("stages").innerHTML = STAGES.map(([, name], i) =>
      `<li><span class="dot ${copy[i][1] ? "ok" : ""}"></span><div><b>${name}</b><span>${esc(copy[i][0])}</span></div></li>`).join("");
    const canAsk = view === "python" ? status.incident : !!opened && !dirty();
    work.el("askInput").disabled = work.el("askBtn").disabled = pending || !canAsk;
    work.el("askInput").placeholder = canAsk ? "Peça uma mudança ao agente" : "Disponível durante a revisão";
  }

  function loadPythonFile(file) {
    pyFile = file;
    const text = LB.files[file] || "";
    if (!pyEditor && window.CodeMirror) {
      pyEditor = CodeMirror(pyHost, { theme: "aegis", mode: "python", lineNumbers: true, lineWrapping: true,
        indentUnit: 4, extraKeys: { Tab: (cm) => cm.replaceSelection("    ") } });
      pyEditor.on("change", (cm) => {
        if (LB.files[pyFile] === cm.getValue()) return;
        LB.files[pyFile] = cm.getValue();
        if (LB.cm && LB.active === pyFile) LB.cm.setValue(cm.getValue());
        labSave();
        labRender();
      });
    }
    if (pyEditor) {
      pyEditor.setOption("mode", file.endsWith(".py") ? "python" : null);
      if (pyEditor.getValue() !== text) pyEditor.setValue(text);
    }
  }

  function syncPython() {
    work.el("opsTitle").textContent = "Projeto Python no navegador";
    if (!LB.files) {
      diagnostic.textContent = "Preparando o runtime Python do projeto.";
      return;
    }
    const latest = LB.pts.at(-1), problem = LB.blocker;
    const signature = labJSON();
    const changed = labDirty();
    const tested = pyValidated === signature;
    const approved = pyApproved === signature;
    const markers = [...LB.probs.values()];
    const actions = [];
    const push = (label, fn, primary = false) => actions.push({ label, fn, primary });
    let heading = "O projeto está parado.";
    let why = "Inicie o projeto para verificar o código e aprender o padrão normal.";
    if (LB.phase === "off") {
      if (problem) { heading = problem.error; why = "Abra Incidente para ver o erro. Corrija e tente novamente."; }
      if (LB.LR) push(problem ? "Tentar iniciar novamente" : "Rodar projeto", () => {
        pyApproved = pyValidated = null; labStart();
        if (LB.blocker) openInspector("inc");
      }, true);
    } else {
      heading = LB.phase === "learning" ? "Aprendendo o padrão normal." : LB.incident ? "O monitor abriu um incidente." : "Monitorando o projeto.";
      why = LB.phase === "learning" ? "O Isolation Forest treina com os primeiros intervalos de tráfego." :
        LB.incident ? "Acione o agente ou abra o código. Toda correção passa por testes e aprovação." :
        "Veja as janelas reais do projeto no terminal Monitor.";
      push("Parar projeto", labStop);
    }
    if (problem || LB.incident) push(labHelpLabel(), () => labAgent(problem), actions.length === 0);
    push("Abrir código", () => openInspector("code"));
    if (LB.LR && changed) {
      push("Rodar os testes", () => {
        const tests = labRunTests(false);
        pyValidated = tests.passed ? labJSON() : null;
        pyApproved = null;
        pyDeploy = tests.passed ? (tests.none ? "Sem testes configurados. Revise o código antes de aprovar." : "Testes passaram. Aguardando revisão humana.") : "Os testes barraram a mudança.";
      }, !tested);
      if (tested && !approved) push("Aprovar revisão", () => { pyApproved = labJSON(); pyDeploy = "Código validado e aprovado. Aguardando publicação."; }, true);
      if (approved) push("Publicar a correção", () => {
        labApply();
        pyDeploy = labDirty() ? "A correção não foi publicada. Confira os testes ou o incidente." : "Correção aplicada. O Monitor continua avaliando o projeto.";
        pyApproved = pyValidated = null;
      }, true);
    }
    pyNeed.innerHTML = `<p>${esc(heading)}</p><div class="why">${esc(why)}</div><div class="acts"></div>`;
    for (const { label, fn, primary } of actions) {
      const button = document.createElement("button");
      button.className = "btn " + (primary ? "primary" : "ghost");
      button.textContent = label;
      button.onclick = async () => { button.disabled = true; try { await fn(); } finally { syncOperation(); } };
      pyNeed.lastElementChild.appendChild(button);
    }
    const mon = $("labMon"), wasAtBottom = pyMon.scrollHeight < pyMon.clientHeight || work.el("tMon").scrollTop > 0;
    pyMon.innerHTML = mon.innerHTML;
    if (wasAtBottom) work.el("tMon").scrollTop = work.el("tMon").scrollHeight;
    pyTests.innerHTML = $("labTests").innerHTML;
    pyAgent.textContent = $("labAgent").textContent || (problem || LB.incident ? "Aguardando acionamento." : "Aguardando incidente.");
    if ($("labUseAgent")) {
      const use = document.createElement("button");
      use.className = "btn small";
      use.textContent = "Usar proposta no editor";
      use.onclick = () => { $("labUseAgent").click(); openInspector("code"); };
      pyAgent.appendChild(use);
    }
    pyDeployTerm.textContent = pyDeploy || "Aguardando testes e aprovação humana.";
    diagnostic.textContent = problem || LB.incident ? "Abra Incidente para ver a falha e Código para revisar a correção." :
      "Neste projeto o AEGIS aprende o padrão normal a partir da própria telemetria e abre incidentes quando detecta desvios.";
    pyIncidentBox.replaceChildren();
    if (!markers.length && !LB.incident) pyIncidentBox.textContent = "Nenhum incidente aberto.";
    for (const entry of markers) {
      const [file, line] = labProblemLocation(entry);
      const pane = document.createElement("div"), title = document.createElement("p"), trace = document.createElement("pre");
      title.textContent = entry.error;
      trace.className = "diff real-log";
      trace.textContent = entry.traceback;
      pane.append(title, trace);
      if (file) {
        const jump = document.createElement("button");
        jump.className = "btn small ghost";
        jump.textContent = `Ir para ${file}, linha ${line}`;
        jump.onclick = () => { loadPythonFile(file); openInspector("code"); pyEditor?.setCursor(line - 1); pyEditor?.focus(); };
        pane.appendChild(jump);
      }
      pyIncidentBox.appendChild(pane);
    }
    if (inspectorTab === "code") {
      const names = Object.keys(LB.files).sort();
      const file = Object.hasOwn(LB.files, pyFile) ? pyFile : "app.py";
      if (pyFiles.options.length !== names.length || names.some((name, i) => pyFiles.options[i]?.value !== name)) {
        pyFiles.replaceChildren(...names.map((n) => new Option(n, n)));
      }
      pyFiles.value = file;
      loadPythonFile(file);
    }
    paintStatuses({
      monitor: LB.phase === "watch" ? "Isolation Forest ativo" : LB.phase === "learning" ? "treinando" : "aguardando projeto",
      agent: problem || LB.incident ? "incidente recebido" : "aguardando alerta",
      tests: tested ? "validados" : "aguardando testes",
      deploy: pyDeploy ? "veja a publicação" : "aguardando revisão",
      incident: !!(problem || LB.incident), tested, approved, published: !!pyDeploy && !changed,
    }, latest?.f);
    plot({ threshold: LB.thr, windows: LB.pts.map(({ w, s, a }) => ({ label: String(w), score: s, reasons: a ? ["anormal"] : [] })) });
  }

  pyFiles.onchange = () => loadPythonFile(pyFiles.value);

  function paintInspector() {
    work.el("itabs").querySelectorAll("button[data-it]").forEach((button) => button.classList.toggle("on", button.dataset.it === inspectorTab));
    work.root.classList.toggle("code-open", inspectorTab === "code");
    realCodeBox.hidden = view !== "real" || inspectorTab !== "code";
    pyCodeBox.hidden = view !== "python" || inspectorTab !== "code";
    realIncidentBox.hidden = view !== "real" || inspectorTab !== "inc";
    pyIncidentBox.hidden = view !== "python" || inspectorTab !== "inc";
    diagnostic.hidden = inspectorTab !== "diag";
    if (inspectorTab === "code") setTimeout(() => { projectEditor?.refresh(); pyEditor?.refresh(); }, 0);
  }

  work.el("itabs").querySelectorAll("button[data-it]").forEach((button) => button.onclick = () => openInspector(button.dataset.it));

  function showOperation(next = view) {
    if (view !== next) inspectorTab = "diag";
    view = next;
    $("opsGrid").hidden = view !== "demo";
    $("opsProject").hidden = view === "demo";
    document.querySelectorAll("[data-op-view]").forEach((button) => {
      const active = button.dataset.opView === view;
      button.classList.toggle("on", active);
      button.setAttribute("aria-pressed", active);
    });
    go("ops");
  }

  function syncOperation() {
    if (view === "demo") return;
    realBuckets.forEach((el) => { el.hidden = view !== "real"; });
    pyBuckets.forEach((el) => { el.hidden = view !== "python"; });
    pyStress.hidden = view !== "python" || LB.phase !== "watch";
    paintInspector();
    if (view === "python") syncPython(); else render();
  }
  window.syncProjectOperation = syncOperation;
  const labObserver = new MutationObserver(() => {
    if (view === "python" && $("ops").classList.contains("on")) syncOperation();
  });
  for (const id of ["labNeed", "labMon", "labProb", "labTests", "labAgent", "labFiles"]) {
    labObserver.observe($(id), { childList: true, subtree: true });
  }

  async function request(path, data, pair = connection) {
    const url = `http://127.0.0.1:${pair.port}/api/project/${path}`;
    let response;
    try {
      response = await fetch(url, {
        method: data === undefined ? "GET" : "POST",
        headers: { Authorization: `Bearer ${pair.token}`, ...(data === undefined ? {} : { "Content-Type": "application/json" }) },
        body: data === undefined ? undefined : JSON.stringify(data),
        cache: "no-store",
      });
    } catch {
      throw new Error("A ponte local não respondeu. Confira se o Estúdio está rodando, a porta e a permissão do navegador para acesso local.");
    }
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `A ponte respondeu com HTTP ${response.status}.`);
    return result;
  }

  function message(id, text, bad = false) {
    const el = $(id);
    el.textContent = text;
    el.className = "small " + (bad ? "bad" : "muted");
  }

  const filePath = (route, name) => `${route}?name=${encodeURIComponent(name)}`;
  const currentCode = () => projectEditor ? projectEditor.getValue() : $("realCode").value;
  const dirty = () => opened !== null && currentCode() !== opened.code;

  function setProjectCode(code, visible = true) {
    const input = $("realCode");
    input.hidden = !visible;
    input.value = code;
    if (!projectEditor && window.CodeMirror && visible) {
      projectEditor = CodeMirror.fromTextArea(input, { theme: "aegis", lineNumbers: true, lineWrapping: true });
      projectEditor.on("change", render);
    }
    if (projectEditor) {
      projectEditor.setOption("mode", opened?.name.endsWith(".py") ? "python" : null);
      projectEditor.setValue(code);
      projectEditor.getWrapperElement().hidden = !visible;
      projectEditor.refresh();
    }
  }

  function plot(monitor) {
    const rows = monitor.windows;
    $("realChartBox").hidden = !rows.length;
    if (!rows.length) return;
    if (!chart) {
      chart = new Chart($("realChart"), {
        type: "line",
        data: { labels: [], datasets: [] },
        options: { animation: false, maintainAspectRatio: false, plugins: { legend: { labels: { color: "#cfc3b5" } } } },
      });
    }
    chart.data.labels = rows.map((row) => row.label ?? new Date(row.ts * 1000).toLocaleTimeString("pt-BR"));
    chart.data.datasets = [
      { label: "Nível de anomalia", data: rows.map((row) => row.score), borderColor: "#8fb5ff", pointRadius: 3,
        pointBackgroundColor: rows.map((row) => row.reasons.length ? "#ef6363" : "#4ecb8d") },
      { label: "Limite calibrado", data: rows.map(() => monitor.threshold), borderColor: "#ff9b4a", borderDash: [5, 5], pointRadius: 0 },
    ];
    chart.update();
  }

  function renderGithub(job) {
    if (!job || job.state === "idle") return;
    const log = $("ghLog");
    log.hidden = !job.log?.length;
    const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
    log.textContent = (job.log || []).join("\n");
    if (atBottom) log.scrollTop = log.scrollHeight;
    $("ghSubmit").disabled = job.state === "running";
    const status = { running: `Importando ${job.url}…`, done: `Projeto ${job.project} aberto no AEGIS.${job.installed === false ? " A instalação de dependências falhou: veja o log." : ""}`,
      failed: job.error || "A importação falhou." }[job.state];
    if (status) ghMessage(status, job.state === "failed" || job.installed === false);
    $("ghNext").hidden = job.state !== "done";
  }

  function ghMessage(text, bad = false) {
    $("ghStatus").textContent = text;
    $("ghStatus").className = "small " + (bad ? "bad" : "muted");
  }

  function render() {
    const ready = !!state?.project;
    $("realUnpaired").hidden = ready;
    $("realOpsGrid").hidden = !ready;
    $("realPrepare").hidden = !ready;
    renderGithub(state?.github);
    if (view !== "real") return;
    work.el("opsTitle").textContent = state?.project || "Projeto real";
    if (!ready) {
      diagnostic.textContent = state ? "Estúdio pareado. Cole a URL de um repositório do GitHub no Laboratório." : "Pareie o Estúdio no Laboratório para conectar um projeto real.";
      plot({ windows: [] });
      paintStatuses({ monitor: "aguardando logs", agent: "aguardando alerta", tests: "aguardando projeto", deploy: "aguardando projeto" });
      return;
    }
    const m = state.monitor;
    const source = m.source === "live" ? "do projeto em execução" : "da cópia em teste";
    $("realModel").textContent = m.error || (m.watching
      ? `Isolation Forest avaliando a telemetria ${source} a cada ${m.window_s} s. Treino e calibração usaram ${m.training_windows} janelas. Limite ${nf(m.threshold, 4)}.`
      : m.source ? "Monitor parado ou aguardando a abertura do log." : `Aguardando treino. Fonte configurada: ${state.log}.`);
    const last = m.windows.at(-1);
    const f = last?.features;
    $("realMetrics").textContent = last
      ? `Última janela · nível ${nf(last.score, 4)} · ${last.reasons.join(", ") || "normal"} · ${nf(f.latency_mean_ms)} ms médios · p95 ${nf(f.latency_p95_ms)} ms · ${pct(f.error_rate)} com erro · ${f.request_count} acessos${f.db_queries_mean === undefined ? "" : ` · ${nf(f.db_queries_mean)} consultas/acesso`}`
      : m.watching ? "Aguardando novas janelas completas do log." : "";
    const incident = m.incident;
    const traffic = state.traffic || {};
    const origin = [state.stack && `Stack ${state.stack}`, state.source?.github && `GitHub ${state.source.github.replace("https://github.com/", "")}${state.source.commit ? ` @ ${state.source.commit.slice(0, 7)}` : ""}`,
      state.url && `serviço da cópia em ${state.url} (proxy de telemetria do AEGIS)`].filter(Boolean);
    const trafficText = traffic.active ? `Gerando tráfego normal: ${traffic.sent} acessos (${Math.max(0, Math.round(traffic.until - Date.now() / 1000))} s restantes).`
      : traffic.sent ? `Tráfego gerado: ${traffic.sent} acessos${traffic.errors ? `, ${traffic.errors} sem resposta` : ""}.` : "";
    $("realSource").hidden = !origin.length && !trafficText;
    $("realSource").textContent = [origin.join(" · "), trafficText].filter(Boolean).join("\n");
    const learnable = state.url && state.running && !m.source;
    guide.textContent = state.approved && state.approved !== state.revision ? "A correção foi aprovada. Publique na cópia e acompanhe as novas janelas." :
      state.validated && state.validated !== state.revision ? "Confira o diff e aprove o mesmo código que foi testado." :
      incident ? (state.imported ? "Abra Incidente para ver o alerta e Código para escolher o arquivo que você quer investigar." :
        "O Monitor abriu um incidente. Importe uma cópia para revisar a causa sem mexer no projeto conectado.") :
      learnable && traffic.active ? "Aguarde o tráfego normal terminar e clique em Aprender com a cópia." :
      learnable ? "Clique em Gerar tráfego normal. Depois que ele terminar, clique em Aprender com a cópia." :
      state.running ? "Gere tráfego normal na cópia e clique em Aprender com a cópia." :
      state.imported ? "Execute a cópia para testar o comportamento do projeto." :
      "Conecte a telemetria de um projeto em execução ou importe uma cópia para editar e testar.";
    $("realIncident").textContent = incident
      ? `${incident.id} · Dois intervalos anormais seguidos abriram a investigação. Nível ${nf(incident.anomaly_score, 4)} · limite ${nf(incident.threshold, 4)}.`
      : "Aguardando um desvio.";
    $("realIncidentDetails").hidden = !incident;
    $("realIncidentDetails").textContent = incident ? JSON.stringify(incident, null, 2) : "";
    diagnostic.textContent = incident
      ? "O monitor detectou um desvio persistente. Em Incidente, compare o score do Isolation Forest, os limites por métrica e os erros observados. Abra Código para investigar."
      : "Conecte os logs para aprender o comportamento normal. As próximas janelas aparecem no terminal Monitor.";
    $("realProcess").textContent = state.output || (state.running ? "O processo ainda não escreveu no terminal." : "");
    const deploy = state.deployment;
    const verification = {
      awaiting_telemetry: "Gere tráfego normal e treine um modelo para verificar a publicação.",
      verifying: `Isolation Forest verificando a versão publicada · ${deploy.windows}/4 intervalos`,
      verified: "VERIFICADO · a cópia voltou ao padrão esperado.",
      rolling_back: "A anomalia persistiu. Voltando à versão anterior.",
      rolled_back: "Publicação revertida após dois intervalos anormais consecutivos.",
      rollback_failed: "A versão anterior não pôde ser reiniciada. Confira a saída local.",
      stopped: "Verificação interrompida.",
    };
    realVerification.textContent = verification[deploy.state] || "";
    $("realRevision").textContent = state.running
      ? `Cópia em execução · versão ${state.revision?.slice(0, 8) || "inicial"}`
      : state.exit === null ? "A cópia ainda não foi executada." : `Execução encerrada com código ${state.exit}.`;
    const allowed = {
      live: true, copy: state.revision !== null, unwatch: m.watching, import: !state.imported,
      run: state.imported && state.run && !state.running, stop: state.running,
      traffic: state.url && state.running && !traffic.active,
      save: dirty(), diff: opened, agent: opened && !dirty(), context: opened || incident,
      tests: state.imported && !dirty(), approve: state.validated && !dirty() && state.validated !== state.approved,
      publish: state.run && state.approved && !dirty() && state.approved !== state.revision,
    };
    document.querySelectorAll("[data-real-action]").forEach((button) => {
      button.disabled = pending || !allowed[button.dataset.realAction];
    });
    paintStatuses({
      monitor: m.watching ? "Isolation Forest ativo" : "aguardando dados",
      agent: incident ? "incidente recebido" : "aguardando alerta",
      tests: state.validated ? "validados" : "aguardando testes",
      deploy: deploy.state === "verified" ? "verificado" : deploy.state === "rolled_back" ? "revertido" :
        state.running ? "cópia em execução" : state.approved ? "aprovado" : "aguardando revisão",
      incident: !!incident, tested: !!state.validated, approved: !!state.approved, published: !!state.revision,
    }, f, state.revision?.slice(0, 8));
    if (view === "real" && $("ops").classList.contains("on")) plot(m);
  }

  async function refresh() {
    if (!connection || refreshing || pending) return;
    refreshing = true;
    const pair = connection;
    try {
      const nextState = await request("status");
      if (pair === connection) {
        const opening = nextState.project && nextState.project !== state?.project;
        state = nextState;
        if (opening) { opened = null; setProjectCode("", false); await loadFiles(); }
        render();
      }
    } catch (err) {
      if (pair === connection) message("realFeedback", err.message, true);
    } finally {
      refreshing = false;
    }
  }

  async function loadFiles(files) {
    const names = files || (await request("files")).files;
    const select = $("realFiles");
    select.replaceChildren(new Option("Selecione um arquivo", ""), ...names.map((name) => new Option(name, name)));
    if (opened) select.value = opened.name;
  }

  function showDiff(text) {
    $("realDiff").textContent = text;
    $("realDiff").hidden = !text;
  }

  function showTests(tests) {
    if (!tests) return;
    $("realTests").textContent = tests.configured ? tests.output || (tests.passed ? "Testes passaram." : "Os testes falharam.") : "Projeto sem comando de testes configurado.";
  }

  function context(reviewRequest) {
    const incident = state.monitor.incident;
    const details = incident || { testes: $("realTests").textContent, processo: state.exit ? state.output : "" };
    return `Projeto ${state.project}\nInvestigue a falha e proponha a menor correção possível.${reviewRequest ? `\nPedido do revisor: ${reviewRequest}` : ""}\n\nDiagnóstico:\n${JSON.stringify(details, null, 2)}${opened ? `\n\n${opened.name}:\n${currentCode()}` : ""}`;
  }

  async function copyContext(reviewRequest = "") {
    try {
      await navigator.clipboard.writeText(context(reviewRequest));
      return "Contexto copiado para enviar ao seu agente.";
    } catch {
      showDiff(context(reviewRequest));
      return "Contexto disponível abaixo para copiar.";
    }
  }

  async function act(action, reviewRequest = "") {
    if (action === "open") return "";
    if (action === "live" || action === "copy") {
      await request("learn", { source: action });
      return "Modelo treinado. Acompanhe o Isolation Forest no Monitor.";
    }
    if (action === "import") {
      const { files } = await request("import", {});
      await loadFiles(files);
      return "Cópia importada. Selecione um arquivo para revisar.";
    }
    if (action === "save") {
      const code = currentCode();
      await request("file", { name: opened.name, code });
      opened.code = code;
      showDiff("");
      $("realUseProposal").hidden = true;
      return "Rascunho salvo. Rode os testes para esta versão.";
    }
    if (action === "diff") {
      const result = await request(filePath("diff", opened.name));
      showDiff(result.diff || "O arquivo coincide com a versão de referência.");
      return "";
    }
    if (action === "context") return copyContext();
    if (action === "agent") {
      const { name, code } = opened;
      const result = await request("agent", { name, request: reviewRequest });
      if (!result.available) return copyContext(reviewRequest);
      proposal = { name, code, proposed: result.code };
      $("realUseProposal").hidden = result.code === code;
      showDiff([result.diagnosis, result.diff].filter(Boolean).join("\n\n") || "O agente não devolveu mudanças.");
      return "Revise a proposta antes de usar e testar.";
    }
    const result = await request(action, {});
    showTests(result.tests || (action === "tests" ? result : null));
    switch (action) {
      case "run": return result.running ? "Cópia iniciada. Gere tráfego para treinar com a cópia." : "A execução foi bloqueada pelos testes.";
      case "tests": return result.configured ? (result.passed ? "Testes passaram. A revisão pode ser aprovada." : "Os testes falharam. Veja a saída e corrija o código.") : "Sem comando de testes configurado. Confira o diff antes de aprovar.";
      case "approve": return `Versão ${result.revision.slice(0, 8)} aprovada para publicar na cópia.`;
      case "publish": return "Versão aprovada publicada na cópia. Acompanhe o Monitor com tráfego novo.";
      case "stop": return "Cópia encerrada.";
      case "traffic": return `Gerando tráfego normal por ${result.seconds || 0} s nas rotas ${state.traffic_paths.join(", ")}.`;
      case "unwatch": return "Monitor parado.";
      default: return "";
    }
  }

  async function takeAction(action, prepare = false, reviewRequest = "") {
    if (!connection || pending) return;
    pending = true;
    try {
      render();
      const text = await act(action, reviewRequest);
      state = await request("status");
      if (prepare) showOperation("real");
      message("realFeedback", text);
    } catch (err) {
      message(prepare ? "realPairStatus" : "realFeedback", err.message, true);
    } finally {
      pending = false;
      render();
    }
  }

  document.querySelectorAll("[data-op-view]").forEach((button) => button.onclick = () => showOperation(button.dataset.opView));
  document.querySelectorAll("[data-open-python]").forEach((button) => button.onclick = () => showOperation("python"));
  document.querySelectorAll("[data-open-lab]").forEach((button) => button.onclick = () => go("lab"));
  document.querySelectorAll("[data-open-demo]").forEach((button) => button.onclick = () => showOperation("demo"));
  document.querySelectorAll("[data-real-prepare]").forEach((button) => button.onclick = () => takeAction(button.dataset.realPrepare, true));
  document.querySelectorAll("[data-real-action]").forEach((button) => button.onclick = () => takeAction(button.dataset.realAction));
  work.el("askForm").onsubmit = async (event) => {
    event.preventDefault();
    const input = work.el("askInput"), text = input.value.trim();
    if (!text || input.disabled) return;
    input.value = "";
    if (view === "real") await takeAction("agent", false, text);
    else {
      await labAgent(LB.blocker, text);
      syncOperation();
    }
  };

  $("realPair").onsubmit = async (event) => {
    event.preventDefault();
    const submit = event.submitter;
    submit.disabled = true;
    const pair = { port: Number($("realPort").value), token: $("realToken").value.trim() };
    try {
      state = await request("status", undefined, pair);
      connection = pair;
      $("realToken").value = "";
      opened = null;
      setProjectCode("", false);
      if (state.project) await loadFiles();
      message("realPairStatus", state.project ? `Projeto ${state.project} pareado.` : "Estúdio pareado. Cole a URL de um repositório do GitHub acima.");
      render();
    } catch (err) {
      message("realPairStatus", err.message, true);
    } finally {
      submit.disabled = false;
    }
  };

  $("realFiles").onchange = async () => {
    const select = $("realFiles"), name = select.value;
    if (dirty() && !confirm("Trocar de arquivo sem salvar o rascunho atual?")) { select.value = opened.name; return; }
    select.disabled = true;
    try {
      const code = name ? (await request(filePath("file", name))).code : "";
      opened = name ? { name, code } : null;
      setProjectCode(code, !!opened);
      $("realUseProposal").hidden = true;
      showDiff("");
    } catch (err) {
      select.value = opened?.name || "";
      message("realFeedback", err.message, true);
    } finally {
      select.disabled = false;
      render();
    }
  };
  $("realCode").oninput = render;
  $("realUseProposal").onclick = () => {
    if (opened?.name !== proposal.name || currentCode() !== proposal.code) {
      message("realFeedback", "O arquivo mudou durante a análise. Salve e peça uma nova proposta.", true);
    } else {
      setProjectCode(proposal.proposed);
      openInspector("code");
      message("realFeedback", "Proposta no editor. Salve e rode os testes.");
      render();
    }
    $("realUseProposal").hidden = true;
  };
  // ---------- import from GitHub ----------
  const GH_TEXT = /\.(py|txt|sql|json|csv|md|toml|ini|yaml|yml|cfg)$/i;
  function parseGithub(text) {
    const m = text.trim().replace(/^(https?:\/\/)?(www\.)?github\.com\//i, "").replace(/^git@github\.com:/i, "").split(/[?#]/)[0].replace(/\/+$/, "").split("/");
    if (m.length < 2 || !/^[\w.-]+$/.test(m[0]) || !/^[\w.-]+$/.test(m[1])) return null;
    return { owner: m[0], repo: m[1].replace(/\.git$/, ""), ref: m[2] === "tree" ? m[3] || "" : "", dir: m[2] === "tree" ? m.slice(4).join("/") : "" };
  }
  async function browserImport(url) {
    const r = parseGithub(url);
    if (!r) throw new Error("A URL não parece ser de um repositório do GitHub.");
    const api = `https://api.github.com/repos/${r.owner}/${r.repo}`;
    const meta = await fetch(api);
    if (!meta.ok) throw new Error(meta.status === 404 ? "Repositório não encontrado ou privado. Para privados, use o Estúdio local." : `O GitHub respondeu HTTP ${meta.status}.`);
    const ref = r.ref || (await meta.json()).default_branch;
    const tree = await (await fetch(`${api}/git/trees/${encodeURIComponent(ref)}?recursive=1`)).json();
    const prefix = r.dir ? r.dir.replace(/\/+$/, "") + "/" : "";
    const blobs = (tree.tree || []).filter((t) => t.type === "blob" && t.path.startsWith(prefix)).map((t) => ({ ...t, rel: t.path.slice(prefix.length) }))
      .filter((t) => GH_TEXT.test(t.rel) && t.size < 300_000 && labValidPath(t.rel) && !t.rel.split("/").includes("__pycache__"));
    if (!blobs.some((t) => t.rel === "app.py")) return null;
    if (blobs.length > 150) throw new Error("O projeto tem arquivos demais para o navegador. Use o Estúdio local.");
    const files = {};
    for (const t of blobs) {
      const res = await fetch(`https://raw.githubusercontent.com/${r.owner}/${r.repo}/${encodeURIComponent(ref)}/${t.path.split("/").map(encodeURIComponent).join("/")}`);
      if (res.ok) files[t.rel] = await res.text();
    }
    return /def\s+handle\s*\(/.test(files["app.py"] || "") ? files : null;
  }
  $("ghForm").onsubmit = async (event) => {
    event.preventDefault();
    const url = $("ghUrl").value.trim(), submit = $("ghSubmit");
    submit.disabled = true;
    $("ghNext").hidden = true;
    try {
      if (connection) {
        $("ghNext").dataset.target = "real";
        const result = await request("github", { url });
        state = { ...(state || {}), github: result.github };
        renderGithub(result.github);
        const poll = setInterval(async () => {
          try {
            const { github } = await request("github");
            renderGithub(github);
            if (github.state !== "running") {
              clearInterval(poll);
              if (github.state === "done") { await refresh(); render(); }
            }
          } catch (err) { clearInterval(poll); ghMessage(err.message, true); submit.disabled = false; }
        }, 1200);
        return;
      }
      ghMessage("Sem Estúdio pareado: procurando um projeto Python compatível com o navegador…");
      const files = await browserImport(url);
      if (!files) {
        ghMessage("Este projeto precisa do runtime local. No terminal, rode o comando abaixo e pareie o Estúdio com o código exibido. Depois importe de novo aqui (ou ele já abre direto).", true);
        $("ghLog").hidden = false;
        $("ghLog").textContent = `python -m src.studio --github ${url}`;
        submit.disabled = false;
        return;
      }
      labUpdateFiles(files, "app.py");
      ghMessage(`${Object.keys(files).length} arquivos importados no Laboratório do navegador.`);
      $("ghNext").hidden = false;
      $("ghNext").dataset.target = "python";
      submit.disabled = false;
    } catch (err) {
      ghMessage(err.message, true);
      submit.disabled = false;
    }
  };
  const openImported = document.createElement("button");
  openImported.className = "btn primary";
  openImported.textContent = "Abrir na Operação";
  openImported.onclick = () => showOperation($("ghNext").dataset.target === "python" ? "python" : "real");
  $("ghNext").appendChild(openImported);

  setInterval(refresh, 2000);
})();
