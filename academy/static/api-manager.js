const dmStates={unknown:"Не проверен",checking:"Проверяется",catalog_ready:"Каталог получен",working:"Ответ проверен",
  authorization:"Ошибка авторизации",insufficient_quota:"Недостаточная квота",access_denied:"Доступ ограничен",
  rate_limit:"Ограничение частоты",upstream_unavailable:"Временная недоступность",unknown_outcome:"Исход неизвестен",
  response_model_mismatch:"Другая модель в ответе",invalid_response:"Несовместимый ответ",not_verified:"Генерация не проверена",
  catalog_partial:"Каталог получен частично",catalog_invalid_entries:"В каталоге нет подходящих записей",
  catalog_invalid_or_unreachable:"Каталог недоступен или несовместим"};
const dmKinds={unknown:"Неизвестно",text:"Текст",multimodal:"Мультимодальная",specialized:"Специализированная"};
const dmScenarios={academy:"Академия",router:"Маршрутизатор",team:"Команды",workspace:"Рабочие пространства",
  orchestration:"Динамические графы",factory:"Фабрика Skills",selfdev:"Self-Development"};
let dmCurrent=null;
let dmDiagnostic=null;

function dmStatus(value){
  return dmStates[value]||value||"Неизвестно";
}
function managerPanel(){
  const data=state.provider_manager;
  return panel(`<h2>Поставщики API</h2>${btn("pm_new","Добавить поставщика")}
    ${data.providers.map(p=>`<article><h3>${esc(p.label)}</h3><p>${esc(p.enabled?dmStatus(p.blocked||p.health):"Отключён")}
      · обнаружено ${p.detected} · разрешено ${p.allowed} · отвечало ${p.tested}</p>
      <p>${p.has_key?"Ключ сохранён ••••••••":"Ключ отозван"} · ${p.usage.day.remaining_calls} вызовов осталось сегодня</p>
      ${btn("pm_open","Управление поставщиком",p.id)}</article>`).join("")}
    ${data.legacy.length?`<p>Профили ACADEMY_PROVIDERS · ${esc(data.legacy.map(p=>p.id).join(", "))}</p>`:""}`);
}
function checkField(label,name,checked,value="yes"){
  return formField(label,`<input type="checkbox" name="${name}" value="${value}" ${checked?"checked":""}>`);
}

function numberField(label,name,value,min,max){
  return formField(label,`<input type="number" name="${name}" min="${min}" max="${max}" value="${esc(value)}" required>`);
}

function managerEditor(op,p){
  dialog.close();
  const c=p?.settings||{};
  return editor(op,
    formField("Профиль поставщика",`<select name="preset">${options({reformboss:"ИИШКО Gateway",openai:"Свой OpenAI-compatible API"},p?.preset||"reformboss")}</select>`)+
    formField("Название поставщика",`<input name="label" maxlength="80" required value="${esc(p?.label||"ИИШКО Gateway")}">`)+
    formField("Base URL",`<input type="url" name="url" value="${esc(p?.url||"https://api.reformboss.com/v1")}" maxlength="512">`)+
    formField("API-ключ",`<input name="api_key" type="password" autocomplete="new-password" maxlength="2048" ${p?"":"required"}>`)+
    formField("Группа аккаунта",`<input name="account" value="${esc(p?.account||"")}" maxlength="80" placeholder="По умолчанию домен API">`)+
    checkField("Разрешаю запрос каталога", "catalog_allowed",c.catalog_allowed)+
    checkField("Разрешаю генерацию в выбранных сценариях","use_allowed",c.use_allowed)+
    formField("Условия использования",`<input name="terms" maxlength="300" value="${esc(c.terms||"")}">`)+
    formField("Тарификация",`<select name="billing">${options({token:"По токенам",subscription:"Покрыто подпиской"},c.billing||"token")}</select>`)+
    numberField("Денежный лимит в день, микродолл.","daily_usd_micro",c.daily_usd_micro??0,0,1e11)+
    numberField("Денежный лимит в месяц, микродолл.","monthly_usd_micro",c.monthly_usd_micro??0,0,1e12)+
    numberField("Вызовов в день","daily_calls",c.daily_calls??12,1,100000)+
    numberField("Вызовов в месяц","monthly_calls",c.monthly_calls??120,1,1000000)+
    numberField("Токенов в день","daily_tokens",c.daily_tokens??16000,1,100000000)+
    numberField("Токенов в месяц","monthly_tokens",c.monthly_tokens??100000,1,1000000000)+
    numberField("Параллельность","parallel",c.parallel??1,1,8)+
    numberField("Интервал каталога, с","catalog_interval",c.catalog_interval??60,30,86400)+
    Object.entries(dmScenarios).map(([id,label])=>checkField(label,"scope_"+id,c.scenarios?.includes(id))).join(""),
    p?{id:p.id,rev:p.rev}:{});
}

async function managerOpen(id){
  const row=state.provider_manager.providers.find(p=>p.id===id);
  if(!row)return;
  const catalog=await api("/api/api-manager/catalog/"+encodeURIComponent(id));
  dmCurrent={row,catalog};
  dialog.querySelector("h2").textContent=row.label;
  const available=catalog.models;
  const importNotice=catalog.events.find(e=>e.action==="catalog"&&e.code===row.health)?.detail;
  document.querySelector("#record").innerHTML=`<p>${esc(row.url)} · ${esc(row.enabled?dmStatus(row.blocked||row.health):"Отключён")}</p>
    <p>${row.has_key?"Ключ ••••••••":"Ключ отсутствует"}</p>
    ${btn("pm_edit","Настроить ограничения и ключ")}
    ${row.enabled&&row.has_key?btn("pm_refresh",row.checked?"Обновить список моделей":"Проверить подключение и получить каталог"):""}
    ${btn("pm_toggle",row.enabled?"Отключить поставщика":"Подключить поставщика",row.enabled?"disable":"enable")}
    ${row.has_key?btn("pm_revoke","Удалить сохранённый ключ"):""}
    ${row.blocked?btn("pm_ack","Подтвердить разбор приостановки"):""}
    ${btn("pm_manual","Добавить модель вручную")}
    <details><summary>Расход и ограничения</summary><pre>${esc(JSON.stringify({usage:row.usage,settings:row.settings},null,2))}</pre></details>
    ${catalog.diagnostics.length?`<details><summary>Сохранённые планы диагностики</summary><ul>${catalog.diagnostics.map(p=>
      `<li>${esc(p.mode)} · ${esc(state.models[p.model]?.label||p.model)} ${btn("pm_diag_open","Открыть план",p.id)}</li>`).join("")}</ul></details>`:""}
    <h3>Каталог</h3>
    ${importNotice?`<p class="notice">${esc(importNotice)}</p>`:""}
    <p>Обнаружено ${row.detected} · разрешено ${row.allowed} · ответили в текущей ревизии ${row.tested}</p>
    ${available.length?`<div class="form-grid">${formField("Поиск по ID модели",'<input type="search" id="catalog-search">')}
    ${formField("Тип модели",`<select id="catalog-kind">${options({"":"Все типы",...dmKinds},"")}</select>`)}</div>`:""}
    ${available.length?btn("pm_allow","Разрешить выбранные")+btn("pm_deny","Запретить выбранные"):""}
    <div id="pm-choices">${available.map(m=>{
      const meta={...m.catalog,...m.operator};
      return `<article data-kind="${esc(meta.kind||"unknown")}"><label><input type="checkbox" value="${esc(m.id)}"> ${esc(m.external)}</label>
        <p>${esc(dmKinds[meta.kind]||"Неизвестно")} · ${esc(m.presence==="missing"?"Исчезла":m.usable?"Допущена":m.allowed?"Нужны настройки или доступ":"Не разрешена")}
          · ${esc(dmStatus(m.health))} · окно ${esc(meta.context??"неизвестно")}</p>
        ${btn("pm_model","Настроить модель",m.id)}
        ${m.usable&&row.settings.scenarios.includes("academy")?btn("pm_diagnostic","Подготовить диагностику",m.id):""}
        ${btn("pm_detail","Метаданные, компетенции и журнал",m.id)}<div class="model-details" hidden></div></article>`;
    }).join("")}</div>
    <details><summary>События поставщика</summary><pre>${esc(JSON.stringify(catalog.events,null,2))}</pre></details>`;
  if(!dialog.open)dialog.showModal();
  const search=document.querySelector("#catalog-search"), kind=document.querySelector("#catalog-kind");
  const filter=()=>{
    for(const entry of document.querySelectorAll("#pm-choices article")){
      const name=entry.querySelector("label").textContent.toLowerCase();
      entry.hidden=!name.includes(search.value.toLowerCase())||Boolean(kind.value&&kind.value!==entry.dataset.kind);
    }
  };
  if(search){search.oninput=filter;kind.onchange=filter;}
}

function managerModel(op,id){
  const entry=dmCurrent.catalog.models.find(m=>m.id===id);
  const known=entry?{...entry.catalog,...entry.operator}:{};
  dialog.close();
  const manual=entry?"":formField("Точный ID модели",'<input name="external" maxlength="200" required>');
  const optional=(label,key)=>formField(label,`<input type="number" min="0" name="${key}" value="${esc(known[key]??"")}">`);
  return editor(op,manual+
    formField("Тип модели",`<select name="kind">${options(dmKinds,known.kind||"unknown")}</select>`)+
    formField("Версия модели",`<input name="revision" value="${esc(known.revision||"")}" maxlength="100">`)+
    optional("Контекстное окно","context")+optional("Микродолларов за миллион входных токенов","input_usd_micro_per_million")+
    optional("Микродолларов за миллион выходных токенов","output_usd_micro_per_million")+
    optional("Ранг ёмкости для подтверждаемой замены","capacity_rank"),
    {id:dmCurrent.row.id,model:entry?.id||null});
}

function managerDiagnostic(data){
  dmDiagnostic=data;
  dialog.querySelector("h2").textContent="Диагностика модели";
  document.querySelector("#record").innerHTML=`<p>Подготовлено вызовов ${data.calls} · верхняя оценка токенов ${data.max_tokens}</p>
    <p>Оценка расходов ${esc(data.estimated_max_usd_micro??"по условиям подписки")}</p>
    <ul>${data.slots.map((slot,i)=>`<li>${esc(state.roles[slot.role]?.name||slot.role)} · уровень ${slot.level}
      ${slot.result?esc(slot.result.status):btn("pm_diag_step","Подтвердить диагностический вызов",i)}</li>`).join("")}</ul>`;
  if(!dialog.open)dialog.showModal();
}

async function providerAction(op,id){
  if(op==="pm_new")return managerEditor(op);
  if(op==="pm_open")return managerOpen(id);
  if(op==="pm_detail"){
    const model=dmCurrent.catalog.models.find(m=>m.id===id);
    const trigger=[...document.querySelectorAll('[data-op="pm_detail"]')].find(x=>x.dataset.id===id);
    const box=trigger?.closest("article")?.querySelector(".model-details");
    if(box&&model){
      box.hidden=!box.hidden;
      trigger.setAttribute("aria-expanded",String(!box.hidden));
      if(!box.hidden){
        const meta={...model.catalog,...model.operator};
        box.innerHTML=`<p>Вход / выход за 1 млн токенов · ${meta.input_usd_micro_per_million==null?"ставка неизвестна":money(meta.input_usd_micro_per_million)} /
          ${meta.output_usd_micro_per_million==null?"ставка неизвестна":money(meta.output_usd_micro_per_million)}</p>
          <p>Подтверждённых экзаменов в показанной истории: ${model.verified.length}.</p>
          <details><summary>Технические подробности</summary><pre>${esc(JSON.stringify(model,null,2))}</pre></details>`;
      }
    }
    return;
  }
  const current=dmCurrent?.row;
  if(op==="pm_diag_open")return managerDiagnostic(await api("/api/api-manager/diagnostics/"+encodeURIComponent(id)));
  if(op==="pm_diag_step"){
    await factoryRequest("/api/api-manager/diagnostics/step",{id:dmDiagnostic.id,index:Number(id)});
    await refresh();
    return managerDiagnostic(await api("/api/api-manager/diagnostics/"+encodeURIComponent(dmDiagnostic.id)));
  }
  if(op==="pm_edit")return managerEditor(op,current);
  if(op==="pm_model"||op==="pm_manual")return managerModel(op,id);
  if(op==="pm_diagnostic"){
    dialog.close();
    return editor(op,formField("Режим диагностики",`<select name="depth">${options({quick:"Быстрая",standard:"Стандартная",deep:"Углублённая"},"quick")}</select>`),
      {model:id,project:form.project});
  }
  const action={pm_toggle:id,pm_revoke:"revoke",pm_ack:"acknowledge"}[op];
  if(op==="pm_refresh")await factoryRequest("/api/api-manager/refresh",{id:current.id});
  else if(action)await factoryRequest("/api/api-manager/state",{id:current.id,action});
  else{
    const models=[...document.querySelectorAll("#pm-choices input:checked")].map(x=>x.value);
    await factoryRequest("/api/api-manager/models",{id:current.id,models,allowed:op==="pm_allow"});
  }
  await refresh();
  return managerOpen(current.id);
}

async function providerSubmit(op,req){
  if(op==="pm_diagnostic"){
    const proposal=await factoryRequest("/api/api-manager/diagnostics",req);
    document.querySelector("#editor").close();
    if(page()==="setup")markSetup({diagnostic:proposal.id});
    return managerDiagnostic(proposal);
  }
  if(op==="pm_model"||op==="pm_manual"){
    const {id,model,external,kind,revision,...fields}=req;
    const metadata={kind,revision:revision||null};
    for(const [key,value] of Object.entries(fields))metadata[key]=value===""?null:Number(value);
    await factoryRequest("/api/api-manager/model",{id,model,external,metadata});
    await refresh();
    document.querySelector("#editor").close();
    return managerOpen(id);
  }
  const settings={billing:req.billing,use_allowed:req.use_allowed==="yes",catalog_allowed:req.catalog_allowed==="yes",
    terms:req.terms||"Условия не подтверждены",
    scenarios:Object.keys(dmScenarios).filter(k=>req["scope_"+k]==="yes")};
  for(const key of ["daily_usd_micro","monthly_usd_micro","daily_calls","monthly_calls","daily_tokens","monthly_tokens","parallel","catalog_interval"])
    settings[key]=Number(req[key]);
  const result=await factoryRequest("/api/api-manager/providers",{id:req.id,rev:req.rev,label:req.label,preset:req.preset,url:req.url,
    account:req.account||undefined,key:req.api_key||undefined,settings});
  if(page()==="setup")markSetup({provider:result.id});
  await refresh();
  document.querySelector("#editor").close();
  return managerOpen(result.id);
}
