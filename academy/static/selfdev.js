const developmentStages={diagnosed:"Проблема зафиксирована",prepared:"Патч готов",checking:"Проверяется",
  verified:"Ожидает решения",failed:"Проверка не пройдена",approved:"Утверждено",rejected:"Отклонено"};
let developmentBusy=false;
function selfdevPage(){
  return heading(sections.selfdev)+panel(btn("selfdev_create","Создать учебный эксперимент"))+
    `<div class="report-list">${state.development.map(j=>panel(
      `<h3>${esc(j.project)}</h3><p>${esc(j.title)}</p>${pill(developmentStages[j.stage])}
       <div class="actions">${btn("selfdev_open","Открыть отчёт",j.id)}
       ${j.stage==="diagnosed"?btn("selfdev_design","Подготовить патч",j.id):""}
       ${j.stage==="prepared"?btn("selfdev_check","Проверить в песочнице",j.id):""}
       ${["verified","failed","prepared","diagnosed"].includes(j.stage)?btn("selfdev_decide","Решение оператора",j.id):""}</div>`)).join("")}</div>`;
}
async function selfdevAction(op,id){
  if(developmentBusy&&op!=="selfdev_open")return;
  if(op==="selfdev_open"){
    const row=await api("/api/selfdev/"+encodeURIComponent(id));
    dialog.querySelector("h2").textContent="Эксперимент Self-Development";
    const events=row.events.map(e=>`<li>${esc(roleTitle(e.actor))} · ${esc(e.detail)}</li>`).join("");
    document.querySelector("#record").innerHTML=`<p>${esc(row.title)}</p><p>${esc(developmentStages[row.stage])}</p>
      <p>${esc(row.candidate?.analysis||"")}</p><p>${esc(row.candidate?.design||"")}</p>
      ${row.diff?`<details><summary>Различия экспериментальных версий</summary><pre>${esc(row.diff)}</pre></details>`:""}
      ${row.report?`<details open><summary>Независимый отчёт</summary><pre>${esc(JSON.stringify(row.report,null,2))}</pre></details>`:""}
      <h3>Журнал рецензии и инженерного опыта</h3><ul>${events}</ul>
      ${row.memory?`<p>Запись памяти #${row.memory}</p>`:""}`;
    if(!dialog.open)dialog.showModal();
    return;
  }
  if(op==="selfdev_design"){
    const job=state.development.find(x=>x.id===id);
    const models=Object.fromEntries(Object.entries(state.models)
      .filter(([key,m])=>m.enabled&&m.model_roles.includes("teacher")&&(key==="simulator"||m.scenarios?.includes("selfdev")))
      .map(([key,m])=>[key,m.label]));
    const roles=Object.fromEntries(["architect","developer","quality","security","examiner","keeper"].map(key=>[key,state.roles[key].name]));
    return editor(op,formField("Модель",`<select name="model">${options(models,"simulator")}</select>`)+
      formField("Специализация",`<select name="role">${options(roles,"developer")}</select>`),
      {id:newRunId(),selfdev_job:id,project:job.project,mode:"selfdev",job_role:"teacher"});
  }
  if(op==="selfdev_decide"){
    const job=state.development.find(x=>x.id===id);
    const verdict=job.stage==="verified"?'<option value="approved">Утвердить опыт</option>':"";
    return editor(op,formField("Решение",`<select name="verdict">${verdict}<option value="rejected">Отклонить</option></select>`)+
      formField("Основание",'<textarea name="note" maxlength="600" required></textarea>'),{id});
  }
  developmentBusy=true;
  try{
    if(op==="selfdev_create")await factoryRequest("/api/selfdev",{project:form.project});
    if(op==="selfdev_check")await factoryRequest("/api/selfdev/check",{id});
    await refresh();
  }finally{developmentBusy=false;}
}
async function selfdevSubmit(op,params){
  if(op==="selfdev_design"){
    const result=await factoryRequest("/api/runs",params);
    await refresh();
    if(result.status!=="passed"){
      const run=await api("/api/runs/"+result.id);
      throw new Error(run.note||"Патч не принят.");
    }
  }else{
    await factoryRequest("/api/selfdev/decision",params);
    await refresh();
  }
}
