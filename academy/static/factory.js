function factoryPage(){
  const versions=state.tools.map(t=>{
    const result=JSON.parse(t.report||"null");
    return panel(`<h3>Сравнение текстов · v${t.number}</h3><p>${esc(t.need)}</p>${pill(t.active?"Активен":t.approved?"Утверждён":"Черновик")}
      <p>${result?`Проверки ${result.passed}/${result.total} · ${esc(result.policy)}`:"Ожидает проверки"}</p>
      <details><summary>Спецификация и код</summary><p>${esc(t.spec)}</p><pre>${esc(t.code)}</pre></details>
      <div class="actions">${btn("tool_check","Проверить",t.id)}${result&&result.passed===result.total&&!t.active?btn("tool_approve",t.approved?"Вернуть версию":"Утвердить и зарегистрировать",t.id):""}
      ${btn("tool_revision","Новая версия",t.id)}${t.approved?btn("tool_run","Сравнить тексты",t.id):""}</div>`);
  });
  return `<section class="section"><h2>Skill Factory</h2><div class="actions">${btn("tool_draft","Создать черновик")}${btn("tool_design","Сгенерировать моделью")}</div>
    <div class="report-list">${versions.join("")}</div><h2 class="section">Предложения по платформе</h2><div class="actions">
    ${["curriculum.py","modules.py","engine.py"].map(name=>btn("source_view",name,name)).join("")}</div>
    ${state.source_proposals.map(p=>panel(`<h3>${esc(p.path)}</h3><p>${esc(p.body)}</p><small>${esc(p.sha256)}</small>`)).join("")}</section>`;
}
async function factoryAction(op,id){
  if(op==="tool_check"||op==="tool_approve")return mutate(op,{id:Number(id)});
  if(op==="tool_draft"||op==="tool_revision"){
    const version=state.tools.find(t=>t.id===Number(id));
    return editor("tool_draft",formField("Потребность и назначение",'<textarea name="need" maxlength="600" required></textarea>')+
      formField("Программа JSON",`<textarea name="program" required>${esc(version?.code||'{"language":"line-delta/v1","split":"universal","delta":"multiset"}')}</textarea>`),
      version?{parent:version.id}:{});
  }
  if(op==="tool_design"){
    const models=Object.fromEntries(Object.entries(state.models).filter(([k,m])=>m.enabled&&m.model_roles.includes("teacher")).map(([k,m])=>[k,m.label]));
    return editor(op,formField("Профиль учителя",`<select name="model">${options(models,form.model)}</select>`)+
      formField("Потребность и назначение",'<textarea name="need" maxlength="600" required></textarea>'));
  }
  if(op==="source_view"){
    const source=await api("/api/source?"+new URLSearchParams({file:id}));
    return editor("source_propose",`<details><summary>Копия ${esc(id)} · SHA-256 ${esc(source.sha256)}</summary><pre>${esc(source.content)}</pre></details>`+
      formField("Предложение",'<textarea name="body" maxlength="4000" required></textarea>'),{path:id,sha256:source.sha256});
  }
  if(op==="tool_run"){
    return editor("tool_run",formField("До",'<textarea name="before"></textarea>')+formField("После",'<textarea name="after"></textarea>'),{version:Number(id)});
  }
}
async function factoryRequest(path,params){
  return api(path,{method:"POST",headers:{"Content-Type":"application/json","X-Academy-Request":"manual"},body:JSON.stringify(params)});
}
async function generateTool(params){
  const result=await factoryRequest("/api/runs",{id:newRunId(),role:"engineer",mode:"factory_design",job_role:"teacher",...params});
  await refresh();
  const record=await api("/api/runs/"+encodeURIComponent(result.id));
  if(result.status!=="passed")throw new Error(record.note||"Черновик не создан.");
}
