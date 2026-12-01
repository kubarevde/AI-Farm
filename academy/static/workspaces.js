const workspaceStatus={waiting:"Ожидает",running:"Выполняется",done:"Готово",failed:"Ошибка",cancelled:"Отменено",stopped:"Остановлено",expired:"Истёк срок",pending:"Ожидает"};
let currentWorkspace=null;
let workspaceBusy=false;

function workspacesPage(){
  return heading(sections.workspaces)+panel(btn("ws_new","Создать поручение"))+
    '<div class="report-list">'+state.workspaces.map(w=>panel(
      `<h3>${esc(w.project)}</h3><p>${esc(w.goal)} · ${esc(workspaceStatus[w.status])}</p>${btn("ws_open","Открыть пространство",w.id)}`)).join("")+"</div>";
}

async function openWorkspace(id){
  const w=await api("/api/workspaces/"+encodeURIComponent(id));
  currentWorkspace=w;
  const terminal=["done","failed","cancelled","stopped","expired"].includes(w.status);
  const plan=w.plan;
  const inputs=w.files.filter(f=>f.kind==="source");
  const results=w.files.filter(f=>f.kind!=="source");
  dialog.querySelector("h2").textContent="Рабочее пространство";
  document.querySelector("#record").innerHTML=`<h3>${esc(w.spec.goal)}</h3><p>${esc(w.requirements)}</p>
    <p>${esc(workspaceStatus[w.status])} · ${w.totals.calls} вызовов моделей · лимит ${w.spec.max_bytes} байт</p>
    ${!terminal?btn("ws_stop","Остановить поручение"):""}
    ${terminal&&w.status!=="done"&&!w.nodes.some(n=>n.id==="verify"&&n.status==="done")?btn("ws_clean","Очистить черновики"):""}
    <h3>Исходные файлы</h3><ul>${inputs.map(f=>`<li>#${f.id} · <a href="/api/workspaces/${w.id}/sources/${f.id}">${esc(f.name)}</a> · ${f.size} байт</li>`).join("")}</ul>
    ${!terminal&&!plan?btn("ws_upload","Загрузить исходники"):""}
    ${!terminal&&!w.approved?btn("ws_plan",plan?"Изменить предложенный план":"Предложить план"):""}
    ${plan?`<h3>План</h3><p>${esc(plan.tool.title)} · ${esc(plan.tool.id)}/${plan.tool.version}
      ${plan.skill_version?` · Skill Factory #${plan.skill_version}`:""}</p>
      <p>Исходники ${esc(plan.inputs.join(", "))} · метод проверки ${esc(plan.verification)}</p>
      <pre>${esc(JSON.stringify(plan.parameters,null,2))}</pre>`:""}
    ${!terminal&&plan&&!w.approved?btn("ws_approve","Подтвердить план"):""}
    <h3>Этапы</h3><ul>${w.nodes.map(n=>{
      const change=n.result?.change;
      return `<li><strong>${esc(n.job)}</strong> · ${esc(roleTitle(n.role))} · ${esc(workspaceStatus[n.status])}
      ${n.ready&&n.kind==="workspace_plan"&&n.model?btn("ws_model_plan","Запросить план у "+n.model,n.id):""}
      ${n.ready&&n.kind!=="workspace_plan"?btn("ws_step","Выполнить этап",n.id):""}
      ${change?`<p><del>${esc(change.before)}</del> → <ins>${esc(change.after)}</ins></p>`:""}
      ${n.result?`<details><summary>Отчёт этапа</summary><pre>${esc(JSON.stringify(n.result,null,2))}</pre></details>`:""}</li>`;
    }).join("")}</ul>
    ${results.length?`<h3>Артефакты</h3><ul>${results.map(f=>`<li><a href="/api/workspaces/${w.id}/files/${f.id}">${esc(f.name)}</a>
      · версия ${f.version} · ${f.size} байт</li>`).join("")}</ul>`:""}
    ${w.calls.length?`<details><summary>Модельные попытки</summary><ul>${w.calls.map(c=>
      `<li>${esc(c.model)} · ${esc(c.status)} · ${c.units} токенов · ${c.cost_micro} микродолл.</li>`).join("")}</ul></details>`:""}
    <details><summary>Журнал действий</summary><ul>${w.events.map(e=>`<li>${date(e.at)} · ${esc(e.detail)}</li>`).join("")}</ul></details>`;
  if(!dialog.open)dialog.showModal();
}

async function workspaceAction(op,id){
  if(op==="ws_open")return openWorkspace(id);
  if(op==="ws_new"){
    const models={"":"Программный план",...Object.fromEntries(Object.entries(state.models)
      .filter(([k,m])=>m.enabled&&m.model_roles.includes("orchestrator")&&(k==="simulator"||m.scenarios?.includes("workspace")))
      .map(([k,m])=>[k,m.label]))};
    return editor(op,formField("Поручение",'<textarea name="goal" maxlength="2400" required></textarea>')+
      formField("Требования",'<textarea name="requirements" maxlength="1200" required>Проверить итог и приложить отчёт.</textarea>')+
      formField("Лимит времени, секунд",'<input type="number" name="max_seconds" min="10" max="3600" value="1800" required>')+
      formField("Профиль для предложения плана",`<select name="model">${options(models,"")}</select>`)+
      formField("Лимит планирования, микродолл.",'<input type="number" name="max_cost_micro" min="0" max="1000000000" value="0" required>')+
      formField("Лимит хранения, МиБ",`<input type="number" name="max_mib" min="1" max="${state.storage_limits.workspace/1048576}" value="${state.storage_limits.workspace/1048576}" required>`),
      {id:newRunId(),project:form.project});
  }
  const w=currentWorkspace;
  if(!w||workspaceBusy)return;
  if(op==="ws_upload"){
    dialog.close();
    return editor(op,formField("Исходные файлы",'<input name="files" type="file" multiple required>'),{id:w.id});
  }
  if(op==="ws_plan"){
    const contracts=(await api("/api/workspace-tools")).filter(tool=>tool.id!=="zip_export");
    dialog.close();
    const choices={auto:"Из текста поручения",...Object.fromEntries(contracts.map(t=>[t.id,t.title]))};
    editor(op,formField("Инструмент",`<select name="tool">${options(choices,"auto")}</select>`)+
      '<div class="workspace-parameters"></div>',{id:w.id});
    const f=document.querySelector("#editor form");
    const showParameters=()=>{
      const tool=contracts.find(t=>t.id===f.elements.tool.value);
      const sources=Object.fromEntries(w.files.filter(item=>item.kind==="source").map(item=>[item.id,item.name]));
      f.querySelector(".workspace-parameters").innerHTML=tool?(
        tool.input.files.map((name,i)=>formField(name==="other"?"Файл для сравнения":"Исходный файл",
          `<select name="file_${i}">${options(sources,Object.keys(sources)[i])}</select>`)).join("")+
        Object.keys(tool.input.parameters).map(key=>formField(({before:"Исходный текст",after:"Новый текст",query:"Что искать",
          value:"Содержимое файла",format:"Формат JSON или CSV"})[key],
          `<textarea name="param_${key}" maxlength="2400" ${key==="after"?"":"required"}></textarea>`)).join("")
      ):'<p>Для замены в одном файле используйте в поручении «исходный текст» на «новый текст».</p>';
    };
    f.elements.tool.onchange=showParameters;
    showParameters();
    return;
  }
  const paths={ws_model_plan:"model-plan",ws_approve:"approve",ws_step:"step",ws_stop:"stop",ws_clean:"cleanup"};
  workspaceBusy=true;
  try{
    const req={id:w.id,node:id,revision:w.revision};
    if(op==="ws_model_plan"){
      req.model=w.nodes.find(n=>n.id===id).model;
      req.run=newRunId();
    }
    await factoryRequest("/api/workspaces/"+paths[op],req);
    await refresh();
    if(dialog.open&&currentWorkspace?.id===w.id)await openWorkspace(w.id);
  }finally{workspaceBusy=false;}
}

async function workspaceSubmit(op,params){
  if(op==="ws_new"){
    await factoryRequest("/api/workspaces",{id:params.id,goal:params.goal,requirements:params.requirements,
      project:params.project,max_seconds:Number(params.max_seconds),max_bytes:Number(params.max_mib)*1048576,
      models:params.model?[params.model]:[],max_cost_micro:Number(params.max_cost_micro)});
    await refresh();
    return;
  }
  if(op==="ws_upload"){
    const files=document.querySelector("#editor form").elements.files.files;
    const limits=state.storage_limits;
    if(files.length>limits.count||Array.from(files).some(f=>f.size>limits.file))throw new Error("Превышен лимит загрузки.");
    for(const file of files){
      await api("/api/workspaces/upload-file",{method:"POST",
        headers:{"Content-Type":"application/octet-stream","X-Academy-Request":"manual",
          "X-Workspace-Id":params.id,"X-Workspace-Filename":encodeURIComponent(file.name)},body:file});
    }

  }else{
    const fields=Object.entries(params);
    const files=fields.filter(([k])=>k.startsWith("file_")).map(([,v])=>Number(v));
    const parameters=Object.fromEntries(fields.filter(([k])=>k.startsWith("param_")).map(([k,v])=>[k.slice(6),v]));
    await factoryRequest("/api/workspaces/plan",{id:params.id,tool:params.tool,files:params.tool==="auto"?undefined:files,parameters});
  }
  await refresh();
  document.querySelector("#editor").close();
  await openWorkspace(params.id);
}
