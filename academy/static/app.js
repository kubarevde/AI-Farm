
const app = document.querySelector("#app");
const feedback = document.querySelector("#feedback");
const dialog = document.querySelector("#detail");
const labels = {passed:"Сдано", failed:"Не сдано", running:"В работе", error:"Ошибка API", interrupted:"Прервано", stopped:"Остановлено"};
const modes = {cycle:"Этап учебной программы",dynamic:"Динамическое поручение",workspace_plan:"План поручения",team:"Команда",selfdev:"Self-Development",factory_design:"Проект программы",diagnostic:"Диагностика",trial:"Испытание",practice:"Практика", exam:"Экзамен",baseline:"Базовый замер",followup:"Замер после обучения"};
const form = {tool:null,module:"base",job_role:"executor",role:"planner", mode:"practice", model:"simulator",level:1,project:"AI Academy",baseline:null,retry_of:null,skill_id:null};
let state;
let busy = false;
let retry = null;

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function newRunId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, b => b.toString(16).padStart(2,"0")).join("");
  return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join("-");
}
function page() {
  const name = location.hash.slice(1);
  return Object.hasOwn(sections,name)||["setup","orchestrator","approvals","resources","competencies","system"].includes(name) ? name : "home";
}
function date(value) {
  return new Intl.DateTimeFormat("ru-RU",{dateStyle:"short",timeStyle:"short",timeZone:state.budget.timezone}).format(new Date(value));
}
async function api(url, options) {
  const response = await fetch(url, options);
  const data = await response.json().catch(()=>({}));
  if (!response.ok) {
    const explanation={401:"Откройте панель с учётной записью оператора.",413:"Размер файла или запроса превышает лимит.",429:"Поставщик ограничил частоту. Проверьте паузу в разделе «Модели и API».",503:"Поставщик временно недоступен. Проверьте его состояние."};
    const error = new Error(data.error || explanation[response.status] || "Запрос не выполнен. Проверьте состояние и журнал.");
    error.status = response.status;
    throw error;
  }
  return data;
}
function statusChip(status) {
  return `<span class="state ${esc(status)}">${esc(labels[status])}</span>`;
}
function rows(items) {
  if (!items.length) return '<p class="empty">Здесь появятся результаты первого занятия.</p>';
  return items.map(r => `<div class="row"><div><strong>${esc(state.roles[r.role].lesson)}</strong> · ${esc(modes[r.mode])}<div class="meta">${esc(r.label)} · ${date(r.started)}</div>${statusChip(r.status)}</div><button data-record="${esc(r.id)}">Подробнее</button></div>`).join("");
}
function options(items, selected) {
  return Object.entries(items).map(([key,label]) => `<option value="${esc(key)}" ${key === String(selected) ? "selected" : ""}>${esc(label)}</option>`).join("");
}
function fields() {
  const r = state.roles[form.role];
  return `<section class="session"><h2>Новое занятие</h2><form id="session"><div class="fields">
    <div class="wide"><label for="role">Специалист</label><select name="role" id="role">${options(Object.fromEntries(Object.entries(state.roles).map(([k,v])=>[k,v.name])),form.role)}</select></div>
    ${studyOptions()}<div><label for="mode">Формат</label><select name="mode" id="mode">${options(Object.fromEntries(Object.entries(modes).filter(([k])=>!["cycle","trial","factory_design","selfdev","team","workspace_plan","dynamic"].includes(k))),form.mode)}</select></div>
    <div><label for="model">Модель</label><select name="model" id="model">${options(Object.fromEntries(Object.entries(state.models).map(([k,v])=>[k,v.label])),form.model)}</select></div>
    <div><label for="level">Уровень</label><select name="level" id="level">${options(levels,form.level)}</select></div>
    <div><label for="project">Проект памяти</label><input id="project" name="project" maxlength="100" value="${esc(form.project)}"></div>
    </div>${form.module==="revision"&&form.mode==="practice"&&state.tools.some(t=>t.active)?`<label class="choice"><input name="tool" type="checkbox" ${form.tool?"checked":""}>Использовать активный инструмент сравнения</label>`:""}${form.mode==="followup" ? '<p>Базовый замер · '+esc(form.baseline?.slice(0,8)||"выберите пару в разделе «Экзамены»")+'</p>' : ""}${form.retry_of?'<p>Повтор задания · '+esc(form.retry_of.slice(0,8))+'</p>':""}<div class="brief"><strong>${esc(r.lesson)}</strong><p>${esc(r.rule)}</p></div>
    <button class="action" ${busy || state.paused ? "disabled" : ""}>${busy ? "Занятие выполняется…" : state.paused ? "Запуски остановлены" : "Начать · "+modes[form.mode]}</button></form></section>`;
}
function center() {
  const b = state.budget;
  const fmt = n => n.toLocaleString("ru-RU");
  return `<div class="pagehead"><h1>Учебный центр</h1><p>Практика и экзамены для зарегистрированных специалистов.</p></div><div class="grid">${fields()}
    <aside class="panel"><h2>Бюджет на сегодня</h2><div class="metric">${fmt(b.used)}</div><p>из ${fmt(b.limit)} токенов API</p>
    <progress class="meter" aria-label="Доля дневного бюджета" value="${b.used}" max="${b.limit}"></progress>
    <p class="meta">Окно API 08:00–22:00 · ${esc(b.timezone)}<br>До ${b.timeout} с на занятие. Имитатор доступен круглосуточно.</p>
    <div class="stats"><div><b>${Object.values(state.counts).reduce((a,x)=>a+x,0)}</b><span class="meta">Занятий</span></div><div><b>${state.counts.passed || 0}</b><span class="meta">Сдано</span></div></div></aside>
    </div><section class="panel section"><h2>Последние занятия</h2>${rows(state.runs.slice(0,3))}${state.runs.length ? '<a class="historylink" href="#journal">Весь журнал</a>' : ''}</section>`;
}
function render() {
  const section = page();
  sectionShell(section);
  if (!state) return;
  const pages = {home:homeExperience,setup:setupPage,orchestrator:orchestratorPage,approvals:approvalPage,system:approvalPage,resources:resourcesPage,
    competencies:competencePage,control:controlCenterPage,center,models:()=>managerPanel()+modelPage(),agents:()=>agentPage(false),programs:()=>agentPage(true),
    exams:()=>examPage()+seriesCards(),knowledge:()=>memoryPage()+trainingData(),skills:()=>skillsPage()+factoryPage(),journal:journalPage,
    settings:settingsPage,selfdev:selfdevPage,teams:teamsPage,workspaces:workspacesPage};
  app.innerHTML = pages[section]();
  app.setAttribute("aria-busy","false");
}
async function refresh() {
  const initial=!state;
  state = await api("/api/state");
  if(initial){form.level=state.programs[form.role].level; form.module=state.programs[form.role].module;}
  render();
  void loadView(page());
}
async function showRecord(id) {
  const r = await api("/api/runs/"+encodeURIComponent(id));
  dialog.querySelector("h2").textContent="Карточка занятия";
  const pretty = x => esc(JSON.stringify(x,null,2));
  document.querySelector("#record").innerHTML = `<h3>${esc(state.roles[r.role].lesson)}</h3><p>${esc(modes[r.mode])} · ${esc(r.label)} · ${date(r.started)}</p>${statusChip(r.status)}
    <p>${esc(r.note)}</p>${["failed","interrupted","stopped","error"].includes(r.status)&&r.mode==="practice"?btn("retry","Повторить это задание",r.id):""}<p>Уровень ${r.level} · Записи памяти: ${esc(r.context.join(", ")||"—")}</p><p>Инструкция на входе: ${r.skill_used ? 'v'+r.skill_used : 'без версии'}<br>
    Токены: ${r.units} (${esc({reserve:"резерв",reported:"отчёт модели",simulated:"имитатор"}[r.metering])})</p>
    ${r.mode==="practice"?(r.payload.files||[]).map(f=>`<p><a href="/api/runs/${esc(id)}/files/${esc(f.name)}" download>Скачать ${esc(f.name)}</a></p>`).join(""):""}
    <details><summary>Задание и исходные данные</summary><p>${esc(r.assignment)}</p><pre>${pretty(r.payload)}</pre></details>
    <details><summary>Ответ и эталон</summary><pre>${pretty(r.answer)}</pre><strong>Эталонный порядок</strong><pre>${pretty(r.expected)}</pre></details>`;
  if (!dialog.open) dialog.showModal();
}
app.addEventListener("change", e => {
  if (!e.target.closest("#session") || !(e.target.name in form)) return;
  const name=e.target.name;
  form[name] = name==="tool" ? (e.target.checked?"active":null) : name==="level" ? Number(e.target.value) : e.target.value;
  if(name==="role"){form.level=state.programs[form.role].level;form.module=state.programs[form.role].module;}
  if(name==="model" && !state.models[form.model].model_roles.includes(form.job_role))form.job_role=state.models[form.model].model_roles[0];
  if(form.module!=="revision"||form.mode!=="practice")form.tool=null;
  if(name!=="project"){ form.retry_of=null; form.baseline=null; if(!["model","job_role"].includes(name))form.skill_id=null; }
  retry = null;
  render();
  document.getElementById(e.target.name)?.focus();
});
app.addEventListener("click",async e => {
  const button = e.target.closest("[data-record]");
  if (button) try { await showRecord(button.dataset.record); } catch (err) { feedback.textContent = err.message; }
});
app.addEventListener("submit",async e => {
  if(e.target.id!=="session")return;
  e.preventDefault();
  if (busy) return;
  busy = true;
  retry ||= {...form,id:newRunId()};
  const request = retry;
  render();
  feedback.textContent = "Выполняется один учебный запуск…";
  try {
    const run = await api("/api/runs",{method:"POST",headers:{"Content-Type":"application/json","X-Academy-Request":"manual"},body:JSON.stringify(request)});
    retry = null;
    await refresh();
    feedback.textContent = "Статус занятия · "+labels[run.status];
    if(page()==="center")await showRecord(run.id);
  } catch (err) {
    if (err.status) retry = null;
    feedback.textContent = err.message;
  } finally {
    busy = false;
    render();
  }
});
document.querySelector("#close").onclick = () => dialog.close();
window.addEventListener("hashchange",() => {
  showNotice("");
  toggleMenu(false);
  render();
  void loadView(page());
  document.querySelector("#content").focus({preventScroll:true});
  window.scrollTo(0,0);
});
initExperience();
document.querySelector("#close-editor").onclick=()=>document.querySelector("#editor").close();
document.querySelector("#stop-all").onclick=async()=>{
  if(!state)return;
  if(state.control_center.network_paused){location.hash="settings";return;}
  try{
    await controlPost("/network",{paused:true});
    await refresh();
    showNotice("Ожидание остановлено. Проверьте неизвестные исходы в журнале.");
  }catch(err){showNotice(err,true);}
};
document.addEventListener("click",async e=>{
  const b=e.target.closest("[data-op]");
  if(!b||b.disabled)return;
  b.disabled=true;
  try{await operate(b.dataset.op,b.dataset.id);}catch(err){showNotice(err,true);}finally{b.disabled=false;}
});
app.addEventListener("input",e=>{
  if(e.target.id==="skills-filter"){
    skillQuery=e.target.value; render();
    const field=document.querySelector("#skills-filter"); field.focus();
  }
});
refresh().catch(err => {app.textContent = "Не удалось загрузить учебный центр."; feedback.textContent = err.message;});

