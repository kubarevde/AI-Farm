const teamStrategies={auto:"Автоматически",direct:"Один исполнитель",sequence:"Последовательная работа",parallel:"Независимые подзадачи",council:"Совет экспертов",selfdev:"Коллективный Self-Development"};
const teamStages={pending:"Ожидает",running:"Выполняется",done:"Завершён",failed:"Ошибка",cancelled:"Остановлен",stopped:"Остановлена",waiting:"Ожидает",expired:"Истёк срок"};
let currentTeam=null;
let teamBusy=false;

function teamsPage(){
  return heading(sections.teams)+panel(btn("team_new","Создать команду"))+
    '<div class="report-list">'+state.teams.map(t=>panel(
      `<h3>${esc(t.project)}</h3><p>${esc(teamStrategies[t.strategy])} · ${esc(teamStages[t.status])}</p>
       ${btn("team_open","Открыть команду",t.id)}`)).join("")+"</div>";
}
function teamDialog(row){
  currentTeam=row;
  dialog.querySelector("h2").textContent="Отчёт команды";
  const groups={};
  for(const node of row.nodes)(groups[node.group]??=[]).push(node);
  const terminal=["done","failed","stopped","cancelled","expired"].includes(row.status);
  document.querySelector("#record").innerHTML=`<p>${esc(row.spec.goal)}</p><p>${esc(teamStrategies[row.spec.strategy])}</p>
    <p>Вызовы ${row.totals.calls} / ${row.spec.max_calls} · токены ${row.totals.tokens} / ${row.spec.max_tokens} ·
      стоимость ${row.totals.cost_micro} / ${row.spec.max_cost} микродолл. · время вызовов ${row.totals.seconds} с</p>
    ${terminal?"":btn("team_stop","Остановить команду")}
    ${Object.entries(groups).map(([name,nodes])=>`<h3>${esc(({main:"Координация и проверка",review:"Редактура",alternatives:"Независимые решения",engineering:"Инженерная проверка"})[name])}</h3>
      ${name!=="main"&&!terminal&&nodes.some(n=>["pending","running","retry"].includes(n.status))?btn("team_stop_group","Остановить подкоманду",name):""}
      <ul>${nodes.map(n=>{
        const modelNode=["solve","design"].includes(n.kind);
        return `<li><strong>${esc(n.job)}</strong> · ${esc(roleTitle(n.role))} · ${esc(teamStages[n.status])}
          ${n.needs.length?`<br>После ${esc(n.needs.map(id=>row.nodes.find(item=>item.id===id).job).join(", "))}`:""}
          ${n.ready&&modelNode?`<br>${esc(n.model||"Доступный профиль отсутствует")}`:""}
          ${n.ready&&n.kind!=="memory"&&(!modelNode||n.model)?btn("team_step","Выполнить этап",n.id):""}
          ${n.result?`<details><summary>Результат проверки</summary><pre>${esc(JSON.stringify(n.result,null,2))}</pre></details>`:""}</li>`;
      }).join("")}</ul>`).join("")}
    ${row.nodes.some(n=>n.kind==="memory"&&n.ready)||row.status==="done"&&!row.memory?btn("team_decide","Решение оператора"):""}
    ${row.memory?`<p>Проверенная запись памяти #${row.memory}</p>`:""}
    <details><summary>Модели, Skills и использованный контекст</summary><ul>${row.calls.map(c=>`<li>${esc(c.model)} · ${esc(c.status)}
      · ${c.input_bytes} байт · ${c.units} токенов${c.skill_id?` · Skill #${c.skill_id}`:""}${c.tool_version?` · инструмент #${c.tool_version}`:""}
      ${c.context.length?` · память ${esc(c.context.join(", "))}`:""}</li>`).join("")}</ul></details>
    <details><summary>История решений</summary><ul>${row.events.map(e=>`<li>${date(e.at)} · ${esc(e.detail)}</li>`).join("")}</ul></details>`;
  if(!dialog.open)dialog.showModal();
}
async function loadTeam(id){
  teamDialog(await api("/api/teams/"+encodeURIComponent(id)));
}
async function teamAction(op,id){
  if(op==="team_new"){
    const roles=Object.fromEntries(Object.entries(state.roles).map(([k,r])=>[k,r.name]));
    const models=Object.entries(state.models).filter(([k,m])=>k==="simulator"||m.enabled&&m.scenarios?.includes("team"));
    const fields=formField("Стратегия",`<select name="strategy">${options(teamStrategies,"auto")}</select>`)+
      formField("Специализация",`<select name="role">${options(roles,form.role)}</select>`)+
      formField("Модуль",`<select name="module">${options(state.modules[form.role],"base")}</select>`)+
      formField("Сложность",'<input name="level" type="number" min="1" max="3" value="1" required>')+
      formField("Профили",`<input name="profiles" value="simulator" required><small>${esc(models.map(([k])=>k).join(", "))}</small>`)+
      formField("Исследование профилей без статистики",'<input type="checkbox" name="explore">')+
      formField("Бюджет в микродолларах",'<input name="max_cost_micro" type="number" min="0" value="0" required>')+
      formField("Цель",'<input name="goal" maxlength="500" value="Проверить требования задачи" required>');
    editor(op,fields,{id:newRunId(),project:form.project});
    const f=document.querySelector("#editor form");
    f.elements.role.onchange=()=>{f.elements.module.innerHTML=options(state.modules[f.elements.role.value],"base");};
    return;
  }
  if(op==="team_open")return loadTeam(id);
  const row=currentTeam;
  if(!row)return;
  if(op==="team_decide"){
    dialog.close();
    return editor(op,formField("Решение",`<select name="verdict"><option value="approved">Утвердить опыт</option>
      ${row.spec.strategy==="selfdev"?'<option value="rejected">Отклонить</option>':""}</select>`)+
      formField("Основание",'<textarea name="note" required maxlength="600"></textarea>'),{id:row.id});
  }
  const isStop=["team_stop","team_stop_group"].includes(op);
  if(!isStop&&teamBusy)return;
  if(!isStop)teamBusy=true;
  try{
    if(isStop)await factoryRequest("/api/teams/stop",{id:row.id,group:op==="team_stop_group"?id:undefined});
    else{
      const node=row.nodes.find(n=>n.id===id);
      await factoryRequest("/api/teams/step",{id:row.id,node:id,revision:row.revision,model:node.model||undefined,run:newRunId()});
    }
    await refresh();
    if(dialog.open&&currentTeam?.id===row.id)await loadTeam(row.id);
  }finally{if(!isStop)teamBusy=false;}
}
async function teamSubmit(op,params){
  if(op==="team_new"){
    const {profiles,...rest}=params;
    await factoryRequest("/api/teams",{...rest,level:Number(params.level),max_cost_micro:Number(params.max_cost_micro),
      explore:params.explore==="on",models:profiles.split(",").map(m=>m.trim()).filter(Boolean)});
  }else{
    await factoryRequest("/api/teams/decision",params);
  }
  await refresh();
}
