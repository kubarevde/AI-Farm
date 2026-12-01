const controlDirections = {documents:"Документы",engineering:"Разработка и архитектура",knowledge:"Анализ и знания",assurance:"Контроль качества и безопасность"};
const controlStates = {draft:"Черновик",active:"Активна",paused:"На паузе",done:"Завершена",stopped:"Остановлена",
  expired:"Срок истёк",failed:"Предел попыток",unknown:"Исход вызова неизвестен",awaiting:"Ожидает подтверждения",
  running:"Выполняется",waiting_provider:"Ожидает поставщика"};
const controlPhases = {baseline:"Исходный замер",teach:"Методика учителя",practice:"Практика ученика",
  exam:"Парный экзамен",qualify:"Незнакомый экзамен ученика",blind:"Слепая проверка",approve:"Утверждение опыта",transfer:"Перенос на другую модель",done:"Завершено"};
const controlCompetence = {declared:"Заявлена",preliminary:"Предварительно проверена",confirmed:"Подтверждена на этом модуле",
  stale:"Устарела",lost:"Утрачена при повторной проверке"};
const controlComparisons = {pending:"Ожидает пары",improved:"Улучшение",same:"Без изменения",declined:"Ухудшение",mixed:"Смешанный результат"};
let openTraining = null;
const micros = value => (value / 1000000).toFixed(6);
const trainingModel = name => state.models[name]?.label || name;

function controlAttempts(unit) {
  return unit.attempts.length ? `<ul>${unit.attempts.map(a=>`<li>${esc(controlPhases[a.stage])} · ${esc(trainingModel(a.model))}
    · ${esc(controlStates[a.state] || a.state)}${a.metrics ? ` · качество ${a.metrics.quality}% · ошибок рубрики ${a.metrics.errors} · ${a.metrics.seconds} с` : ""}
    ${a.environment ? ` · ревизия ${esc(a.environment.revision)}` : ""}
    ${a.state==="awaiting" ? `<p>Резерв до ${a.tokens} токенов · ${micros(a.cost)} USD · SHA-256 ${esc(a.wire_hash)}</p>
       <details><summary>Как выбрана модель</summary><p>Функция ${esc(modelRoleNames[a.decision.role])} · доказательства ${esc(a.decision.evidence.level)}
       · общий базовый источник не подтверждён</p><ul>${a.decision.excluded.map(m=>`<li>${esc(trainingModel(m.model))} · ${esc(m.reason)}</li>`).join("")}</ul></details>
       ${btn("cc_send","Подтвердить следующий этап",a.id)}` : ""}</li>`).join("")}</ul>` : "";
}

function trainingPanel(plan) {
  const limits=plan.spec;
  const unit=plan.units.find(u=>u.phase!=="done");
  const approve=unit?.phase==="approve";
  const running=unit?.attempts.some(a=>a.state==="running");
  const prepared=unit?.attempts.some(a=>a.state==="awaiting");
  let actions="";
  if(plan.state==="draft")actions=btn("cc_start","Начать обучение",plan.id);
  if(plan.state==="active"){
    actions=btn("cc_pause","Приостановить",plan.id)+btn("cc_stop","Остановить",plan.id);
    if(approve){
      if(limits.use_tool && unit.module==="revision")actions+=btn("cc_tool","Проверить инструмент",plan.id);
      if(!limits.use_tool || unit.module!=="revision" || unit.tool)actions+=btn("cc_approve","Утвердить опыт",plan.id);
    }else if(unit && !running){
      actions+=btn("cc_prepare",prepared?"Переподготовить запрос":"Подготовить следующий запрос",plan.id);
    }
  }
  if(plan.state==="paused")actions+=btn("cc_resume","Продолжить",plan.id)+btn("cc_stop","Остановить",plan.id);
  if(["draft","failed","expired","stopped","done","unknown"].includes(plan.state))actions+=btn("cc_version","Новая версия плана",plan.id);
  const next=plan.state==="draft"?"Проверьте план и нажмите «Начать обучение». Вызовы потребуют отдельных подтверждений.":
    plan.state==="unknown"?"Проверьте итог и списание у поставщика. Запрос с неизвестным исходом не повторяется.":
    plan.state==="active"?(approve?"Просмотрите экзамены и утвердите проверенную методику.":
      running?"Дождитесь результата. Внешний запрос можно остановить.":
      prepared?"Проверьте модель и резерв, затем подтвердите один подготовленный запрос.":"Подготовьте следующий запрос."):null;
  return panel(`<h2>${esc(plan.goal)} · v${plan.version}</h2><p>${esc(plan.project)} · ${esc(controlStates[plan.state])}
      · выполнено ${plan.progressed} из ${plan.total} этапов ${limits.synthetic?" · тестовый контур":""}</p>
    <p>Предел программы и сессии · ${micros(limits.max_micro)} USD · ${limits.max_tokens} токенов ·
      ${limits.max_calls} вызовов · ${limits.max_seconds} с · ${limits.max_iterations} попыток на этап ·
      ${limits.max_failures} допустимых неудач · один активный вызов</p>
    <p>Расход и резерв · ${micros(plan.usage.cost)} USD · ${plan.usage.tokens} токенов · ${plan.usage.calls} вызовов
       · неопределённые ${plan.usage.uncertain}${plan.project_monthly_micro===null?"":` · месячный потолок проекта ${micros(plan.project_monthly_micro)} USD`}</p>
    <p>Осталось · ${Math.max(0,limits.max_calls-plan.usage.calls)} вызовов · ${Math.max(0,limits.max_tokens-plan.usage.tokens)} токенов · ${micros(Math.max(0,limits.max_micro-plan.usage.cost))} USD</p>
    ${plan.deadline ? `<p>Срок сессии · ${date(plan.deadline)}</p>` : ""}
    ${next?`<p class="notice">${next}</p>`:""}
    <div class="actions">${actions}${btn("cc_open","Обновить состояние",plan.id)}</div>
    ${plan.units.map(u=>`<section class="section"><h3>${roleTitle(u.role)} · ${esc(state.modules[u.role]?.[u.module])} · уровень ${u.level}</h3>
      <p>${btn("cc_agent","История специалиста",u.role)}</p><p>${esc(controlPhases[u.phase])} · ${esc(controlCompetence[u.competence])} · до и после: ${esc(controlComparisons[u.comparison])}</p>
      ${u.method ? `<p>${esc(u.method)}</p>` : ""}${u.skill ? `<p>Версия Skill #${u.skill}${u.tool ? ` · инструмент #${u.tool}` : ""}</p>` : ""}
      ${u.recommendation ? `<p>${esc(u.recommendation)}</p>` : ""}
      ${controlAttempts(u)}</section>`).join("")}`);
}

function controlCenterPage() {
  const directory=state.control_center;
  return heading("Academy Control Center")+
    panel(`<div class="actions">${btn("cc_plan","Создать программу")}${btn("cc_budget","Ограничить расходы проекта")}
      ${btn(directory.network_paused?"cc_unblock":"cc_block", directory.network_paused?"Разрешить внешние вызовы":"Аварийно остановить внешние вызовы")}</div>
      <p>${directory.network_paused?"Внешние вызовы остановлены.":"Для каждого внешнего вызова требуется подтверждение."}
      <a href="#center">Открыть отдельные занятия</a></p>`)+
    (openTraining ? `<div class="section">${trainingPanel(openTraining)}</div>` : "")+
    (directory.sessions.length ? `<div class="section">${panel("<h2>Учебные сессии</h2>"+directory.sessions.map(s=>
      `<p>${btn("cc_open",s.goal,s.id)} · v${s.version} · ${esc(controlStates[s.state])}</p>`).join(""))}</div>` : "");
}

function controlEditor(previous,prefill) {
  const draft=previous||prefill;
  const defaults=draft?.spec || {};
  const num=(key,label,value,min,max)=>formField(label,`<input type="number" name="${key}" value="${defaults[key]??value}" min="${min}" max="${max}" required>`);
  const check=(key,label,checked)=>`<label class="choice"><input type="checkbox" name="${key}" ${checked?"checked":""}>${label}</label>`;
  return editor("cc_plan",formField("Направление",`<select name="direction">${options(controlDirections,draft?.direction||"documents")}</select>`)+
    formField("Учебная цель",`<textarea required name="goal" maxlength="600">${esc(draft?.goal||"")}</textarea>`)+
    formField("Проект",`<input required name="project" maxlength="100" value="${esc(draft?.project||"AI Academy")}">`)+
    `<details><summary>Специалисты (пусто — по направлению)</summary>${Object.entries(state.roles).map(([id,r])=>
       `<label class="choice"><input type="checkbox" name="roles" value="${esc(id)}" ${draft?.units?.some(u=>u.role===id)?"checked":""}>${esc(r.name)}</label>`).join("")}</details>
     <details><summary>Модели (пусто — автоматический выбор)</summary>${Object.entries(state.models).filter(([,m])=>m.enabled).map(([id,m])=>
       `<label class="choice"><input type="checkbox" name="models" value="${esc(id)}" ${defaults.models?.includes(id)?"checked":""}>${esc(m.label)}</label>`).join("")}</details>`+
     num("level","Целевой уровень",1,1,3)+num("max_calls","Предел вызовов",28,1,100)+
     num("max_tokens","Предел токенов",160000,1,100000000)+num("max_micro","Предел стоимости · миллионные USD",0,0,100000000000)+
     num("max_seconds","Срок · секунд",7200,60,604800)+num("max_failures","Допустимые неудачи",2,0,20)+
     num("max_iterations","Попытки на этап",3,1,10)+
     check("research","Отдельно разрешить исследование моделей без подтверждённых компетенций",defaults.research)+
     check("synthetic","Фикстурный контур · результаты отделены от реальных компетенций",defaults.synthetic)+
     check("use_tool","Проверить инструмент Skill Factory при переносе методики документоведа",defaults.use_tool),
     previous ? {previous:previous.id} : {});
}

function controlPost(path, data) {
  return api("/api/control-center"+path,{method:"POST",headers:{"Content-Type":"application/json","X-Academy-Request":"manual"},
    body:JSON.stringify(data)});
}

async function controlSubmit(op,params,form) {
  if(op==="cc_budget"){
    await controlPost("/project",{project:params.project,monthly_micro:Number(params.monthly_micro)});
    if(openTraining)openTraining=await api("/api/control-center/"+openTraining.id);
  }else{
    const fields=new FormData(form);
    for(const key of ["roles","models"])params[key]=fields.getAll(key);
    for(const key of ["research","synthetic","use_tool"])params[key]=fields.has(key);
    for(const key of ["level","max_calls","max_tokens","max_micro","max_seconds","max_failures","max_iterations"])params[key]=Number(params[key]);
    openTraining=await controlPost("",params);
    if(page()==="setup")markSetup({session:openTraining.id});
    if(page()==="orchestrator")location.hash="control";
  }
  await refresh();
}

async function controlAction(op,id) {
  if(op==="cc_plan"||op==="cc_version")return controlEditor(op==="cc_version"?openTraining:null);
  if(op==="cc_budget")return editor(op,formField("Имя проекта",`<input name="project" maxlength="100" required value="${esc(openTraining?.project||"AI Academy")}">`)+
    formField("Месячный потолок · миллионные USD",`<input type="number" name="monthly_micro" min="0" max="1000000000000" required value="${openTraining?.project_monthly_micro??0}">`));
  if(op==="cc_agent"){
    const report=await api("/api/control-center/agents/"+id);
    dialog.querySelector("h2").textContent=state.roles[id].name;
    document.querySelector("#record").innerHTML=report.cells.length ? report.cells.map(c=>
      `<section><h3>${esc(state.modules[id][c.module])} · ${c.level}</h3>
      <p>${esc(controlCompetence[c.state])} · ${c.passed}/${c.independent} · ${c.kind==="fixture"?"Фикстура":"Измерения модели"}</p>
      ${c.recommendation?`<p>${esc(c.recommendation)}</p>`:""}
      <ul>${c.results.map(r=>`<li>${esc(controlPhases[r.stage])} · ${esc(trainingModel(r.model))} ·
        ${esc(r.revision)} · ${esc(labels[r.status])} · ${date(r.finished)}</li>`).join("")}</ul></section>`).join("") :
      "<p>Квалификационных испытаний пока нет.</p>";
    dialog.showModal();
    return;
  }
  if(op==="cc_open"){
    openTraining=await api("/api/control-center/"+id);
  }else if(op==="cc_send"){
    if(!window.confirm("Подтвердить один подготовленный запрос?"))return;
    if(document.querySelector('[data-op="cc_send"]'))document.querySelector('[data-op="cc_send"]').disabled=true;
    const sessionId=openTraining.id;
    try{
      const latest=await controlPost("/send",{id:sessionId,attempt:id,confirmed:true});
      if(openTraining?.id===sessionId)openTraining=latest;
    }finally{
      if(openTraining?.id===sessionId)openTraining=await api("/api/control-center/"+sessionId);
      render();
    }
  }else if(op==="cc_block"||op==="cc_unblock"){
    await controlPost("/network",{paused:op==="cc_block"});
    if(openTraining)openTraining=await api("/api/control-center/"+openTraining.id);
  }else if(op==="cc_prepare"){
    openTraining=await controlPost("/prepare",{id});
  }else{
    if(op==="cc_approve" && !window.confirm("Утвердить проверенную методику и указанную версию инструмента?"))return;
    openTraining=await controlPost("/control",{id,action:op.slice(3),confirmed:true});
  }
  await refresh();
}
