(()=>{
 const desk=$('missionWorkspace'),body=$('missionWorkspaceBody'),nav=$('missionWorkspaceNav'),error=$('missionWorkspaceError')
 const leases=new Map(),drafts=new Map()
 let version=0, refresh=null, activeTab='Overview'
 async function request(path,method='GET',data){
  return (await api(path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})).json()
 }
 function action(label,fn){
  return button(label,async event=>{
   const control=event.currentTarget
   control.disabled=true;error.textContent=''
   try{await fn()}catch(err){if(desk.open)error.textContent=err.message}
   finally{control.disabled=false}
  })
 }
 function field(parent,label,{kind='input',value='',options=[]}={}){
  const control=element(kind),caption=element('label',label)
  if(kind==='select')for(const [key,text] of options)control.add(new Option(text,key))
  control.value=value??''
  caption.append(control);parent.append(caption)
  return control
 }
 function tags(value){return value.split(',').map(tag=>tag.trim()).filter(Boolean)}
 const lines=value=>value.split('\n').map(line=>line.trim()).filter(Boolean)
 function languageFields(parent,record){
  const fields={
   source_language:field(parent,'Source language',{value:record.source_language}),
   working_language:field(parent,'Working language',{value:record.working_language}),
   output_language:field(parent,'Output language',{value:record.output_language}),
  }
  return ()=>Object.fromEntries(Object.entries(fields).map(([key,input])=>[key,input.value.trim()||null]))
 }
 async function overview(turn){
  const mission=await request('/plan/mission')
  if(turn!==version)return
  const actions=element('div');actions.className='row'
  if(!$('openStudio').hidden)actions.append(button('Agents, conversations and knowledge',()=>{
   desk.close();$('openStudio').click()
  }))
  if(!$('membershipReview').hidden)actions.append(button('Membership requests',()=>{
   desk.close();$('membershipReview').click()
  }))
  actions.append(button('Files and participants',()=>desk.close()))
  if(owner)actions.append(button('Sandbox settings',()=>{desk.close();$('roomSettings').click()}))
  body.append(actions)
  const data=mission||{revision:0,mode:'manual'}
  if(!manageMission){
   body.append(element('h3','Objective'),element('p',mission?.objective||'No objective has been set.'))
   if(mission?.constraints)body.append(element('p',mission.constraints))
   return
  }
  const objective=field(body,'Objective',{kind:'textarea',value:data.objective})
  const constraints=field(body,'Constraints',{kind:'textarea',value:data.constraints})
  const mode=field(body,'Planning mode',{kind:'select',value:data.mode,options:[
   ['manual','Manual'],['hybrid','Hybrid'],['automatic','Automatic'],
  ]})
  const languages=languageFields(body,data)
  const affected=field(body,'Reopen task keys and their dependents (comma-separated)')
  body.append(action('Save objective',async()=>{
   await request('/plan/mission','PUT',{revision:data.revision,objective:objective.value,
    constraints:constraints.value,mode:mode.value,affected:tags(affected.value),...languages()})
   await render('Overview')
  }))
 }
 async function tasks(turn){
  const list=element('div')
  body.append(list)
  let requestNo=0
  async function load(){
   const check=++requestNo
   const rows=await request('/plan/tasks')
   if(turn!==version||check!==requestNo)return
   list.replaceChildren()
   if(!rows.length)list.append(element('p','No mission tasks.'))
   for(const task of rows){
    const row=element('article')
    const waiting=task.status==='waiting'&&!task.dependencies_satisfied
    row.append(element('strong',task.title),element('small',task.key+' · '+(waiting?'waiting on dependencies':task.status)),
     element('p',task.instructions),element('p','Completion criteria: '+task.criteria))
    if(task.depends_on.length)row.append(element('small','Depends on '+task.depends_on.join(', ')))
    if(task.result)row.append(element('p',task.result))
    if(task.status==='waiting'&&task.dependencies_satisfied&&!task.assignee&&canWrite){
     row.append(action('Claim '+task.key,async()=>{
      const claimed=await request('/plan/claim?key='+encodeURIComponent(task.key),'POST')
      if(!claimed)throw Error('This task is no longer available.')
      leases.set(task.key,claimed.lease);await load()
     }))
    }
    const token=leases.get(task.key)
    if(token&&task.status==='running'){
     const result=field(row,'Result or blocker',{kind:'textarea',value:drafts.get(task.key)})
     result.oninput=()=>drafts.set(task.key,result.value)
     row.append(action('Complete '+task.key,async()=>{
      await request('/plan/tasks/'+task.key+'/result','POST',{lease:token,outcome:'completed',result:result.value})
      leases.delete(task.key);drafts.delete(task.key);await load()
     }),action('Ask for clarification',async()=>{
      await request('/plan/tasks/'+task.key+'/question','POST',{lease:token,question:result.value})
      leases.delete(task.key);drafts.delete(task.key);await load()
     }))
    }
    list.append(row)
   }
  }
  refresh=load
  if(manageMission){
   const form=element('section'),agents=await request('/agents')
   if(turn!==version)return
   const key=field(form,'Task key'),title=field(form,'Task title')
   const instructions=field(form,'Task instructions',{kind:'textarea'}),criteria=field(form,'Completion criteria')
   const depends=field(form,'Dependency task keys (comma-separated)')
   const technology=field(form,'Technologies (comma-separated)')
   const needs=field(form,'Needs from the agent, such as commands.run (comma-separated, ! asks for proof)')
   const reviews=field(form,'Independent agent reviews before acceptance',{kind:'select',options:[['0','None'],['1','1'],['2','2'],['3','3']]})
   const files=field(form,'Files that the result must have, such as *.md (comma-separated)')
   const tests=field(form,'Passed tests of the exact code',{kind:'select',options:[['','Not required'],['1','Required']]})
   const evidence=field(form,'Cited findings that the result must have',{kind:'select',options:[['0','None'],['1','1'],['2','2'],['3','3'],['5','5']]})
   const second=field(form,'Who accepts the result',{kind:'select',options:[['','Any coordinator'],['1','Not the person who started the run']]})
   const format=field(form,'Format of the result',{kind:'select',options:[['','Any'],['text','Text'],['markdown','Markdown'],['json','JSON'],['csv','CSV']]})
   const conditions=field(form,'What must be true, one condition per line',{kind:'textarea'})
   const failures=field(form,'What must not happen, one per line',{kind:'textarea'})
   const verification=field(form,'How to verify it')
   const other=field(form,'Reviewers',{kind:'select',options:[['','Any agent that did not work on it'],['1','Only with another tool or model']]})
   const language=languageFields(form,{})
   const assignee=field(form,'Assigned agent',{kind:'select',options:[
    ['','Unassigned'],...agents.filter(agent=>agent.shared).map(agent=>[agent.id,agent.name]),
   ]})
   form.append(action('Add task',async()=>{
    await request('/plan/tasks','PUT',{key:key.value,title:title.value,instructions:instructions.value,
     criteria:criteria.value,depends_on:tags(depends.value),technologies:tags(technology.value),
     requires:tags(needs.value).map(item=>({capability:item.replace(/!$/,''),verified:item.endsWith('!')})),
     reviews:Number(reviews.value),contract:[files,format,conditions,failures,verification,tests,other,second].some(input=>input.value.trim())||evidence.value!=='0'?
      {format:format.value,conditions:lines(conditions.value),failures:lines(failures.value),verification:verification.value,other_model:Boolean(other.value),files:tags(files.value),tests:Boolean(tests.value),evidence:Number(evidence.value),second_person:Boolean(second.value)}:null,
assignee:assignee.value||null,...language()})
    key.value=title.value=instructions.value=criteria.value=depends.value=conditions.value=failures.value=verification.value='';await load()
   }))
   const detail=element('details');detail.append(element('summary','New task'),form);body.append(detail)
  }
  await load()
 }
 async function inbox(turn){
  const [proposals,questions]=await Promise.all([request('/plan/proposals'),request('/plan/questions')])
  if(turn!==version)return
  body.append(element('h3','Plan proposals'))
  if(!proposals.length)body.append(element('p','No proposals.'))
  for(const proposal of proposals){
   const row=element('article')
   row.append(element('strong',proposal.author+' · '+proposal.state),element('p',proposal.rationale))
   const list=element('ul')
   for(const task of proposal.tasks)list.append(element('li',task.title))
   row.append(list)
   if(manageMission&&proposal.state==='pending')for(const review of ['accept','reject']){
    row.append(action(review==='accept'?'Accept proposal':'Reject proposal',async()=>{
     await request('/plan/proposals/'+proposal.id,'POST',{action:review});await render('Inbox')
    }))
   }
   body.append(row)
  }
  body.append(element('h3','Clarifications'))
  if(!questions.length)body.append(element('p','No questions.'))
  for(const question of questions){
   const row=element('article')
   row.append(element('strong',question.task+' · '+question.author),element('p',question.question))
   if(question.answer)row.append(element('p',question.answer))
   else if(question.superseded)row.append(element('small','Superseded'))
   else if(manageMission){
    const answer=field(row,'Answer')
    row.append(action('Send answer',async()=>{
     await request('/plan/questions/'+question.id,'POST',{answer:answer.value});await render('Inbox')
    }))
   }
   body.append(row)
  }
 }
 async function activity(turn){
  const list=element('div')
  let after=0,loading=false
  const labels={
   'mission.revised':'Revised the objective','task.created':'Added a task','task.started':'Claimed a task',
   'task.completed':'Completed a task','task.question':'Requested clarification','task.answered':'Answered a question',
  }
  async function read(){
   if(loading)return
   loading=true
   try{
    let rows
    do{
     rows=await request('/plan/events?after='+after)
     if(turn!==version)return
     for(const event of rows){
      const row=element('article')
      row.append(element('strong',labels[event.kind]||event.kind.replaceAll('.',' ').replaceAll('_',' ')),
       element('small',[event.task,event.actor,new Date(event.created).toLocaleString()].filter(Boolean).join(' · ')))
      list.prepend(row)
      if(list.childElementCount>100)list.lastChild.remove()
      after=event.cursor
     }
    }while(rows.length===100)
   }finally{loading=false}
  }
  body.append(list);refresh=read;await read()
 }
 async function usage(turn){
  const summary=await request('/usage')
  if(turn!==version)return
  const metric=element('dl')
  for(const [label,value] of [
   ['Charged tokens',summary.charged_tokens],['Reserved tokens',summary.reserved_tokens],
   ['Remaining tokens',summary.remaining_tokens],['Runs awaiting reconciliation',summary.indeterminate_runs],
  ])metric.append(element('dt',label),element('dd',value.toLocaleString()))
  const tokens=field(body,'Sandbox token limit',{value:summary.token_limit})
  tokens.type='number';tokens.min='0'
  body.prepend(metric)
  body.append(action('Save token limit',async()=>{
   await request('/usage/budget','PUT',{tokens:tokens.valueAsNumber});await render('Usage')
  }))
 }
 const views={Overview:overview,Tasks:tasks,Inbox:inbox,Activity:activity,Usage:usage}
 async function render(tab){
  activeTab=tab
  const turn=++version
  body.replaceChildren();error.textContent='';refresh=null
  for(const el of nav.children)el.setAttribute('aria-pressed',String(el.textContent===tab))
  await views[tab](turn)
 }
 for(const tab of Object.keys(views)){
  const control=action(tab,()=>render(tab))
  nav.append(control)
 }
 $('openMissionWorkspace').onclick=()=>{
  nav.lastChild.hidden=!manageMission
  desk.showModal();render('Overview').catch(err=>error.textContent=err.message)
 }
 $('closeMissionWorkspace').onclick=()=>desk.close()
 desk.onclose=()=>{version++;refresh=null;body.replaceChildren()}
 window.addEventListener('mesh-mission-events',()=>{
  if(desk.open&&refresh)refresh().catch(err=>error.textContent=err.message)
 })
 window.setInterval(()=>{
  if(!authorization||!leases.size)return
  for(const [task,lease] of leases)request('/plan/tasks/'+task+'/heartbeat?lease='+lease,'POST')
   .catch(()=>leases.delete(task))
 },20000)
 window.addEventListener('mesh-room-ended',()=>{leases.clear();drafts.clear()})
})()
