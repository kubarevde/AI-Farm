const workspaceStatus={waiting:"Ожидает",running:"Выполняется",done:"Готово",failed:"Ошибка",cancelled:"Отменено",stopped:"Остановлено",expired:"Истёк срок",pending:"Ожидает"};
let currentWorkspace=null;
let workspaceBusy=false;

function workspacesPage(){
  const visible=state.workspaces.filter(w=>(w.project+" "+w.goal).toLowerCase().includes(workFilter.toLowerCase()));
  return heading(sections.workspaces,"Поручения, исходники, проверка и результаты.")+
    panel(formField("Поиск по проекту и поручению",`<input type="search" id="workspace-filter" value="${esc(workFilter)}">`)+btn("ws_new","Создать поручение"))+
    '<div class="report-list">'+visible.map(w=>panel(
      `<h3>${esc(w.project)}</h3><p>${esc(w.goal)} · ${esc(workspaceStatus[w.status])}</p>${btn("ws_open","Открыть пространство",w.id)}`)).join("")+(visible.length?"":panel("Поручений по выбранным условиям нет."))+"</div>";
}

const bundleViews={registry:"Реестр документов",facts:"Извлечённые сведения",issues:"Расхождения и правки",verification:"Независимая проверка"};

function bundlePanel(w){
  const item=w.bundle;
  const complete=id=>w.nodes.some(n=>n.id===id&&n.status==="done");
  return `<h3>Комплект DOCX</h3>
    ${item?`<p>План версии ${item.version} · ${item.approval?"правки утверждены":"ожидает решения"}</p>
      <details><summary>Схема и версии плана</summary><pre>${esc(JSON.stringify({config:item.config,history:item.history},null,2))}</pre></details>`:""}
    ${!["stopped","expired","done","running"].includes(w.status)?btn("ws_bundle_plan",item?"Изменить схему комплекта":"Настроить схему комплекта"):""}
    ${complete("registry")?btn("ws_bundle_view",bundleViews.registry,"registry"):""}
    ${complete("extract")?btn("ws_bundle_view",bundleViews.facts,"facts"):""}
    ${complete("reconcile")?btn("ws_bundle_view",bundleViews.issues,"issues"):""}
    ${complete("verify")?btn("ws_bundle_view",bundleViews.verification,"verification"):""}
    ${w.nodes.some(n=>n.id==="accept"&&n.ready)?btn("ws_bundle_accept","Зафиксировать профессиональное решение"):""}
    ${complete("index")?btn("ws_bundle_search","Найти фрагменты"):""}
    <section id="workspace-result"></section>`;
}

async function bundleView(kind,query="",offset=0){
  const w=currentWorkspace;
  const url="/api/workspaces/"+encodeURIComponent(w.id)+"/bundle/"+kind;
  const record=await api(url+"?"+new URLSearchParams({q:query,offset:String(offset)}));
  const result=document.querySelector("#workspace-result");
  if(kind==="issues"){
    const rows=record.data.changes;
    result.innerHTML=`<h3>${bundleViews[kind]}</h3><pre>${esc(JSON.stringify(record.data.counts,null,2))}</pre>
      ${rows.map(doc=>`<h4>${esc(doc.source.name)}</h4><ul>${doc.edits.map(e=>`<li>Абзац ${e.paragraph}, смещение ${e.start} ·
        <del>${esc(e.before)}</del> → <ins>${esc(e.after)}</ins></li>`).join("")}</ul>`).join("")}
      <details><summary>Расхождения и источники</summary><pre>${esc(JSON.stringify(record.data.issues,null,2))}</pre></details>
      ${w.nodes.some(n=>n.id==="review"&&n.ready)?btn("ws_bundle_approve","Утвердить показанные правки"):""}`;
  }else if(kind==="facts"){
    result.innerHTML=`<h3>${bundleViews.facts}</h3><p>Показано ${record.items.length} из ${record.total} · смещение ${offset}</p>
      <ul>${record.items.map(f=>`<li>${esc(f.field)} · ${esc(f.value)} · ${esc(f.source.name)}, версия ${f.source.version},
        абзац ${f.source.paragraph}, смещение ${f.source.offset}</li>`).join("")}</ul>
      ${offset?btn("ws_bundle_facts","Предыдущие сведения",offset-50):""}
      ${offset+50<record.total?btn("ws_bundle_facts","Следующие сведения",offset+50):""}`;
  }else{
    result.innerHTML=`<h3>${kind==="context"?"Локальный предпросмотр фрагментов":bundleViews[kind]}</h3>
      <pre>${esc(JSON.stringify(kind==="context"?record.payload:record.data,null,2))}</pre>
      ${kind==="context"?`<p>${record.bytes} байт · SHA-256 ${esc(record.digest)}</p>`:""}`;
  }
  result.scrollIntoView({block:"start"});
}

let dynamicRequest=null;
function dynamicPanel(w){
  const plan=w.dynamic;
  const canEdit=!["running","done","stopped","expired"].includes(w.status);
  const selected=dynamicRequest?.id===w.id?dynamicRequest:null;
  const messages=selected?JSON.parse(selected.payload).messages:[];
  return `<h3>Динамический граф</h3>
    ${plan?`<p>Версия ${plan.version} · ${plan.approved?"утверждена":"ожидает решения"}</p>
      <details><summary>Граф и история версий</summary><pre>${esc(JSON.stringify({graph:plan.graph,history:plan.history},null,2))}</pre></details>`:""}
    ${canEdit?btn("ws_dyn_draft",plan?"Предложить новую версию":"Ввести граф"):""}
    ${canEdit&&plan&&!plan.approved?btn("ws_dyn_approve","Утвердить версию графа"):""}
    ${selected?`<h3>Точный запрос</h3><p>${esc(selected.destination)} · ${selected.bytes} байт · ${esc(selected.reason)}</p>
      <p>SHA-256 ${esc(selected.sha256)}</p>
      ${messages.map(message=>`<p>${esc(message.role)}</p><pre>${esc(message.content)}</pre>`).join("")}
      <details><summary>Точные байты JSON</summary><pre>${esc(selected.payload)}</pre></details>
      ${selected.granted?btn("ws_dyn_send","Отправить согласованный запрос"):btn("ws_dyn_consent","Разрешить показанный запрос")}`:""}`;
}

async function openWorkspace(id){
  const w=await api("/api/workspaces/"+encodeURIComponent(id));
  currentWorkspace=w;
  const terminal=["done","failed","cancelled","stopped","expired"].includes(w.status);
  const plan=w.plan;
  const isBundle=w.spec.workflow==="bundle";
  const isDynamic=w.spec.workflow==="dynamic";
  const inputs=w.files.filter(f=>f.kind==="source");
  const results=w.files.filter(f=>["working","report","archive"].includes(f.kind));
  dialog.querySelector("h2").textContent="Рабочее пространство";
  document.querySelector("#record").innerHTML=`<h3>${esc(w.spec.goal)}</h3><p>${esc(w.requirements)}</p>
    <p>${esc(workspaceStatus[w.status])} · ${w.totals.calls} вызовов моделей · лимит ${w.spec.max_bytes} байт</p>
    ${!terminal?btn("ws_stop","Остановить поручение"):""}
    ${terminal&&w.status!=="done"&&!w.nodes.some(n=>n.id==="verify"&&n.status==="done")?btn("ws_clean","Очистить черновики"):""}
    <h3>Исходные файлы</h3><ul>${inputs.map(f=>`<li>#${f.id} · <a href="/api/workspaces/${w.id}/sources/${f.id}">${esc(f.name)}</a> · ${f.size} байт</li>`).join("")}</ul>
    ${!terminal&&!plan?btn("ws_upload","Загрузить исходники"):""}
    ${isBundle?bundlePanel(w):""}
    ${isDynamic?dynamicPanel(w):""}
    ${!isBundle&&!isDynamic&&!terminal&&!w.approved?btn("ws_plan",plan?"Изменить предложенный план":"Предложить план"):""}
    ${plan&&!isBundle&&!isDynamic?`<h3>План</h3><p>${esc(plan.tool.title)} · ${esc(plan.tool.id)}/${plan.tool.version}
      ${plan.skill_version?` · Skill Factory #${plan.skill_version}`:""}</p>
      <p>Исходники ${esc(plan.inputs.join(", "))} · метод проверки ${esc(plan.verification)}</p>
      <pre>${esc(JSON.stringify(plan.parameters,null,2))}</pre>`:""}
    ${!isBundle&&!isDynamic&&!terminal&&plan&&!w.approved?btn("ws_approve","Подтвердить план"):""}
    <h3>Этапы</h3><ul>${w.nodes.map(n=>{
      const change=n.result?.change;
      return `<li><strong>${esc(n.job)}</strong> · ${esc(roleTitle(n.role))} · ${esc(workspaceStatus[n.status])}
      ${n.ready&&n.kind==="workspace_plan"&&n.model?btn("ws_model_plan","Запросить план у "+n.model,n.id):""}
      ${n.ready&&!isDynamic&&!["workspace_plan","bundle_config","bundle_review","bundle_accept"].includes(n.kind)?btn("ws_step","Выполнить этап",n.id):""}
      ${isDynamic&&n.ready&&n.kind==="dynamic_local"?btn("ws_dyn_step","Выполнить этап",n.id):""}
      ${isDynamic&&n.ready&&n.options?.length?`<select aria-label="Исполнитель ${esc(n.id)}" data-provider-node="${esc(n.id)}">
        ${n.options.map(([name,reason])=>`<option value="${esc(name)}">${esc(state.models[name]?.label||name)} · ${esc(reason)}</option>`).join("")}
        </select>${btn("ws_dyn_preview","Просмотреть запрос",n.id)}`:""}
      ${isDynamic&&n.excluded? `<details><summary>Исключённые профили</summary><pre>${esc(JSON.stringify(n.excluded,null,2))}</pre></details>`:""}
      ${isBundle&&w.bundle&&n.status==="pending"&&!["review","propose","accept"].includes(n.id)?btn("ws_bundle_cancel","Отменить этап",n.id):""}
      ${isBundle&&w.bundle&&(["failed","cancelled"].includes(n.status)||n.id==="verify"&&n.status==="done")&&w.status!=="done"?
        btn("ws_bundle_retry","Повторить этап",n.id):""}
      ${(isBundle||isDynamic)&&n.needs.length?`<p>Зависимости: ${esc(n.needs.join(", "))}</p>`:""}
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

async function workspaceAction(op,id,intent={}){
  if(op==="ws_open")return openWorkspace(id);
  if(op==="ws_new"){
    const models={"":"Программный план","__auto":"Автоматически из реестра",...Object.fromEntries(Object.entries(state.models)
      .filter(([k,m])=>m.enabled&&m.model_roles.includes("orchestrator")&&(k==="simulator"||m.scenarios?.some(s=>["workspace","orchestration"].includes(s))))
      .map(([k,m])=>[k,m.label]))};
    return editor(op,formField("Поручение",`<textarea name="goal" maxlength="2400" required>${esc(intent.goal||"")}</textarea>`)+
      formField("Тип поручения",`<select name="workflow">${options({single:"Один инструмент",bundle:"Комплект DOCX",dynamic:"Динамический граф"},{tool:"single",documents:"bundle",dynamic:"dynamic"}[intent.scenario]||"single")}</select>`)+
      formField("Требования",'<textarea name="requirements" maxlength="1200" required>Проверить итог и приложить отчёт.</textarea>')+
      formField("Лимит времени, секунд",'<input type="number" name="max_seconds" min="10" max="3600" value="1800" required>')+
      formField("Профиль для предложения плана",`<select name="model">${options(models,"")}</select>`)+
      formField("Приоритет маршрутизации",`<select name="routing">${options({balanced:"Сбалансированный",quality:"Качество",cost:"Стоимость",speed:"Скорость",manual:"Ручной"},"balanced")}</select>`)+
      formField("Разрешить исследовательскую маршрутизацию",'<input type="checkbox" name="explore" value="yes">')+
      formField("Лимит планирования, микродолл.",'<input type="number" name="max_cost_micro" min="0" max="1000000000" value="0" required>')+
      formField("Параллельность динамического графа",'<input type="number" name="max_parallel" min="1" max="8" value="1" required>')+
      formField("Лимит хранения, МиБ",`<input type="number" name="max_mib" min="1" max="${state.storage_limits.workspace/1048576}" value="${state.storage_limits.workspace/1048576}" required>`),
      {id:newRunId(),project:intent.project||form.project,open:Boolean(intent.scenario)});
  }
  const w=currentWorkspace;
  if(!w||workspaceBusy&&op!=="ws_stop")return;
  if(op==="ws_upload"){
    dialog.close();
    return editor(op,`<p class="notice">До ${state.storage_limits.file/1048576} МиБ на файл. Комплект DOCX принимает документы .docx. Доступные файлы зависят от сценария.</p>`+formField("Исходные файлы",'<input name="files" type="file" multiple required>'),{id:w.id});
  }
  if(op==="ws_dyn_draft"){
    dialog.close();
    const proposal=w.dynamic?.proposal||{groups:[],nodes:[
      {id:"brief",op:"brief"},{id:"answer",op:"infer",inputs:["brief"],instruction:"Выдели дословный фрагмент цели."},
      {id:"check",op:"verify",role:"examiner",inputs:["answer"],instruction:w.spec.goal.slice(0,240)},
      {id:"report",op:"collect"}]};
    return editor(op,formField("Структурированное предложение графа",
      `<textarea required name="proposal" rows="12" maxlength="7600">${esc(JSON.stringify(proposal,null,2))}</textarea>`),
      {id:w.id,revision:w.revision});
  }
  if(op==="ws_bundle_plan"){
    dialog.close();
    const settings=w.bundle?.config||{fields:[{key:"company",label:"Организация",type:"text"}],authority:[],exclude:[],missing_marker:null};
    return editor(op,formField("Схема, порядок источников и маркер пустого значения",
      `<textarea name="config" rows="12" maxlength="7600" required>${esc(JSON.stringify(settings,null,2))}</textarea>`),
      {id:w.id,revision:w.revision});
  }
  if(op==="ws_bundle_accept"){
    dialog.close();
    return editor(op,formField("Решение",'<select name="verdict"><option value="approved">Принять</option><option value="release_with_notes">Принять с оговорками</option></select>')+
      formField("Заключение оператора",'<textarea name="note" maxlength="1000" required></textarea>'),
      {id:w.id,revision:w.revision,version:w.bundle.version});
  }
  if(op==="ws_bundle_search"){
    dialog.close();
    return editor(op,formField("Поисковый запрос",'<input name="query" maxlength="240" required>'),{id:w.id});
  }
  if(op==="ws_bundle_view")return bundleView(id);
  if(op==="ws_bundle_facts")return bundleView("facts","",Number(id));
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
  const paths={ws_model_plan:"model-plan",ws_approve:"approve",ws_step:"step",ws_stop:"stop",ws_clean:"cleanup",ws_bundle_approve:"bundle-approve",ws_bundle_cancel:"bundle-control",ws_bundle_retry:"bundle-control",ws_dyn_approve:"dynamic-approve",ws_dyn_step:"dynamic-step",
    ws_dyn_preview:"dynamic-preview",ws_dyn_consent:"dynamic-consent",ws_dyn_send:"dynamic-send"};
  const isStop=op==="ws_stop";
  const controls=isStop?[]:[...dialog.querySelectorAll('button[data-op]:not([data-op="ws_stop"])')];
  if(!isStop){
    workspaceBusy=true;
    for(const button of controls)button.disabled=true;
  }
  try{
    const req={id:w.id,node:id,revision:w.revision};
    if(op==="ws_model_plan"){
      req.model=w.nodes.find(n=>n.id===id).model;
      req.run=newRunId();
    }
    if(op==="ws_bundle_approve"){
      req.version=w.bundle.version;
      req.digest=w.bundle.proposal_sha256;
    }
    if(["ws_bundle_cancel","ws_bundle_retry"].includes(op))req.action=op==="ws_bundle_retry"?"retry":"cancel";
    if(op==="ws_dyn_approve"){
      req.version=w.dynamic.version;
      req.digest=w.dynamic.digest;
      dynamicRequest=null;
    }
    if(op==="ws_dyn_step")req.version=w.dynamic.version;
    if(op==="ws_dyn_preview"){
      req.run=newRunId();
      req.version=w.dynamic?.version||0;
      req.model=document.querySelector(`[data-provider-node="${id}"]`)?.value||w.nodes.find(n=>n.id===id).options[0][0];
      const preview=await factoryRequest("/api/workspaces/dynamic-preview",req);
      dynamicRequest={...req,...preview,granted:false};
    }else if(op==="ws_dyn_consent"||op==="ws_dyn_send"){
      const selected=dynamicRequest;
      await factoryRequest("/api/workspaces/"+paths[op],
        {id:selected.id,node:selected.node,version:selected.version,model:selected.model,run:selected.run,digest:selected.digest});
      if(op==="ws_dyn_consent")selected.granted=true;
      else dynamicRequest=null;
    }else{
      await factoryRequest("/api/workspaces/"+paths[op],req);
    }
    await refresh();
    if(dialog.open&&currentWorkspace?.id===w.id)await openWorkspace(w.id);
  }finally{
    if(!isStop){
      workspaceBusy=false;
      for(const button of controls)button.disabled=false;
    }
  }
}

async function workspaceSubmit(op,params){
  if(op==="ws_new"){
    await factoryRequest("/api/workspaces",{id:params.id,goal:params.goal,requirements:params.requirements,
      project:params.project,max_seconds:Number(params.max_seconds),max_bytes:Number(params.max_mib)*1048576,
      workflow:params.workflow,explore:params.explore==="yes",routing:params.routing,auto_models:params.workflow==="dynamic"&&params.model==="__auto",max_parallel:Number(params.max_parallel),models:params.workflow!=="bundle"&&params.model&&params.model!=="__auto"?[params.model]:[],max_cost_micro:Number(params.max_cost_micro)});
    await refresh();
    if(params.open){
      document.querySelector("#editor").close();
      await openWorkspace(params.id);
    }
    return;
  }
  if(op==="ws_bundle_search"){
    document.querySelector("#editor").close();
    await openWorkspace(params.id);
    return bundleView("context",params.query);
  }
  if(op==="ws_dyn_draft"){
    await factoryRequest("/api/workspaces/dynamic-draft",{id:params.id,revision:params.revision,proposal:JSON.parse(params.proposal)});
    dynamicRequest=null;
  }else if(op==="ws_bundle_accept"){
    await factoryRequest("/api/workspaces/bundle-accept",params);
  }else if(op==="ws_bundle_plan"){
    const config=JSON.parse(params.config);
    await factoryRequest("/api/workspaces/bundle-plan",{...config,id:params.id,revision:params.revision});
  }else if(op==="ws_upload"){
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
