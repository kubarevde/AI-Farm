
const modelRoleNames={teacher:"Учитель",student:"Ученик",executor:"Исполнитель",examiner:"Экзаменатор",critic:"Критик",orchestrator:"Оркестратор"};
const armNames={bare:"Без опыта",memory:"Только память",skill:"Только Skill",full:"Память и Skill",previous:"Предыдущий Skill"};
let selectedProfile=null;
let slotBusy=false;
function studyOptions(){
  return `<div><label for="module">Учебный модуль</label><select id="module" name="module">${options(state.modules[form.role],form.module)}</select></div>
    <div><label for="job_role">Функция модели</label><select id="job_role" name="job_role">${options(Object.fromEntries(state.models[form.model].model_roles.map(r=>[r,modelRoleNames[r]])),form.job_role)}</select></div>`;
}
function seriesCards(){
  const cards=state.series.map(s=>{
    const next=s.slots.find(t=>!["passed","failed","running"].includes(t.status)&&(s.skill||t.arm==="bare"));
    const armLabel=arm=>s.tool_version&&["skill","previous"].includes(arm)?armNames[arm]+" + инструмент":s.tool_version&&arm==="full"?"Память, Skill и инструмент":armNames[arm];
    const done=s.slots.filter(t=>["passed","failed"].includes(t.status)).length;
    const cells=s.results.map(r=>`<tr><th>${esc(r.model)} · ${armLabel(r.arm)}</th><td>${r.passed}/${r.n}</td><td>${r.quality} ± ${r.spread}</td><td>${r.critical}</td><td>${r.requirements}/3</td><td>${r.tokens}${r.reserved?" (есть резерв)":""}</td><td>${r.seconds}</td></tr>`).join("");
    const trace=s.results.map(r=>`<p>${esc(r.model)} · ${armLabel(r.arm)} · ${esc(r.trajectory.join(" / "))}</p>`).join("");
    const terms=Object.entries(s.snapshots).map(([k,v])=>`<p>${esc(k)} · ${esc(v.revision)} · ${esc(v.evidence)} · ${esc(JSON.stringify(v.generation))}</p>`).join("");
    return panel(`<h3>${roleTitle(s.role)} · ${esc(state.modules[s.role][s.module])}</h3><p>${esc(s.project)} · уровень ${s.level} · ${s.size} заданий · выполнено ${done}/${s.slots.length}</p>
      <p>${s.design==="longitudinal"?"До и после обучения":"Перенос опыта"} · ${s.skill?`Skill #${s.skill}${s.tool_version?` · инструмент #${s.tool_version}`:""}`:"ожидается фиксация опыта"}</p>
      ${next?btn("trial",`Запустить №${next.ordinal} · ${next.model} · ${armLabel(next.arm)}`,next.id):(!s.complete&&!s.skill?btn("freeze","Зафиксировать опыт после обучения",s.id):"")}
      ${cells?`<div class="scrolltable"><table><thead><tr><th>Условие</th><th>Сдано</th><th>F1 ± σ</th><th>Критич.</th><th>Критерии</th><th>Токены</th><th>Секунды</th></tr></thead><tbody>${cells}</tbody></table></div><details><summary>F1 по заданиям и версии моделей</summary>${trace}${terms}</details>`:""}
      ${s.effects.map(e=>`<p class="meta">${esc(e.left[0])} · ${armLabel(e.left[1])} против ${esc(e.right[0])} · ${armLabel(e.right[1])}: Δ F1 ${e.f1_delta} п.п., ухудшений ${e.regressed}/${e.n}</p>`).join("")}
      <p>Минимально достаточный профиль · ${esc(s.recommended||"недостаточно применимых измерений")}</p>`);
  });
  return `<section class="section"><h2>Серии испытаний</h2>${btn("series","Создать серию")}<div class="report-list">${cards.join("")}</div></section>`;
}
function trainingData(){
  const purposes=["fine-tuning","lora","qlora","distillation"];
  const rows=state.examples.map(x=>`<div class="row"><div>${esc(x.run.slice(0,8))}<br><small>${esc(JSON.parse(x.rights).join(", ")||"Экспорт закрыт")}</small></div>${btn("license","Права на пример",x.run)}</div>`).join("");
  return `<section class="panel section"><h2>Учебные примеры</h2>${rows||"<p>Примеры появятся после успешно проверенной практики.</p>"}<div class="actions">${purposes.map(p=>`<a href="/api/export?use=${p}" download>JSONL · ${p}</a>`).join("")}</div></section>`;
}
async function displayProfile(role,model,project){
  const p=await api("/api/profile?"+new URLSearchParams({role,model,project}));
  selectedProfile=p;
  dialog.querySelector("h2").textContent="Профессиональный профиль";
  const body=document.querySelector("#record");
  const plan=p.plan;
  body.innerHTML=`<h3>${roleTitle(role)}</h3><p>${esc(project)} · ${esc(model)}</p>
    ${formField("Исполнитель для диагностики",`<select id="profile-model">${options(Object.fromEntries(Object.entries(state.models).map(([n,m])=>[n,m.label])),model)}</select>`)}
    <h3>Карта компетенций</h3>${p.portable.map(c=>`<p>${esc(state.modules[role][c.module])} · уровень ${c.level}<br><small>${c.evidence.map(e=>esc(`${e.model} · ${e.kind}`)).join(", ")}</small></p>`).join("")||"<p>Подтверждений пока нет.</p>"}
    <h3>Следующее занятие</h3><p>${esc(plan.reason)} ${esc(state.modules[role][plan.module])} · уровень ${plan.level}</p>${btn("adapt","Открыть рекомендованное занятие")}
    <h3>Испытания выбранной модели</h3>${p.map.map(c=>`<p>${esc(state.modules[role][c.module])} · ${c.level} · сдано ${c.passed}/${c.attempts}${c.degraded?" · выявлено ухудшение":""}</p>`).join("")||"<p>Нужна диагностика.</p>"}
    <details><summary>История и освоенные Skills</summary>${p.skills.map(s=>`<p>Skill #${s.id} · v${s.version}</p>`).join("")}${p.history.map(r=>`<p>${date(r.started)} · ${esc(r.model)} · ${esc(modes[r.mode])} · ${esc(labels[r.status])}</p>`).join("")}</details>`;
  body.querySelector("#profile-model").onchange=e=>displayProfile(role,e.target.value,project).catch(err=>feedback.textContent=err.message);
  if(!dialog.open)dialog.showModal();
}
async function engineAction(op,id){
  if(op==="profile")return displayProfile(id,form.model,form.project);
  if(op==="adapt"){
    const p=selectedProfile;
    return setupRun({role:p.role,model:p.model,project:p.project,mode:p.plan.mode,level:p.plan.level,module:p.plan.module});
  }
  if(op==="freeze")return mutate("series_freeze",{series:id});
  if(op==="series"){
    const models=Object.entries(state.models).filter(([n,m])=>m.enabled&&m.model_roles.includes("executor"));
    const names=models.map(([n,m])=>`<label class="choice"><input type="checkbox" name="models" value="${esc(n)}" ${n===form.model?"checked":""}>${esc(m.label)}</label>`).join("");
    return editor(op,formField("Специализация",`<select name="role">${options(Object.fromEntries(Object.entries(state.roles).map(([k,r])=>[k,r.name])),form.role)}</select>`)+
      formField("Модуль",`<select name="module">${options(state.modules[form.role],form.module)}</select>`)+
      formField("План",'<select name="design"><option value="longitudinal">До и после обучения</option><option value="transfer">Перенос проверенного навыка</option></select>')+
      formField("Номер проверенного Skill для переноса (по умолчанию активный)",'<input name="candidate" type="number" min="1">')+
      formField("Версия инструмента для приёмки изменений",`<select name="tool_version"><option value="">Без программы</option>${state.tools.filter(t=>t.approved).map(t=>`<option value="${t.id}">v${t.number}</option>`).join("")}</select>`)+
      formField("Уровень",`<select name="level">${options(levels,form.level)}</select>`)+formField("Число разных заданий",'<input type="number" required name="size" value="3" min="3" max="10">')+
      formField("Проект",`<input required maxlength="100" name="project" value="${esc(form.project)}">`)+`<fieldset><legend>Исполнители</legend>${names}</fieldset>`);
  }
  if(op==="license"){
    const x=state.examples.find(r=>r.run===id);
    const rights=JSON.parse(x.rights);
    return editor(op,["fine-tuning","lora","qlora","distillation"].map(u=>`<label class="choice"><input type="checkbox" name="uses" value="${u}" ${rights.includes(u)?"checked":""}>${u}</label>`).join("")+
      formField("Основание прав на вход, ответ и производные материалы",`<textarea name="basis" maxlength="400">${esc(x.basis)}</textarea>`),{run:id});
  }
  if(op==="trial"){
    if(slotBusy)return;
    slotBusy=true;
    try {
      const r=await api("/api/runs",{method:"POST",headers:{"Content-Type":"application/json","X-Academy-Request":"manual"},body:JSON.stringify({slot:id,id:newRunId()})});
      await refresh();
      feedback.textContent="Испытание · "+labels[r.status];
    } finally { slotBusy=false; }
  }
}

