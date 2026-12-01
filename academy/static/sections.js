
const sections = {home:"Главная",models:"Модели и API",agents:"Агенты",control:"Управление обучением",center:"AI Academy",programs:"Учебные программы",exams:"Экзамены",knowledge:"База знаний",skills:"Skills",journal:"Журнал событий",settings:"Настройки и ограничения",selfdev:"Self-Development",teams:"Команды",workspaces:"Рабочие пространства"};
const categories = {strategy:"Стратегия",template:"Шаблон",program_skill:"Описание программного Skill",knowledge:"Знание",method:"Методика",error:"Ошибка",instruction:"Инструкция",experiment:"Эксперимент",model:"Особенность модели",tool:"Инструмент"};
const scopes = {individual:"Индивидуальная",collective:"Коллективная",project:"Проектная"};
const verdicts = {pending:"На проверке", verified:"Проверено", rejected:"Отклонено"};
const levels = {1:"Базовый",2:"Архивные записи",3:"Ограниченная выборка"};
const roleTitle = key => esc(state.roles[key]?.name || key);
const heading = (name,sub="") => `<div class="pagehead"><h1>${esc(name)}</h1>${sub ? `<p>${esc(sub)}</p>`:""}</div>`;
const panel = body => `<section class="panel">${body}</section>`;
const grid = items => `<div class="skillgrid">${items.join("")}</div>`;
const btn = (action,label,id="") => `<button type="button" data-op="${action}" data-id="${esc(id)}">${esc(label)}</button>`;
const formField = (label,input) => `<label class="inputlabel">${label}${input}</label>`;
const pill = text => `<span class="state">${esc(text)}</span>`;
let skillQuery = "";
function homepage(){
  const done = Object.values(state.counts).reduce((a,b)=>a+b,0);
  return heading("AI Ферма","Персональная учебная платформа")+
    grid([["Занятий",done,"journal"],["Специалистов",Object.keys(state.roles).length,"agents"],["Контрольных пар",state.comparisons.filter(p=>p.followup).length,"exams"]].map(([name,n,url])=>panel(`<div class="metric">${n}</div><a href="#${url}">${name}</a>`)))+
    `<div class="grid section">${panel(`<h2>Учебный цикл</h2><p>Снимите базовый замер, пройдите практику и экзамен. После утверждения навыка повторите контрольное задание.</p><a class="historylink" href="#center">Открыть AI Academy</a>`)}${panel(`<h2>Состояние</h2><p>${state.paused?"Все учебные запуски остановлены.":"Доступен ручной запуск одного занятия."}</p><a class="historylink" href="#settings">Управление запусками</a>`)}</div><div class="section">${panel("<h2>Последние занятия</h2>"+rows(state.runs.slice(0,3)))}</div>`;
}
function modelPage(){
  return heading(sections.models)+grid(Object.entries(state.models).map(([id,m])=>{
    const l=state.limits[id];
    return panel(`<h2>${esc(m.label)}</h2>${pill(m.enabled?"Доступен":"Ожидает разрешения")}<p>${esc(m.kind)} · ${esc(m.capabilities.join(", "))}</p><p>${m.model_roles.map(role=>esc(modelRoleNames[role])).join(", ")}<br>Версия · ${esc(m.revision)} · ${esc(m.evidence)}</p>${l?`<p>Токены за сутки ${l.used} / ${l.daily}<br>Ответ до ${l.output} токенов · до ${l.timeout} с<br>Минимальный интервал ${l.interval} с${l.money_limit?`<br>Резерв USD ${(l.money_used/1e6).toFixed(6)} / ${l.money_limit/1e6}`:""}</p>${l.cooldown?`<p>Следующий вызов доступен с ${date(l.cooldown)}</p>`:""}`:"<p>Локальный алгоритм · 0 токенов API</p>"}`);
  }));
}
function agentPage(programs){
  return heading(programs?sections.programs:sections.agents)+grid(Object.entries(state.roles).map(([id,r])=>{
    const p=state.programs[id], scores=state.competencies.filter(s=>s.role===id);
    return panel(`<small>${esc(r.focus)}</small><h2>${esc(r.name)}</h2><strong>${esc(r.lesson)}</strong><p>${esc(p.goal)}</p><p>Уровень ${p.level} · ${esc(levels[p.level])}</p>${programs?btn("program","Изменить программу",id):scores.length?scores.map(s=>`<p class="meta">${esc(s.label)} · уровень ${s.level} · экзамены ${s.passed}/${s.attempts}</p>`).join(""):"<p class='meta'>Экзамены ещё не пройдены.</p>"} ${btn("study","К занятию",id)} ${btn("profile","Профиль и диагностика",id)}`);
  }));
}
function examPage(){
  const names={quality:"Точность отбора, % (F1)",errors:"Нарушенные критерии",requirements:"Соблюдено критериев из 3",tokens:"Учтено токенов",seconds:"Время, с",corrections:"Правок до эталона",independent:"Независимая проверка (0/1)"};
  const pairs=state.comparisons.map(p=>{
    const a=JSON.parse(p.before_metrics), b=JSON.parse(p.after_metrics);
    a.tokens=p.before_tokens;
    if(b)b.tokens=p.after_tokens;
    const table=Object.entries(names).map(([k,n])=>`<tr><th scope="row">${n}</th><td>${a[k]}</td><td>${b?b[k]:"—"}</td></tr>`).join("");
    return panel(`<h2>${roleTitle(p.role)}</h2><small>${esc(p.label)} · уровень ${p.level} · ${esc(p.baseline.slice(0,8))}</small><table><thead><tr><th>Показатель</th><th>До</th><th>После</th></tr></thead><tbody>${table}</tbody></table>${b?`<p>${{same:"Качество на этой паре не изменилось.",improved:"Качество на этой паре выросло.",declined:"Качество на этой паре снизилось.",mixed:"Часть критериев улучшилась, часть ухудшилась."}[p.verdict]}</p>`:btn("followup","Открыть повторный замер",p.baseline)}<small>Токены до / после · ${esc(p.before_meter)} / ${esc(p.after_meter || "—")}</small>`);
  });
  return heading(sections.exams,"Контрольные наборы отделены от учебных. Каждая пара использует одинаковый вход и модель.")+
    panel(`<h2>Контрольные замеры</h2>${btn("baseline","Открыть базовый замер")} <a href="#center">К практическому экзамену</a>`)+`<div class="section">${pairs.length?grid(pairs):panel("Пока нет базовых замеров.")}</div>`;
}
function skillsPage(){
  const list=state.skills.filter(s=>(s.method+" "+state.roles[s.role].name+" "+s.label).toLowerCase().includes(skillQuery.toLowerCase()));
  return heading(sections.skills)+formField("Поиск по роли, модели или инструкции",`<input id="skills-filter" value="${esc(skillQuery)}" type="search">`)+grid(list.map(s=>panel(`<small>${roleTitle(s.role)} · #${s.id} · v${s.version}</small><h2>${esc(state.roles[s.role].lesson)}</h2>${pill(s.active?"Активен":s.verified_run?"Проверен":"Черновик")}<p>${esc(s.method)}</p><small>${esc(s.label)}<br>Инструменты · ${esc(JSON.parse(s.tools).join(", "))}<br>Разрешения · ${esc(JSON.parse(s.permissions).join(", "))}</small><div class="actions">${s.verified_run&&!s.active?btn("activate","Активировать эту версию",s.id):""}${!s.verified_run?btn("test_skill","Открыть экзамен",s.id):""}${btn("revise_skill","Новая версия",s.id)}<button data-record="${esc(s.verified_run||s.created_run)}">Источник</button></div>`)))+(!list.length?panel("Подходящих навыков пока нет."):"");
}
function memoryPage(){
  return heading(sections.knowledge)+btn("memory","Предложить запись")+`<div class="skillgrid section">`+state.memory.map(m=>panel(`<small>#${m.id} · v${m.version} · ${esc(categories[m.category])}</small><h2>${esc(scopes[m.scope])}</h2>${pill(verdicts[m.status])}<p>${esc(m.body)}</p><small>${roleTitle(m.owner)}<br>Источник · ${esc(m.origin)}<br>${esc(m.checked_by||"Ожидает рецензии")}</small><div class="actions">${m.status==="pending"?btn("review","Проверить запись",m.id):""}${btn("memory","Новая версия",m.id)}</div>`)).join("")+(!state.memory.length?panel("Записи появятся после практики или ручного добавления."):"")+"</div>";
}
function settingsPage(){
  const b=state.budget;
  return heading(sections.settings)+grid([panel(`<h2>Ручные сессии</h2>${pill(state.paused?"Остановлены":"Разрешены")}<p>Один вызов за раз. Остановка прерывает локальный процесс модели или HTTP-клиента и блокирует следующие запуски до ручного возобновления.</p>${btn(state.paused?"resume":"pause",state.paused?"Возобновить запуски":"Остановить все запуски")}`),panel(`<h2>Лимиты установки</h2><p>Дневной бюджет · ${b.limit}<br>Ответ · до ${b.output} токенов<br>Сессия · до ${b.timeout} секунд<br>API · 08:00–22:00 · ${esc(b.timezone)}</p><p>Параметры задаются в .env. Настройки отдельных API доступны в реестре моделей.</p><a href="#models">Модели и API</a>`)]);
}
function journalPage(){
  return heading(sections.journal)+panel("<h2>История занятий</h2>"+rows(state.runs))+`<div class="section">${panel("<h2>Последние 100 событий</h2>"+(state.events.map(e=>`<p><small>${date(e.at)} · ${esc(e.kind)}</small><br>${esc(e.detail)}</p>`).join("")||"Событий пока нет."))}</div>`;
}
function editor(op,fields,extra={}){
  const dlg=document.querySelector("#editor");
  dlg.querySelector("h2").textContent={program:"Учебная программа",cc_plan:"Создать учебную программу",cc_budget:"Месячный бюджет проекта",pm_new:"Новый поставщик API",pm_edit:"Настройки поставщика",pm_model:"Параметры модели",pm_manual:"Модель вручную",pm_diagnostic:"Подготовка диагностики",ws_new:"Пользовательское поручение",ws_upload:"Загрузка исходников",ws_plan:"План работы",ws_dyn_draft:"Динамический план",ws_bundle_plan:"Схема комплекта DOCX",ws_bundle_search:"Поиск по комплекту",ws_bundle_accept:"Профессиональная проверка",team_new:"Новая команда",team_decide:"Решение оператора",selfdev_design:"Подготовка патча",selfdev_decide:"Решение оператора",memory:"Версия записи",review:"Решение рецензента",revise_skill:"Новая версия навыка",tool_draft:"Черновик инструмента",tool_run:"Сравнение текстов",tool_design:"Подготовка программы моделью",source_propose:"Предложение по исходнику",series:"Создать серию",license:"Разрешения на использование"}[op];
  const f=dlg.querySelector("form");
  f.innerHTML=fields+'<button class="action">Сохранить</button>';
  if(op==="series")f.elements.role.onchange=()=>{f.elements.module.innerHTML=options(state.modules[f.elements.role.value],"base");};
  f.onsubmit=async event=>{
    event.preventDefault();
    const params={...extra,...Object.fromEntries(new FormData(f))};
    if(op==="program"||op==="series")params.level=Number(params.level);
    if(op==="series"){params.models=new FormData(f).getAll("models"); params.size=Number(params.size); if(params.tool_version)params.tool_version=Number(params.tool_version); else delete params.tool_version; if(params.candidate && params.design==="transfer")params.candidate=Number(params.candidate); else delete params.candidate;}
    if(op==="license")params.uses=new FormData(f).getAll("uses");
    const submit=f.querySelector("button");
    if(submit.disabled)return;
    submit.disabled=true;
    try {
      if(op==="tool_draft"){params.code=JSON.parse(params.program);delete params.program;}
      if(op==="tool_run"){
        const result=await factoryRequest("/api/tools/run",{version:params.version,input:{before:params.before,after:params.after}});
        dlg.querySelector("output").textContent=`Добавлено ${result.output.added} · удалено ${result.output.removed}`;
        return;
      }
      if(op==="tool_design")await generateTool(params); else if(op.startsWith("cc_"))await controlSubmit(op,params,f); else if(op.startsWith("pm_"))await providerSubmit(op,params); else if(op.startsWith("ws_"))await workspaceSubmit(op,params); else if(op.startsWith("team_"))await teamSubmit(op,params); else if(op.startsWith("selfdev_"))await selfdevSubmit(op,params); else await mutate(op,params); if(op==="program"&&params.role===form.role)form.level=params.level; dlg.close(); } catch(err){dlg.querySelector("output").textContent=err.message;} finally {submit.disabled=false;}
  };
  dlg.querySelector("output").textContent="";
  dlg.showModal();
}
async function mutate(op,params={}){
  await api("/api/actions/"+op,{method:"POST",headers:{"Content-Type":"application/json","X-Academy-Request":"manual"},body:JSON.stringify(params)});
  await refresh();
  feedback.textContent="Изменения сохранены.";
}
function setupRun(params) {
  if(params.model && !state.models[params.model])throw new Error("Профиль модели этого запуска отсутствует в текущем реестре.");
  Object.assign(form,{mode:"practice",tool:null,baseline:null,retry_of:null,skill_id:null},params);
  if(!state.models[form.model].model_roles.includes(form.job_role))form.job_role=state.models[form.model].model_roles[0];
  retry=null;
  if(dialog.open)dialog.close();
  location.hash="center";
  render();
}
async function operate(op,id){
  if(op.startsWith("cc_"))return controlAction(op,id);
  if(op.startsWith("pm_"))return providerAction(op,id);
  if(op.startsWith("ws_"))return workspaceAction(op,id);
  if(op.startsWith("team_"))return teamAction(op,id);
  if(op.startsWith("selfdev_"))return selfdevAction(op,id);
  if(op.startsWith("tool_")||op==="source_view")return factoryAction(op,id);
  if(["profile","adapt","series","license","trial","freeze"].includes(op))return engineAction(op,id);
  if(op==="study")return setupRun({role:id,level:state.programs[id].level,module:state.programs[id].module});
  if(op==="baseline")return setupRun({mode:op});
  if(op==="test_skill"){
    const s=state.skills.find(s=>s.id===Number(id));
    const origin=await api("/api/runs/"+s.created_run);
    return setupRun({role:s.role,model:state.models[origin.model]?origin.model:form.model,module:s.module,level:origin.level,skill_id:s.id,mode:"exam"});
  }
  if(op==="followup"){
    const p=state.comparisons.find(p=>p.baseline===id);
    return setupRun({role:p.role,level:p.level,module:p.module||"base",project:p.project,model:p.model,mode:op,baseline:id});
  }
  if(op==="retry"){
    const r=await api("/api/runs/"+id);
    return setupRun({role:r.role,model:r.model,level:r.level,module:r.module,project:r.project,retry_of:id});
  }
  if(op==="program"){
    const p=state.programs[id];
    return editor(op,formField("Цель",`<textarea name="goal" required maxlength="240">${esc(p.goal)}</textarea>`)+formField("Модуль",`<select name="module">${options(state.modules[id],p.module)}</select>`)+formField("Текущий уровень",`<select name="level">${options(levels,p.level)}</select>`),{role:id});
  }
  if(op==="memory"){
    const m=state.memory.find(m=>m.id===Number(id));
    return editor(op,formField("Ключ утверждения (по желанию)",`<input name="claim_key" maxlength="120" value="${esc(m?.claim_key||"")}">`)+formField("Тип",`<select name="category">${options(categories,m?.category||"knowledge")}</select>`)+formField("Область",`<select name="scope">${options(scopes,m?.scope||"individual")}</select>`)+formField("Код роли или имя проекта (для коллективной можно оставить пустым)",`<input name="owner" list="role-codes" value="${esc(m?.owner??form.role)}"><datalist id="role-codes">${Object.entries(state.roles).map(([id,r])=>`<option value="${id}">${esc(r.name)}</option>`).join("")}</datalist>`)+formField("Запись",`<textarea required name="body" maxlength="800">${esc(m?.body||"")}</textarea>`)+formField("Источник",`<input required maxlength="240" name="origin" value="${esc(m?.origin||"")}">`),{previous:m?.id});
  }
  if(op==="review")return editor(op,formField("Решение",'<select name="verdict"><option value="verified">Подтвердить</option><option value="rejected">Отклонить</option></select>')+formField("Основание проверки",'<input required maxlength="240" name="evidence">'),{id:Number(id)});
  if(op==="revise_skill"){
    const s=state.skills.find(s=>s.id===Number(id));
    return editor(op,formField("Методика",`<textarea required maxlength="800" name="method">${esc(s.method)}</textarea>`),{id:s.id});
  }
  await mutate(op,id?{id:Number(id)}:{});
}

