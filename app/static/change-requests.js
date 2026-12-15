(() => {
  'use strict';
  const root=document.querySelector('.cr-page'), owner=root.dataset.owner==='true';
  const $=id=>document.getElementById('cr-'+id);
  let data=null, view='accepted', visible=[], selected=null;
  const labels={not_started:'Not started',in_progress:'In progress',blocked:'Blocked',completed:'Completed',cancelled:'Cancelled',accepted:'Accepted',pending:'Pending approval',rejected:'Rejected'};
  const stamp=value=>value?new Date(value).toLocaleString(): 'Not yet';
  const day=value=>new Date(value+'T12:00:00').toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'});
  const person=value=>value?value.name||value.sub:'Not yet';
  const period=s=>s.end_date<data.today?'past':s.start_date>data.today?'future':'current';
  const sprintFor=r=>data.sprints.find(s=>s.id===r.sprint_id);
  const badge=(value,label)=>`<span class="cr-badge" data-state="${esc(value)}">${esc(label||labels[value]||value)}</span>`;
  function options(id,entries){
    const select=$(id), old=select.value;
    select.innerHTML=entries.map(([value,label])=>`<option value="${esc(value)}">${esc(label)}</option>`).join('');
    if(entries.some(([value])=>value===old))select.value=old;
  }
  function populate(){
    data.sprints.sort((a,b)=>a.start_date.localeCompare(b.start_date));
    options('sprint',[['','All sprints'],['__none','Unscheduled'],...data.sprints.map(s=>[s.id,`${s.name} · ${period(s)} · ${day(s.start_date)}`])]);
    const creators=new Map(data.requests.map(r=>[r.created_by.sub,person(r.created_by)]));
    options('creator',[['','All creators'],...[...creators].sort((a,b)=>a[1].localeCompare(b[1]))]);
    options('assignee',[['','All assignees'],['__none','Unassigned'],...[...new Set(data.requests.map(r=>r.assignee).filter(Boolean))].sort().map(a=>[a,a])]);
    const counts=[
      ['Pending approval',data.requests.filter(r=>r.approval_status==='pending').length],
      ['Accepted backlog',data.requests.filter(r=>r.approval_status==='accepted').length],
      ['In progress',data.requests.filter(r=>r.approval_status==='accepted'&&r.status==='in_progress').length],
      ['Completed',data.requests.filter(r=>r.approval_status==='accepted'&&r.status==='completed').length]
    ];
    $('metrics').innerHTML=counts.map(([label,count])=>`<div class="cr-metric"><strong>${count}</strong><span>${label}</span></div>`).join('');
    $('calendar').innerHTML=data.sprints.length?data.sprints.map(s=>{
      const requests=data.requests.filter(r=>r.sprint_id===s.id&&r.approval_status==='accepted');
      return `<button type="button" class="cr-sprint-card" data-sprint="${esc(s.id)}" data-period="${period(s)}">${badge(period(s),period(s)+' sprint')}<strong>${esc(s.name)}</strong><small>${day(s.start_date)} – ${day(s.end_date)}</small><small>${requests.length} accepted · ${requests.filter(r=>r.status==='completed').length} completed</small></button>`;
    }).join(''):'<p class="muted">No sprints yet. An owner can create the first 2-week sprint.</p>';
    render();
  }
  function render(){
    if(!data)return;
    const query=$('search').value.trim().toLowerCase(), contact=$('contact').value.trim().toLowerCase();
    const from=$('from').value, through=$('through').value;
    if(from&&through&&from>through){
      $('count').textContent='Choose a creation end date on or after the start date.';
      $('list').innerHTML='';$('export').disabled=true;visible=[];return;
    }
    visible=data.requests.filter(r=>{
      const s=sprintFor(r), created=r.created_at.slice(0,10);
      const haystack=[r.id,r.title,r.details,r.success_criteria,r.contact,r.assignee,person(r.created_by),r.created_by.email,person(r.approved_by),s?.name,r.completion_notes].join(' ').toLowerCase();
      return (!view||r.approval_status===view)&&(!query||haystack.includes(query))
        &&(!$('period').value||$('period').value===(s?period(s):'unscheduled'))
        &&(!$('sprint').value||($('sprint').value==='__none'?!r.sprint_id:r.sprint_id===$('sprint').value))
        &&(!$('status').value||r.status===$('status').value)
        &&(!$('priority').value||String(r.priority)===$('priority').value)
        &&(!$('creator').value||r.created_by.sub===$('creator').value)
        &&(!$('assignee').value||($('assignee').value==='__none'?!r.assignee:r.assignee===$('assignee').value))
        &&(!contact||r.contact.toLowerCase().includes(contact))
        &&(!from||created>=from)&&(!through||created<=through);
    });
    const sort=$('sort').value;
    visible.sort((a,b)=>{
      let result=0;
      if(sort==='priority')result=a.priority-b.priority;
      else if(sort==='oldest')result=a.created_at.localeCompare(b.created_at);
      else if(sort==='title')result=a.title.localeCompare(b.title);
      else if(sort==='sprint')result=(sprintFor(a)?.start_date||'9999').localeCompare(sprintFor(b)?.start_date||'9999');
      else{const key={newest:'created_at',updated:'updated_at',started:'started_at',completed:'completed_at'}[sort];result=(b[key]||'').localeCompare(a[key]||'');}
      return result||b.created_at.localeCompare(a.created_at)||a.id.localeCompare(b.id);
    });
    $('count').textContent=`${visible.length} of ${data.requests.length} requests · ${view?labels[view]:'All approval statuses'}`;
    const extra=['status','priority','creator','assignee','contact','from','through'].filter(id=>$(id).value).length;
    $('filter-count').textContent=extra?`· ${extra} active`:'';
    $('export').disabled=false;
    $('list').innerHTML=visible.length?visible.map(r=>{
      const s=sprintFor(r);
      return `<article class="cr-request"><div><div class="cr-request-meta"><span>${esc(r.id)}</span>${badge(r.approval_status)}${r.approval_status==='accepted'?badge(r.status)+badge('priority','P'+r.priority):''}</div><h3>${esc(r.title)}</h3><p>${esc(r.details.slice(0,180))}${r.details.length>180?'…':''}</p><p>${s?esc(s.name)+' · '+day(s.start_date)+' – '+day(s.end_date):r.approval_status==='accepted'?'Unscheduled backlog':'Awaiting owner decision / not in backlog'}</p><div class="cr-request-meta"><span>By ${esc(person(r.created_by))} · ${day(r.created_at.slice(0,10))}</span><span>Assigned: ${esc(r.assignee||'Unassigned')}</span></div></div><button type="button" class="secondary" data-request="${esc(r.id)}" aria-label="View ${esc(r.id)}: ${esc(r.title)}">${owner?'Review / manage':'View details'}</button></article>`;
    }).join(''):'<div class="cr-empty"><h3>No requests in this view</h3><p>Try another sprint or clear the filters. New ideas can be submitted above.</p></div>';
  }
  async function load(button){
    $('list').setAttribute('aria-busy','true');
    try{
      const result=await api('/admin/change-requests/data',undefined,{button,label:'Loading project backlog…'});
      data=result;document.getElementById('error').textContent='';populate();
      $('new').disabled=false;if(owner)$('new-sprint').disabled=false;
    }catch(error){showActionError(error);$('count').textContent='Requests could not be loaded. Use Refresh to retry.';}
    finally{$('list').setAttribute('aria-busy','false');}
  }
  function clear(){
    for(const id of ['search','period','sprint','status','priority','creator','assignee','contact','from','through'])$(id).value='';
    $('sort').value='priority';render();
  }
  function setView(value){
    view=value;root.querySelectorAll('[data-view]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===view)));render();
  }
  function planningForm(r){
    return `<label>Title<input name="title" required maxlength="160" value="${esc(r.title)}"></label>
      <label>Owner-defined details<textarea name="details" required maxlength="10000" rows="5">${esc(r.details)}</textarea></label>
      <label>Success criteria<textarea name="success_criteria" required maxlength="5000" rows="4" placeholder="Define measurable acceptance checks.">${esc(r.success_criteria)}</textarea></label>
      <label>Contact person for reference / support<input name="contact" required maxlength="500" value="${esc(r.contact)}" placeholder="Name and email / support channel"></label>
      <div class="cr-detail-grid"><label>Priority <small>P1 is highest; P5 is lowest.</small><select name="priority">${[1,2,3,4,5].map(p=>`<option value="${p}" ${p===r.priority?'selected':''}>P${p}</option>`).join('')}</select></label>
      <label>Sprint <small>Required before starting work.</small><select name="sprint_id"><option value="">Unscheduled backlog</option>${data.sprints.map(s=>`<option value="${esc(s.id)}" ${s.id===r.sprint_id?'selected':''}>${esc(s.name)} · ${period(s)} · ${day(s.start_date)}</option>`).join('')}</select></label></div>
      <label>Assigned developer / agent <small>Optional · name, team or agent identifier</small><input name="assignee" maxlength="300" value="${esc(r.assignee)}"></label>`;
  }
  function details(r){
    selected=r.id;
    const s=sprintFor(r);
    const fields=[['Creator',person(r.created_by)+(r.created_by.email?' · '+r.created_by.email:'')],['Created',stamp(r.created_at)],
      ['Approved by',person(r.approved_by)],['Approved',stamp(r.approved_at)],['Last updated',stamp(r.updated_at)],
      ['Started',stamp(r.started_at)],['Completed',stamp(r.completed_at)],['Cancelled',stamp(r.cancelled_at)],
      ['Sprint',s?`${s.name} · ${day(s.start_date)} – ${day(s.end_date)}`:'Unscheduled'],
      ['Developer / agent',r.assignee||'Unassigned'],['Contact / support',r.contact||'Owner to define'],['Priority','P'+r.priority]];
    $('detail').innerHTML=`<div class="cr-request-meta">${esc(r.id)} ${badge(r.approval_status)} ${r.approval_status==='accepted'?badge(r.status):''}</div><h2>${esc(r.title)}</h2>
      <h3>Details &amp; scope</h3><div class="cr-detail-copy">${esc(r.details)}</div><h3>Success criteria</h3><div class="cr-detail-copy">${esc(r.success_criteria||'Owner to define before approval.')}</div>
      <dl class="cr-detail-grid">${fields.map(([key,value])=>`<div><dt>${esc(key)}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>
      ${r.decision_reason?'<h3>Owner decision</h3><div class="cr-detail-copy">'+esc(r.decision_reason)+'</div>':''}
      ${r.completion_notes?'<h3>Delivery notes / evidence</h3><div class="cr-detail-copy">'+esc(r.completion_notes)+'</div>':''}
      ${owner&&r.approval_status!=='rejected'&&!['completed','cancelled'].includes(r.status)?`<details ${r.approval_status==='pending'?'open':''}><summary>${r.approval_status==='pending'?'Review & approve':'Edit delivery plan'}</summary><form data-action="${r.approval_status==='pending'?'approve':'plan'}">${planningForm(r)}<p class="cr-dialog-error" role="alert"></p><div class="cr-dialog-actions"><button type="submit">${r.approval_status==='pending'?'Approve & accept into backlog':'Save delivery plan'}</button></div></form></details>`:''}
      ${owner&&r.approval_status==='pending'?'<details><summary>Reject proposal</summary><form data-action="reject"><label>Reason for rejection<textarea name="decision_reason" required maxlength="2000" rows="3"></textarea></label><p class="cr-dialog-error" role="alert"></p><div class="cr-dialog-actions"><button type="submit" class="danger">Reject request</button></div></form></details>':''}
      ${owner&&r.approval_status==='accepted'&&!['completed','cancelled'].includes(r.status)?`<details><summary>Update delivery status</summary><form data-action="status"><label>New status<select name="status">${Object.keys(labels).filter(key=>!['accepted','pending','rejected',r.status].includes(key)).map(key=>`<option value="${key}">${labels[key]}</option>`).join('')}</select></label><label>Delivery notes / evidence <small>Required for blocked, completed or cancelled. For completion, describe how success criteria were verified.</small><textarea name="completion_notes" maxlength="5000" rows="4">${esc(r.completion_notes)}</textarea></label><p class="cr-dialog-error" role="alert"></p><div class="cr-dialog-actions"><button type="submit">Update status</button></div></form></details>`:''}
      <details><summary>Activity history · version ${r.version}</summary><ol class="cr-history">${[...r.history].reverse().map(h=>`<li><strong>${esc(h.action)}</strong> · ${esc(person(h.actor))} · ${esc(stamp(h.at))}<details><summary>Recorded changes</summary><pre>${esc(JSON.stringify(h.changes,null,2))}</pre></details></li>`).join('')}</ol></details>`;
    if(!$('detail-dialog').open)$('detail-dialog').showModal();
  }
  root.addEventListener('click',event=>{
    const button=event.target.closest('button');if(!button)return;
    if(button.hasAttribute('data-close')){button.closest('dialog').close();return;}
    if(button.hasAttribute('data-view')){setView(button.dataset.view);return;}
    if(button.dataset.request){details(data.requests.find(r=>r.id===button.dataset.request));return;}
    if(button.dataset.sprint){clear();$('sprint').value=button.dataset.sprint;setView('accepted');$('list').scrollIntoView({block:'start',behavior:'smooth'});}
  });
  root.querySelectorAll('dialog').forEach(dialog=>dialog.addEventListener('cancel',event=>{
    if(dialog.querySelector('[aria-busy="true"]'))event.preventDefault();
  }));
  $('new').onclick=()=>{$('submit-form').reset();$('submit-form').querySelector('.cr-dialog-error').textContent='';$('submit-dialog').showModal();};
  if(owner)$('new-sprint').onclick=()=>{$('sprint-form').reset();$('sprint-form').querySelector('.cr-dialog-error').textContent='';$('sprint-dialog').showModal();};
  $('refresh').onclick=()=>load($('refresh'));$('clear').onclick=clear;
  for(const id of ['search','period','sprint','sort','status','priority','creator','assignee','contact','from','through'])$(id).addEventListener('input',render);
  root.addEventListener('submit',async event=>{
    const form=event.target;event.preventDefault();
    if(!form.checkValidity()||form.dataset.saving)return;
    form.dataset.saving='true';
    const body=Object.fromEntries(new FormData(form)), button=event.submitter;
    const closes=[...form.closest('dialog').querySelectorAll('[data-close]')];
    closes.forEach(b=>b.disabled=true);
    let url='/admin/change-requests', success='Request submitted for owner approval.';
    if(form.id==='cr-sprint-form'){url+='/sprints';success='2-week sprint created.';}
    else if(form.dataset.action){
      const current=data.requests.find(r=>r.id===selected);
      url+='/'+encodeURIComponent(current.id);body.action=form.dataset.action;body.version=current.version;
      if(['approve','plan'].includes(body.action)){body.priority=Number(body.priority);body.sprint_id=body.sprint_id||null;}
      success={approve:'Request approved and accepted into the backlog.',plan:'Delivery plan saved.',reject:'Request rejected with an owner reason.',status:'Delivery status updated.'}[body.action];
    }
    const errorBox=form.querySelector('.cr-dialog-error');errorBox.textContent='';
    try{
      const saved=await api(url,body,{button,label:'Saving change request…',success});
      if(form.dataset.action){
        data.requests=data.requests.map(r=>r.id===saved.id?saved:r);populate();details(saved);
      }else{
        if(form.id==='cr-sprint-form')data.sprints.push(saved);
        else{data.requests.push(saved);clear();setView('pending');}
        populate();form.closest('dialog').close();
      }
    }catch(error){errorBox.textContent=error.message;}
    finally{delete form.dataset.saving;closes.forEach(b=>b.disabled=false);}
  });
  $('export').onclick=()=>{
    const sprintIds=new Set(visible.map(r=>r.sprint_id));
    const output={schema_version:1,exported_at:new Date().toISOString(),scope:'Filtered review snapshot; not the live backlog',requests:visible,sprints:data.sprints.filter(s=>sprintIds.has(s.id))};
    const url=URL.createObjectURL(new Blob([JSON.stringify(output,null,2)+'\n'],{type:'application/json'})), link=document.createElement('a');
    link.href=url;link.download='CBL-change-requests-'+data.today+'.json';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
    notify('Filtered backlog JSON exported.','success');
  };
  // Keep submission disabled until the initial snapshot is loaded.
  $('new').disabled=true;if(owner)$('new-sprint').disabled=true;
  load();
})();
