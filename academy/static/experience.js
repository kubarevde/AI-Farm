const navigation = {
  home:["Обзор","▤"], orchestrator:["Оркестратор","⌘"], control:["Академия","◇"],
  agents:["Агенты","♙"], workspaces:["Рабочие пространства","▱"], knowledge:["Знания и Skills","◫"],
  models:["Модели и API","◈"], selfdev:["Саморазвитие","↗"], system:["Системное управление","⚙"]
};
const workspaceTabs = {
  orchestrator:{orchestrator:"Поручение",teams:"Команды"},
  control:{control:"Программы обучения",center:"Отдельные занятия",exams:"Экзамены"},
  agents:{agents:"Специалисты",programs:"Цели развития",competencies:"Карта компетенций"},
  knowledge:{knowledge:"Знания",skills:"Skills и инструменты"},
  system:{approvals:"Подтверждения",resources:"Расходы",journal:"Журнал",settings:"Настройки"}
};
const empty = message=>`<p class="empty">${esc(message)}</p>`;
const buttonLink = (page,text,primary=false)=>`<a class="button-link${primary?" primary":""}" href="#${page}">${esc(text)}</a>`;
const showNumber = n=>new Intl.NumberFormat("ru-RU").format(n);
const money = n=>new Intl.NumberFormat("ru-RU",{minimumFractionDigits:2,maximumFractionDigits:6}).format(n/1e6)+" USD";
let approvalData, resourceData, viewEpoch=0, resourceGroup="providers", selectedModel="";
let workFilter="", knowledgeFilter="", knowledgeScope="", assistantDraft={goal:"",project:"AI Academy",scenario:""};
const setupLabels = ["Знакомство","Поставщик","Каталог","Разрешения и бюджет","Диагностика","Направление","Первая программа","Центр управления"];
const developmentChoices = {planner:"Главный оркестратор",developer:"Программист",quality:"Контролёр качества",clerk:"Документовед",engineer:"Инженер Skills"};
const setupDirections = {planner:"engineering",developer:"engineering",quality:"assurance",clerk:"documents",engineer:"engineering"};
const preferences = {
  get(key,fallback){try{return JSON.parse(localStorage.getItem("farm:"+key)) ?? fallback;}catch{return fallback;}},
  set(key,value){try{localStorage.setItem("farm:"+key,JSON.stringify(value));}catch{/* Storage may be disabled. */}}
};
let setup = preferences.get("setup",{step:0,role:"planner",demo:false,finished:false});
if(!Number.isInteger(setup.step)||setup.step<0||setup.step>=setupLabels.length)setup={step:0,role:"planner",demo:false,finished:false};

function groupFor(route) {
  return Object.keys(workspaceTabs).find(key=>Object.hasOwn(workspaceTabs[key],route)) || route;
}
function setupProvider() {
  const sources=state.provider_manager.providers;
  return sources.find(p=>p.id===setup.provider) || sources.find(p=>p.enabled) || sources[0];
}
function markSetup(changes) {
  setup={...setup,...changes};
  preferences.set("setup",setup);
}
function sectionShell(section) {
  const group=groupFor(section);
  const links=workspaceTabs[group];
  document.querySelectorAll("#menu a").forEach(a=>{
    if(a.dataset.group===group)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current");
  });
  document.querySelector("#location").textContent=group==="setup"?"Первый запуск":navigation[group]?.[0]||"Обзор";
  document.querySelector("#subnav").innerHTML=links?`<nav class="subnav" aria-label="Подразделы">${Object.entries(links).map(([id,label])=>
    `<a href="#${id}" ${id===section?'aria-current="page"':""}>${esc(label)}</a>`).join("")}</nav>`:"";
  if(!state)return;
  document.querySelector("#build").textContent="Версия "+state.overview.version;
  const toggle=document.querySelector("#stop-all");
  toggle.textContent=state.control_center.network_paused?"Внешние вызовы остановлены":"Остановить внешние вызовы";
  toggle.classList.toggle("danger",!state.control_center.network_paused);
}
async function loadView(section){
  const token=++viewEpoch;
  const path={home:"approvals",system:"approvals",approvals:"approvals",resources:"resources"}[section];
  if(!path)return;
  try{
    const result=await api("/api/operator/"+path);
    if(token!==viewEpoch||page()!==section)return;
    if(path==="approvals")approvalData=result;else resourceData=result;
    render();
  }catch(err){
    if(token===viewEpoch)showNotice(err,true);
  }
}
function homeExperience() {
  const providers=state.provider_manager.providers;
  const approvals=approvalData?Object.values(approvalData).reduce((sum,list)=>sum+list.length,0):null;
  const tasks=state.workspaces.filter(w=>["waiting","running"].includes(w.status));
  const warnings=providers.filter(p=>p.enabled&&(p.blocked||["rate_limit","upstream_unavailable","catalog_invalid_or_unreachable","catalog_partial","catalog_invalid_entries"].includes(p.health)));
  const usable=Object.entries(state.models).filter(([id,m])=>id!=="simulator"&&m.enabled).length;
  const tested=providers.reduce((sum,p)=>sum+p.tested,0);
  const opening=!providers.length&&!setup.finished;
  const metric=(label,value,note)=>panel(`<div class="kpi"><span>${esc(label)}</span><strong>${esc(value)}</strong><small>${esc(note)}</small></div>`);
  return heading("Обзор","Состояние фермы, учебные программы и решения, которые ждут вас.")+
    `<section class="hero"><div><h2>${opening?"Подключите первую модель":"Поручите следующий шаг"}</h2><p>${opening?
    "Мастер поможет подключить поставщика, проверить модели и создать программу развития. Доступна демонстрация на встроенном имитаторе.":
    "Выберите рабочий сценарий, подготовьте план и проверьте результат в своём проекте."}</p></div>
    ${buttonLink(opening?"setup":"orchestrator",opening?"Начать настройку":"Поставить задачу")}</section>
    <div class="kpis section">
      ${metric("Поставщики",providers.filter(p=>p.enabled).length,"Включённые управляемые профили")}
      ${metric("Модели",usable,`Разрешены к работе · ответили: ${tested}`)}
      ${metric("Учебные программы",state.overview.training,`Активные · специалистов: ${Object.keys(state.roles).length}`)}
      ${metric("Рабочие поручения",tasks.length,"Ожидают или выполняются · последние 80")}
    </div>
    <div class="dashboard-columns section">
      ${panel(`<h2>Поручения</h2>${tasks.length?tasks.slice(0,4).map(w=>`<div class="list-line"><div><strong>${esc(w.goal)}</strong><small>${esc(w.project)} · ${esc(workspaceStatus[w.status])}</small></div>${btn("ws_open","Открыть",w.id)}</div>`).join(""):empty("Пока нет активных поручений. Выберите сценарий и добавьте исходные файлы.")}<div class="link-grid">${buttonLink("orchestrator","Создать поручение",true)}${buttonLink("workspaces","Все пространства")}</div>`)}
      ${panel(`<h2>Решения и предупреждения</h2><p>${approvals===null?"Подтверждения загружаются…":approvals?`В очереди показано ${approvals} действий.`:"Запросов на подтверждение пока нет."}</p>
         ${warnings.map(p=>`<p class="notice">${esc(p.label)} · ${esc(dmStatus(p.blocked||p.health))}</p>`).join("")}
         <p>${state.control_center.network_paused?"Внешние вызовы остановлены.":"Внешние вызовы доступны при ручном допуске."}</p>
         <div class="link-grid">${buttonLink("approvals","Открыть очередь")}${buttonLink("models","Проверить модели")}</div>`)}
    </div>
    <div class="dashboard-columns section">
      ${panel(`<h2>Опыт фермы</h2><div class="stats"><div><b>${state.overview.knowledge}</b><small>Проверенные записи</small></div><div><b>${state.overview.skills}</b><small>Активные Skills</small></div><div><b>${state.overview.tools}</b><small>Активные инструменты</small></div></div><div class="link-grid">${buttonLink("control","Начать обучение")}${buttonLink("knowledge","Открыть знания")}</div>`)}
      ${panel(`<h2>Ресурсы сегодня</h2><p>${showNumber(state.budget.used)} из ${showNumber(state.budget.limit)} токенов</p><progress class="meter" aria-label="Дневной бюджет токенов" value="${state.budget.used}" max="${state.budget.limit}"></progress><div class="link-grid">${buttonLink("resources","Расходы и лимиты")}${buttonLink("models","Подключить API")}</div>`)}
    </div>`;
}

function setupPage(){
  const p=setupProvider();
  const detected=p?.detected||0, allowed=p?.allowed||0;
  const role=developmentChoices[setup.role]||developmentChoices.planner;
  const providerButton=p?btn("pm_open","Управление поставщиком",p.id):btn("pm_new","Добавить поставщика");
  const content=[
    `<h2>Как устроена ферма</h2><p>Агент отвечает за профессиональную роль. Модель выполняет конкретный шаг. Skill хранит проверенный способ работы, а память сохраняет подтверждённые знания для следующих задач.</p>
       <div class="actions">${btn("ux_demo","Попробовать без API")}</div>`,
    `<h2>Подключите поставщика</h2><p>Выберите готовый профиль ИИШКО Gateway или укажите свой OpenAI-compatible Base URL. После сохранения ключ будет скрыт.</p>
      ${p?`<p>Профиль сохранён · ${esc(p.label)}</p>`:""}${providerButton}`,
    `<h2>Получите каталог</h2><p>${p?`Обнаружено моделей: ${detected}. Каталог запрашивается только после подтверждения.`:"Сначала сохраните профиль на предыдущем шаге."}</p>${providerButton}`,
    `<h2>Разрешите подходящие модели</h2><p>${allowed? `Разрешено моделей: ${allowed}.`:"Выберите доступные модели в каталоге."} Укажите сценарии, тариф и лимиты. Проверьте условия поставщика.</p>${providerButton}`,
    `<h2>Подготовьте быструю диагностику</h2><p>Быстрый режим готовит два независимых задания с верхней оценкой расходов. Каждый запрос подтверждается отдельно.</p>${providerButton}
      ${setup.diagnostic?btn("pm_diag_open","Открыть подготовленную диагностику",setup.diagnostic):""}`,
    `<h2>Выберите направление развития</h2><label class="inputlabel">Специалист<select id="setup-role">${options(developmentChoices,setup.role)}</select></label>
      ${setup.demo?btn("ux_demo_run","Открыть упражнение на имитаторе"):""}`,
    `<h2>Первая учебная программа</h2><p>${esc(role)} · сформируйте план и проверьте бюджет перед утверждением.</p>
      ${setup.demo?"<p>Для полной программы с независимым экзаменом и переносом потребуются отдельные модельные профили.</p>":""}
      ${setup.session?btn("ux_session","Открыть созданную программу",setup.session):btn("ux_setup_program","Предложить учебный план")}`,
    `<h2>Центр управления</h2><p>Из обзора можно поставить поручение, проверить расходы и открыть очередь подтверждений.</p>`
  ];
  return heading("Первоначальная настройка",setup.demo?"Демонстрация · встроенный имитатор":"Продолжите с сохранённого шага в этом браузере.")+
    `<div class="setup-body">${panel(`<ol class="setup-steps">${setupLabels.map((s,i)=>`<li><button type="button" data-op="ux_step" data-id="${i}" ${setup.step===i?'aria-current="step"':""}>${i+1}. ${s}</button></li>`).join("")}</ol>`)}
    ${panel(content[setup.step]+`<div class="actions">${setup.step?btn("ux_step","Назад",setup.step-1):""}${setup.step<7?btn("ux_step","Далее",setup.step+1):btn("ux_finish","Открыть обзор")}</div>`)}</div>`;
}

function orchestratorPage(){
  const scenarios={"":"Выберите поддерживаемый сценарий",documents:"Проверка комплекта DOCX",tool:"Задача для одного инструмента",
    dynamic:"Динамический граф",training:"Программа обучения",diagnostic:"Диагностика модели",selfdev:"Учебная проверка улучшения"};
  const projects=[...new Set(state.workspaces.map(w=>w.project))];
  return heading("Оркестратор","Сформулируйте цель, выберите сценарий и проверьте предложенный план.")+
    `<div class="grid">${panel(`<form id="orchestrator-form">
      <h2>Новое поручение</h2>
      ${formField("Что нужно сделать?",`<textarea required name="goal" maxlength="2400" placeholder="Например, сверьте реквизиты в комплекте документов">${esc(assistantDraft.goal)}</textarea>`)}
      ${formField("Проект",`<input name="project" list="project-options" maxlength="100" required value="${esc(assistantDraft.project)}"><datalist id="project-options">${projects.map(n=>`<option value="${esc(n)}"></option>`).join("")}</datalist>`)}
      ${formField("Сценарий",`<select name="scenario">${options(scenarios,assistantDraft.scenario)}</select>`)}
      <p class="notice">Выбор сценария определяет доступные операции. Файлы загружаются в созданное рабочее пространство.</p>
      <button class="action">Подготовить поручение</button>
    </form>`)}
    ${panel(`<h2>Последние поручения</h2>${state.workspaces.slice(0,6).map(w=>`<div class="list-line"><div><strong>${esc(w.goal)}</strong><small>${esc(w.project)} · ${esc(workspaceStatus[w.status])}</small></div>${btn("ws_open","Открыть",w.id)}</div>`).join("")||empty("Созданные поручения появятся здесь.")}${buttonLink("workspaces","Все рабочие пространства")}`)}
    </div>`;
}

const approvalTypes = {
  programs:["Утвердить учебную программу","Проверьте цель, роли и пределы. Без утверждения программа останется черновиком.","ux_session"],
  training:["Учебный этап или методика","Откройте точный шаг. Без согласия запрос или публикация результата останутся в очереди.","ux_session"],
  diagnostics:["Диагностический вызов","Проверьте число запросов и оценку затрат. Неподтверждённое задание остаётся подготовленным.","pm_diag_open"],
  plans:["План поручения","Проверьте исполнителей, этапы и входные данные. Выполнение ждёт утверждения.","ws_open"],
  requests:["Модельный запрос","Проверьте адрес, тело и бюджет. Без отдельного решения вызов не отправится.","ws_open"],
  documents:["Изменения документов","Сверьте источники и предлагаемые изменения. Правки или выдача результата ждут решения.","ws_open"],
  skills:["Проверенный Skill","Просмотрите версию и заключение экзамена. Текущий навык действует до активации новой версии.","ux_skill"],
  tools:["Проверенный инструмент","Откройте отчёт песочницы. Пока решение не принято, действующая версия инструмента сохраняется.","ux_skill"],
};
function approvalPage() {
  const rows=approvalData?Object.entries(approvalData).flatMap(([kind,list])=>list.map(x=>{
    const [title,why,action]=approvalTypes[kind];
    const label=kind==="skills"?state.roles[x.label]?.name||x.label:x.label;
    return `<div class="list-line"><div><strong>${esc(title)} · ${esc(label)}</strong><p>${esc(why)}</p></div>${btn(action,"Открыть",x.id)}</div>`;
  })):[];
  const warnings=state.provider_manager.providers.filter(p=>p.blocked||["rate_limit","upstream_unavailable","catalog_invalid_or_unreachable","catalog_partial","catalog_invalid_entries"].includes(p.health));
  const interrupted=[...state.workspaces,...state.teams].filter(x=>["stopped","failed","expired"].includes(x.status)).slice(0,10);
  return heading("Подтверждения","Открывайте каждое решение в его исходном контексте.")+panel(
    rows.join("")||empty(approvalData?"Ожидающих действий пока нет.":"Очередь загружается…"))+
    `<section class="section">${panel(`<h2>Предупреждения</h2>
      ${warnings.map(p=>`<div class="list-line"><div><strong>${esc(p.label)} · ${esc(dmStatus(p.blocked||p.health))}</strong><p>${["unknown_outcome","response_model_mismatch"].includes(p.blocked)?"Сверьте исход и списание в кабинете поставщика перед возобновлением.":"Проверьте состояние аккаунта и его ограничения."}</p></div>${btn("pm_open","Открыть",p.id)}</div>`).join("")}
      ${interrupted.map(t=>`<div class="list-line"><div><strong>${esc(t.goal)}</strong><p>${esc(workspaceStatus[t.status])}</p></div>${btn(t.strategy==="workspace"?"ws_open":"team_open","Открыть",t.id)}</div>`).join("")}
      ${!warnings.length&&!interrupted.length?empty("Активных предупреждений в показанной истории нет."):""}
    `)}</section>`;
}
const ledgerGroups={providers:"Поставщики",models:"Модели",projects:"Проекты",sessions:"Сессии"};
function resourcesPage(){
  const data=resourceData;
  if(!data)return heading("Расходы и лимиты")+panel('<p role="status">Загрузка журнала расходов…</p>');
  const metric=(name,r,cap)=>panel(`<h2>${name}</h2><div class="metric">${money(r.estimate)}</div>
     <p>Оценка резерва в учёте · ${money(r.reserve)} · Остаток денежного лимита ${money(Math.max(0,cap-r.estimate))}</p>
     <p>${showNumber(r.calls)} вызовов · ${showNumber(r.reported_tokens)} токенов по отчётам · ${showNumber(r.reserved_tokens)} токенов в учёте по резерву</p>
     <p>Вызовы с неизвестным исходом: ${showNumber(r.unknown)}</p>`);
  const ledger=data.groups[resourceGroup];
  return heading("Расходы и лимиты",`Период ${data.period}. Стоимость в системе оценочная. Подтверждённое списание проверяйте у поставщика.`)+
    `<div class="dashboard-columns">${metric("Сегодня",data.day,data.daily_micro)}${metric("Этот месяц",data.month,data.monthly_micro)}</div>
     <section class="section">${panel(formField("Группировка за месяц",`<select id="resource-group">${options(ledgerGroups,resourceGroup)}</select>`)+
     (ledger.length?`<div class="scrolltable" tabindex="0" role="region" aria-label="Таблица расходов"><table><thead><tr><th>Источник</th><th>Вызовы</th><th>Токены</th><th>Оценка</th><th>Резерв</th><th>Неизвестный исход</th></tr></thead><tbody>
       ${ledger.map(r=>`<tr><th scope="row">${esc(r.label)}</th><td>${r.calls}</td><td>${showNumber(r.tokens)}</td><td>${money(r.estimate)}</td><td>${money(r.reserve)}</td><td>${r.unknown}</td></tr>`).join("")}</tbody></table></div>`:empty("В этой группе пока нет модельных запросов."))+
     `<p>Дневной лимит установки · ${showNumber(data.daily_tokens)} токенов. Остаток по учёту · ${showNumber(Math.max(0,data.daily_tokens-data.day.tokens))}.</p>
     ${data.project_caps.length?`<details><summary>Месячные лимиты проектов</summary><ul>${data.project_caps.map(x=>`<li>${esc(x.project)} · ${money(x.monthly_micro)}</li>`).join("")}</ul></details>`:""}
     <div class="actions">${btn("cc_budget","Ограничить расходы проекта")}${buttonLink("models","Лимиты поставщиков")}</div>`
    )}</section>`;
}

function competencePage(){
  const scored=state.competencies.filter(x=>!selectedModel||x.model===selectedModel);
  const names=Object.fromEntries(Object.entries(state.models).map(([k,v])=>[k,v.label]));
  return heading("Карта компетенций","Экзамены сгруппированы по специалисту, профилю и уровню. Смотрите историю и происхождение оценки.")+
    panel(formField("Профиль модели",`<select id="competence-model">${options({"":"Все профили",...names},selectedModel)}</select>`)+
    (scored.length?`<div class="scrolltable" tabindex="0" role="region" aria-label="Результаты экзаменов"><table><thead><tr><th>Специалист</th><th>Модель</th><th>Уровень</th><th>Сдано / выборка</th><th>Ошибки рубрики</th><th>Происхождение</th></tr></thead><tbody>
      ${scored.map(r=>`<tr><th scope="row">${roleTitle(r.role)}</th><td>${esc(r.label)}<small>${esc(r.revision||"Версия не записана")}</small></td><td>${r.level}</td><td>${r.passed}/${r.attempts}</td><td>${r.rubric_errors}</td><td>${esc({model:"Модель",simulator:"Имитатор",fixture:"Фикстура"}[r.evidence]||"Исторический профиль")}
      ${r.revision && state.models[r.model]?.revision!==r.revision?" · прежняя ревизия":""}</td></tr>`).join("")}</tbody></table></div>`:empty("По выбранным условиям измерений пока нет."))+
    `<div class="link-grid">${buttonLink("exams","Сравнить до и после")}${buttonLink("control","Учебные программы")}</div>`);
}
async function openDossier(id){
  const r=state.roles[id];
  if(!r)return;
  const report=await api("/api/control-center/agents/"+encodeURIComponent(id));
  const memory=state.memory.filter(m=>m.status==="verified"&&(m.scope==="collective"||m.scope==="individual"&&m.owner===id));
  const skills=state.skills.filter(s=>s.role===id&&s.active);
  const usedModels=[...new Set(state.runs.filter(run=>run.role===id).map(run=>run.label))];
  const tools=skills.flatMap(s=>JSON.parse(s.tools));
  dialog.querySelector("h2").textContent=r.name;
  document.querySelector("#record").innerHTML=`<p>${esc(r.focus)} · ${esc(state.programs[id].goal)}</p>
     <h3>Квалификационные измерения</h3>${report.cells.length?report.cells.map(c=>`<div class="list-line"><div>${esc(state.modules[id][c.module])} · ${esc(controlCompetence[c.state])}<small>${c.passed}/${c.independent} · ${c.kind==="fixture"?"Фикстура":"Измерения модели"}</small>${c.recommendation?`<p>${esc(c.recommendation)}</p>`:""}</div></div>`).join(""):empty("В управляемом цикле подтверждённых измерений пока нет.")}
     <h3>Применённые модели</h3><p>${esc(usedModels.join(", ")||"В доступной истории запусков пока нет.")}</p>
     <h3>Активные Skills и инструменты</h3><p>${esc(skills.map(s=>"v"+s.version+" · "+s.method).join(" / ")||"Активных навыков пока нет.")}</p><p>${esc([...new Set(tools)].join(", "))}</p>
     <details><summary>Индивидуальные знания и коллективная память (${memory.length})</summary><ul>${memory.slice(0,30).map(m=>`<li>${esc(scopes[m.scope])} · ${esc(m.body)}</li>`).join("")}</ul></details>
     <div class="link-grid">${btn("profile","Профиль и диагностика",id)}${btn("cc_agent","История специалиста",id)}${btn("study","К занятию",id)}</div>`;
  if(!dialog.open)dialog.showModal();
}

async function uxAction(op,id) {
  if(op==="ux_step")markSetup({step:Number(id)});
  if(op==="ux_finish"){markSetup({finished:true});location.hash="home";return;}
  if(op==="ux_demo")markSetup({demo:true,step:5});
  if(op==="ux_demo_run")return setupRun({role:setup.role||"planner",model:"simulator",job_role:"executor",
    module:"base",level:1,project:"Демонстрация"});
  if(op==="ux_setup_program"){
    const notes={spec:setup.demo?{models:["simulator"],synthetic:true,research:true,max_calls:7}:{max_calls:7},
      direction:setupDirections[setup.role]||"engineering",goal:"Подготовить специалиста · "+developmentChoices[setup.role],
      units:[{role:setup.role}]};
    return controlEditor(null,notes);
  }
  if(op==="ux_session"){
    openTraining=await api("/api/control-center/"+encodeURIComponent(id));
    if(page()!=="control")location.hash="control";else render();
    return;
  }
  if(op==="ux_skill"){location.hash="skills";return;}
  if(op==="ux_dossier")return openDossier(id);
  render();
  if(op==="ux_step"||op==="ux_demo")document.querySelector(".setup-steps button[aria-current]")?.focus();
}

function showNotice(error,isError=false){
  const message=error?.message||String(error);
  feedback.textContent=message;
  feedback.dataset.error=String(isError);
  if(isError&&dialog.open){
    const detail=document.querySelector("#record");
    let notice=detail.querySelector(":scope > .dialog-feedback");
    if(!notice){notice=document.createElement("p");notice.className="notice dialog-feedback";notice.setAttribute("role","alert");detail.prepend(notice);}
    notice.textContent=message;
  }
}

function applyTheme(theme) {
  document.documentElement.dataset.theme=theme;
  document.querySelector("#theme").textContent=theme==="dark"?"Светлая тема":"Тёмная тема";
  document.querySelector('meta[name=theme-color]').content=theme==="dark"?"#111b2c":"#17253a";
}
function toggleMenu(open) {
  document.querySelector("#sidebar").dataset.open=String(open);
  document.querySelector("#menu-toggle").setAttribute("aria-expanded",String(open));
}
function initExperience(){
  document.querySelector("#menu").innerHTML=Object.entries(navigation).map(([id,[label,icon]])=>
    `<a data-group="${id}" href="#${id==="system"?"approvals":id}"><span class="nav-icon" aria-hidden="true">${icon}</span>${label}</a>`).join("");
  const theme=preferences.get("theme",matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");
  applyTheme(theme==="dark"?"dark":"light");
  document.querySelector("#theme").onclick=()=>{
    const next=document.documentElement.dataset.theme==="dark"?"light":"dark";
    preferences.set("theme",next);
    applyTheme(next);
  };
  document.querySelector(".skip").onclick=e=>{
    e.preventDefault();
    document.querySelector("#content").focus();
  };
  document.querySelector("#menu-toggle").onclick=e=>{
    const open=e.currentTarget.getAttribute("aria-expanded")!=="true";
    toggleMenu(open);
    if(open)document.querySelector("#menu a").focus();
  };
  document.addEventListener("keydown",e=>{
    if(e.key==="Escape"&&document.querySelector("#menu-toggle").getAttribute("aria-expanded")==="true"){
      toggleMenu(false);
      document.querySelector("#menu-toggle").focus();
    }
  });
  app.addEventListener("change",e=>{
    const action={
      "setup-role":()=>markSetup({role:e.target.value}),
      "resource-group":()=>{resourceGroup=e.target.value;render();},
      "competence-model":()=>{selectedModel=e.target.value;render();},
      "knowledge-scope":()=>{knowledgeScope=e.target.value;render();},
    }[e.target.id];
    if(action){action();document.getElementById(e.target.id)?.focus();}
  });
  app.addEventListener("input",e=>{
    if(e.target.closest("#orchestrator-form")&&Object.hasOwn(assistantDraft,e.target.name))assistantDraft[e.target.name]=e.target.value;
    for(const [id,set] of [["workspace-filter",v=>{workFilter=v;}],["knowledge-filter",v=>{knowledgeFilter=v;}]]) {
      if(e.target.id!==id)continue;
      set(e.target.value);
      render();
      document.getElementById(id)?.focus();
    }
  });
  app.addEventListener("submit",e=>{
    if(e.target.id!=="orchestrator-form")return;
    e.preventDefault();
    const draft=Object.fromEntries(new FormData(e.target));
    assistantDraft=draft;
    if(!draft.scenario){
      showNotice("Выберите поддерживаемый сценарий. Свободный диалог и произвольное выполнение для этой цели недоступны.",true);
      e.target.elements.scenario.focus();
      return;
    }
    if(draft.scenario==="training"){
      return controlEditor(null,{goal:draft.goal.slice(0,600),project:draft.project});
    }
    if(["diagnostic","selfdev"].includes(draft.scenario)){
      form.project=draft.project;
      location.hash=draft.scenario==="diagnostic"?"models":"selfdev";
      return;
    }
    Promise.resolve(workspaceAction("ws_new",null,draft)).catch(err=>showNotice(err,true));
  });
}
