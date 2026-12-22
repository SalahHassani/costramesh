(()=>{
 const modal=$('virtualOffice'), rail=$('officeRail'), panel=$('officePanel'), error=$('officeError')
 const pages=['Overview','Mission','Agents','Conversations','Knowledge','Files','Execution','Activity','Usage','Settings']
 const labels={ready:'Queued',running:'Running',waiting_for_tool:'Awaiting tool',waiting_for_human:'Awaiting answer',verifying:'Ready for review',indeterminate:'Needs reconciliation'}
 let tab='Overview', turn=0, refresh=null, debounce, sequence=0
 const drafts=new Map()
 const expanded=new Set()
 const state=value=>labels[value]||value.charAt(0).toUpperCase()+value.slice(1).replaceAll('_',' ')
 const time=value=>value?new Date(value).toLocaleString():''
 const number=value=>Number(value).toLocaleString()
 function typed(tag,text,style){
  const node=element(tag,text??'')
  if(style)node.className=style
  return node
 }
 const row=()=>typed('div','','officeRow')
 const list=()=>typed('div','','officeCards')
 const empty=text=>typed('p',text,'officeEmpty')
 function card(title,tag){
  const node=typed('article','','officeCard'), line=row()
  line.append(typed('h3',title))
  if(tag)line.append(typed('span',state(tag),'officeBadge state-'+tag))
  node.append(line)
  return node
 }
 function action(label,fn,primary=false){
  const control=button(label,async()=>{
   control.disabled=true;error.textContent=''
   try{await fn()}catch(err){if(modal.open)error.textContent=err.message}
   finally{control.disabled=false}
  })
  if(primary)control.className='officePrimary'
  return control
 }
 function field(parent,label,{type='text',options=[],value}={}){
  const caption=typed('label',label)
  const input=typed(type==='select'?'select':type==='textarea'?'textarea':'input')
  if(type==='select')for(const [id,title] of options)input.add(new Option(title,id))
  else if(type!=='textarea')input.type=type
  if(type==='checkbox')input.checked=!!value
  else if(value!==undefined)input.value=value
  if(type==='number')input.min='0'
  caption.append(input);parent.append(caption)
  return input
 }
 function write(target,items,render,fallback){
  target.replaceChildren(...(items.length?items.map(render):[empty(fallback)]))
 }
 async function request(path,method='GET',data){
  return (await api(path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})).json()
 }
 function source(view,loader,render){
  let issued=0
  async function load(){
   const requestId=++issued,result=await loader()
   if(view===turn&&requestId===issued)render(result)
  }
  refresh=load
  return load()
 }
 function openLegacy(id,subnav,subtab){
  modal.close();$(id).click()
  if(subnav)[...$(subnav).children].find(control=>control.textContent===subtab)?.click()
 }
 function eventCard(event){
  const node=card(event.kind.replaceAll('.',' ').replaceAll('_',' '))
  node.append(typed('p',[event.task,event.actor,time(event.created)].filter(Boolean).join(' · '),'officeMuted'))
  return node
 }
 async function overview(view){
  const hero=typed('section','','officeHero'),metrics=typed('div','','officeMetrics'),blockers=list(),activity=list()
  panel.append(hero,metrics,typed('h3','Needs attention'),blockers,typed('h3','Recent activity'),activity)
  await source(view,()=>Promise.all([
   request('/plan/mission'),request('/plan/tasks'),request('/runtime/runs'),request('/plan/events?after='+Math.max(0,missionCursor-100)),
   manageMission?request('/operations/state'):null,
  ]),([mission,tasks,runs,events,operations])=>{
   const decisions=runs.filter(run=>['waiting_for_human','verifying','indeterminate'].includes(run.state)||
    (run.state==='waiting_for_tool'&&run.checkpoint.tool_review&&!run.checkpoint.tool_approved))
   const active=runs.filter(run=>['ready','running','waiting_for_tool'].includes(run.state)).length
   const complete=tasks.filter(task=>task.status==='completed').length
   const links=row()
   links.append(action('View mission',()=>navigate('Mission'),true),action('View runs',()=>navigate('Execution')))
   hero.replaceChildren(typed('small',mission?'Mission revision '+mission.revision:'Primary mission'),typed('h3',mission?.objective||'Set a workspace objective'))
   if(mission?.constraints)hero.append(typed('p',mission.constraints))
   if(mission&&operations){
    links.append(action(operations.halted?'Resume mission':'Stop mission',async()=>{
     if(!operations.halted&&!confirm('Stop new agent steps and tool calls in this mission?'))return
     await request('/operations/stop','PUT',{halted:!operations.halted});await refresh?.()
    }))
    const finished=tasks.length&&tasks.every(task=>['completed','cancelled'].includes(task.status))
    if(finished&&!operations.mission_accepted)links.append(action('Accept mission',async()=>{
     await request('/operations/accept','POST',{revision:mission.revision});await refresh?.()
    }))
    if(operations.halted)hero.append(typed('p','The mission is stopped. No new agent steps will start.'))
    if(operations.mission_accepted)hero.append(typed('p','Accepted by '+operations.accepted_by+'.'))
   }
   hero.append(links)
   metrics.replaceChildren(...[
    ['Tasks completed',complete+' / '+tasks.length],['Active runs',active],['Human decisions',decisions.length],
   ].map(([label,value])=>{
    const item=typed('div','','officeMetric')
    item.append(typed('strong',value),typed('span',label));return item
   }))
   write(blockers,decisions,run=>{
    const node=card(run.task,run.state)
    if(run.checkpoint.reason)node.append(typed('p',run.checkpoint.reason))
    node.append(action('Inspect run',()=>navigate('Execution',run.id)));return node
   },'No pending decisions.')
   write(activity,events.slice(-5).reverse(),eventCard,'No mission events yet.')
  })
 }
 async function mission(view){
  const controls=row(), tasks=list()
  controls.append(action('Objective and task editor',()=>openLegacy('openMissionWorkspace')))
  if(manageMission)controls.append(action('Plan with an agent',()=>plannerForm(controls,view),true),action('Proposal inbox',()=>openLegacy('openMissionWorkspace','missionWorkspaceNav','Inbox')))
  panel.append(controls,tasks)
  await source(view,()=>request('/plan/tasks'),items=>write(tasks,items,task=>{
   const node=card(task.title,task.status)
   node.append(typed('p',task.instructions),typed('p','Completion criteria · '+task.criteria))
   if(task.depends_on.length)node.append(typed('p','Depends on '+task.depends_on.join(', '),'officeMuted'))
   if(task.result)node.append(typed('p',task.result,'officeResult'))
   if(manageMission&&task.assignee&&task.status==='waiting')node.append(action('Run assigned agent',()=>navigate('Execution',{task:task.key})))
   return node
  },'No mission tasks.'))
 }
 async function plannerForm(anchor,view){
  if(anchor.nextElementSibling?.classList.contains('officePlanner'))return
  const agents=(await request('/agents')).filter(agent=>agent.owner===nameTag&&agent.shared&&agent.permissions.includes('task.plan')&&agent.provider!=='external')
  if(view!==turn)return
  const form=typed('section','','officeCard officePlanner')
  anchor.after(form)
  if(!agents.length){
   form.append(empty('Configure a shared agent with planning permission in Team tools.'))
   return
  }
  const planner=field(form,'Planner',{type:'select',options:agents.map(agent=>[agent.id,agent.name])})
  const consent=field(form,'Authorize the configured model service',{type:'checkbox'})
  const automatic=field(form,'Accept validated proposals in automatic mode',{type:'checkbox'})
  const result=typed('p','','officeMuted')
  result.setAttribute('role','status')
  form.append(action('Request plan',async()=>{
   const key=crypto.randomUUID()
   await request('/runtime/plans','POST',{planner:planner.value,key,allow_provider:consent.checked,auto_accept:automatic.checked})
   result.textContent='Plan queued.'
   for(let tries=0;tries<100;tries++){
    await new Promise(resolve=>setTimeout(resolve,750))
    if(view!==turn)return
    const plan=await request('/runtime/plans/'+key)
    const phase=plan.generation.state
    result.textContent=phase==='completed'?(plan.auto_accept?'Plan accepted.':'Plan is ready in the proposal inbox.'):'Planning · '+state(phase)
    if(!['queued','running'].includes(phase)){await refresh?.();return}
   }
   result.textContent='The planner is still working. Check mission activity for its result.'
  },true),result)
 }
 async function agents(view){
  const grid=list()
  if(!$('openStudio').hidden)panel.append(action('Configure agents',()=>openLegacy('openStudio','studioNav','Agents')))
  panel.append(grid)
  await source(view,()=>Promise.all([request('/agents'),request('/plan/roles'),request('/runtime/runs')]),([profiles,roles,runs])=>{
   write(grid,profiles,profile=>{
    const node=card(profile.name,profile.status)
    if(profile.description)node.append(typed('p',profile.description))
    const role=roles.find(role=>role.agent===profile.id)
    const metadata=[role?.role,...profile.capabilities,...profile.languages].filter(Boolean)
    if(metadata.length)node.append(typed('p',metadata.join(' · '),'officeMuted'))
    const run=runs.find(item=>item.agent===profile.id&&!['completed','failed','cancelled'].includes(item.state))
    if(run)node.append(action(run.task+' · '+state(run.state),()=>navigate('Execution',run.id)))
    return node
   },'No visible agents.')
  })
 }
 async function conversations(view){
  const threads=await request('/conversations')
  if(view!==turn)return
  const grid=list(),messages=list()
  if(!$('openStudio').hidden)panel.append(action('Open conversation tools',()=>openLegacy('openStudio','studioNav','Conversations')))
  panel.append(grid,messages)
  async function show(thread){
   const requestId=++sequence, entries=await request('/conversations/'+thread.id+'/messages')
   if(turn!==view||requestId!==sequence)return
   write(messages,entries,message=>{
    const node=card(message.author);node.append(typed('p',message.text),typed('time',time(message.created),'officeMuted'));return node
   },'No messages in this conversation.')
   if(canWrite){
    const compose=typed('section','','officeCard')
    const text=field(compose,'Message',{type:'textarea'})
    compose.append(action('Send',async()=>{
     await request('/conversations/'+thread.id+'/messages','POST',{key:crypto.randomUUID(),text:text.value})
     await show(thread)
    },true))
    messages.append(compose)
   }
  }
  write(grid,threads,thread=>{
   const node=card(thread.title,thread.visibility);node.append(action('Read conversation',()=>show(thread)));return node
  },'No visible conversations.')
 }
 async function knowledge(view){
  const controls=row(), query=field(controls,'Find knowledge'), documents=list(), claims=list()
  async function load(){
   const requestId=++sequence
   const [entries,summary]=await Promise.all([request('/knowledge?q='+encodeURIComponent(query.value)),request('/knowledge/summary')])
   if(view!==turn||requestId!==sequence)return
   write(documents,entries,entry=>{
    const node=card(entry.title,entry.review||entry.kind)
    node.append(typed('p',entry.content),typed('p',entry.visibility+' · v'+entry.version+' · '+entry.owner,'officeMuted'))
    node.append(action('Read versions',async()=>{
     const versions=await request('/knowledge/'+entry.id+'/versions')
     const history=typed('ol')
     for(const version of versions)history.append(typed('li','v'+version.version+' · '+version.title+' · '+time(version.created)))
     if(node.isConnected)node.append(history)
    }))
    return node
   },'No matching knowledge entries.')
   claims.replaceChildren()
   if(summary.possible_conflicts?.length&&!summary.dirty){
    claims.append(typed('h3','Claims to review'))
    for(const conflict of summary.possible_conflicts){
     const node=card(conflict.subject+' · '+conflict.property)
     node.append(typed('p',conflict.claims.map(item=>item.value).join(' / ')))
     claims.append(node)
    }
   }
  }
  controls.append(action('Search',load,true))
  if(!$('openStudio').hidden)controls.append(action('Publish knowledge',()=>openLegacy('openStudio','studioNav','Knowledge')))
  panel.append(controls,claims,documents);await load()
 }
 async function files(view){
  const versions=await request('/files')
  if(view!==turn)return
  const cards=list()
  write(cards,versions,file=>{
   const node=card(file.name,'v'+file.version)
   node.append(typed('p',number(file.size)+' bytes · '+file.author,'officeMuted'))
   if(file.readable)node.append(action('Download',async()=>{
    const blob=await (await api('/files/'+file.id+'/'+file.version)).blob()
    const url=URL.createObjectURL(blob),link=typed('a')
    link.href=url;link.download=file.name;link.click()
    setTimeout(()=>URL.revokeObjectURL(url),1000)
   }))
   else node.append(typed('p','Access requires approval.'))
   return node
  },'No workspace files.')
  if(canWrite)panel.append(action('Upload a file',()=>openLegacy('upload')))
  panel.append(cards)
 }
 function delegationCard(item){
  const node=typed('section','','officeResult')
  node.append(typed('strong','Proposed split of work'),typed('p',item.rationale))
  for(const task of item.tasks)node.append(typed('p',task.title+' · '+task.criteria))
  const controls=row(), decide=choice=>request('/runtime/delegations/'+item.id,'POST',{action:choice}).then(()=>refresh?.())
  controls.append(action('Approve split',()=>decide('accept'),true),action('Reject split',()=>decide('reject')))
  node.append(controls);return node
 }
 function reviewCard(item){
  const node=typed('section','','officeResult')
  node.append(typed('strong','Agent review · '+(item.verdict?item.verdict+', '+item.confidence+' confidence':'in progress')))
  if(item.findings)node.append(typed('p',item.findings))
  for(const point of item.disagreements||[])node.append(typed('p','Disagrees: '+point))
  if(item.resolution)node.append(typed('p','Resolved by '+item.resolver+' · '+item.resolution+(item.note?' · '+item.note:'')))
  else if(manageMission&&item.current&&item.verdict&&item.verdict!=='supports'){
   const note=field(node,'Reason for overruling',{type:'textarea',value:drafts.get(item.id)||''})
   note.oninput=()=>drafts.set(item.id,note.value)
   node.append(action('Overrule review',async()=>{
    if(!note.value.trim())throw Error('Enter a reason.')
    await request('/runtime/reviews/'+item.id+'/resolve','POST',{resolution:'overruled',note:note.value})
    drafts.delete(item.id);await refresh?.()
   }))
  }
  return node
 }
 function renderRun(run,team={delegations:[],reviews:[],reviewers:[]}){
  const pending=team.delegations.find(item=>item.id===run.checkpoint.delegation&&item.state==='pending')
  const node=card(run.task,run.state),checkpoint=run.checkpoint
  const controls=row()
  node.append(typed('p',run.step_count+' model steps · '+time(run.created),'officeMuted'))
  if(checkpoint.reason)node.append(typed('p',checkpoint.reason))
  if(run.directive)node.append(typed('p','Pending control · '+run.directive,'officeMuted'))
  if(checkpoint.submission){
   const result=typed('div','','officeResult')
   result.append(typed('p',checkpoint.submission.summary))
   if(checkpoint.submission.limitations)result.append(typed('p',checkpoint.submission.limitations))
   if(checkpoint.submission.evidence.length)result.append(typed('small',checkpoint.submission.evidence.length+' cited findings'))
   node.append(result)
  }
  for(const review of team.reviews.filter(item=>item.run===run.id))node.append(reviewCard(review))
  if(checkpoint.journal?.length){
   const trace=typed('details')
   trace.open=expanded.has(run.id)
   trace.addEventListener('toggle',()=>{if(trace.isConnected){if(trace.open)expanded.add(run.id);else expanded.delete(run.id)}})
   trace.append(typed('summary','Recent checkpoints'))
   for(const item of checkpoint.journal.slice(-8)){
    trace.append(typed('p',item.kind.replaceAll('_',' ')+' · '+(item.text||item.title||item.tool||item.request?.tool||'')))
   }
   node.append(trace)
  }
  if(!manageMission)return node
  async function send(command,message='',charged=null){
   await request('/runtime/runs/'+run.id+'/control','POST',{action:command,version:run.version,message,charged_tokens:charged})
   drafts.delete(run.id);await refresh?.()
  }
  if(['ready','running','waiting_for_tool'].includes(run.state)&&!run.directive)controls.append(action('Pause',()=>send('pause')))
  if(run.state==='paused')controls.append(action('Resume',()=>send('resume'),true))
  if(run.state==='failed')controls.append(action('Retry',()=>send('retry')))
  if(!['completed','failed','cancelled'].includes(run.state)&&run.directive!=='cancel')controls.append(action('Cancel run',async()=>{
   if(confirm('Cancel this run?'))await send('cancel')
  }))
  if(run.state==='waiting_for_human'&&pending)node.append(delegationCard(pending))
  else if(['waiting_for_human','verifying'].includes(run.state)){
   const response=field(node,run.state==='waiting_for_human'?'Answer':'Revision instructions',{type:'textarea',value:drafts.get(run.id)||''})
   response.oninput=()=>drafts.set(run.id,response.value)
   if(run.state==='waiting_for_human')controls.append(action('Send answer',()=>send('answer',response.value),true))
   else controls.append(action('Accept result',()=>send('accept'),true),action('Request revision',()=>send('revise',response.value)))
  }
  const reviewers=team.reviewers.filter(agent=>agent.id!==run.agent)
  if(run.state==='verifying'&&reviewers.length&&!team.reviews.some(item=>item.run===run.id&&item.current)){
   const reviewer=field(node,'Reviewer',{type:'select',options:reviewers.map(agent=>[agent.id,agent.name])})
   controls.append(action('Ask for a review',async()=>{
    await request('/runtime/reviews','POST',{run:run.id,reviewer:reviewer.value});await refresh?.()
   }))
  }
  if(run.state==='waiting_for_tool'&&checkpoint.pending_tool){
   const tool=typed('details')
   tool.append(typed('summary',checkpoint.pending_tool.tool),typed('pre',JSON.stringify(checkpoint.pending_tool,null,2)))
   node.append(tool)
   if(checkpoint.tool_review&&!checkpoint.tool_approved)controls.append(
    action('Approve tool request',()=>send('approve_tool'),true),action('Reject tool request',()=>send('reject_tool')),
   )
  }
  if(run.state==='indeterminate'){
   const tokens=field(node,'Observed charged tokens',{type:'number',value:drafts.get(run.id)||''})
   tokens.oninput=()=>drafts.set(run.id,tokens.value)
   controls.append(action('Reconcile',()=>{
    if(!Number.isInteger(tokens.valueAsNumber)||tokens.valueAsNumber<0)throw Error('Enter the observed token count.')
    return send('reconcile','',tokens.valueAsNumber)
   }))
  }
  node.append(controls)
  return node
 }
 async function execution(view,selection){
  const runs=list(),checks=list(), worker=typed('p','','officeWorker')
  worker.setAttribute('role','status')
  panel.append(worker)
  if(manageMission){
   const [tasks,catalog,profiles,files]=await Promise.all([
    request('/plan/tasks'),request('/runtime/tools'),request('/runtime/execution-profiles'),request('/files'),
   ])
   if(view!==turn)return
   const queue=typed('details','','officeCard')
   queue.open=!!selection?.task
   queue.append(typed('summary','Queue work'))
   const task=field(queue,'Assigned task',{type:'select',options:tasks.filter(item=>item.assignee&&item.status==='waiting').map(item=>[item.key,item.title])})
   if(selection?.task)task.value=selection.task
   const consent=field(queue,'Authorize the configured model service',{type:'checkbox'})
   const publish=field(queue,'Allow shared findings',{type:'checkbox'})
   const tools=typed('fieldset');tools.append(typed('legend','Tools for this run'))
   const allowed=catalog.map(item=>[item.id,field(tools,item.description,{type:'checkbox'})])
   queue.append(tools,action('Start agent run',async()=>{
    if(!task.value)throw Error('Choose a waiting assigned task.')
    await request('/runtime/runs','POST',{
     key:crypto.randomUUID(),task:task.value,allow_provider:consent.checked,publish_findings:publish.checked,
     tools:allowed.filter(([,input])=>input.checked).map(([id])=>id),
    })
    await refresh()
   },true))
   const verify=typed('details','','officeCard')
   verify.append(typed('summary','Verify a shared artifact'))
   const checkTask=field(verify,'Task for check',{type:'select',options:tasks.map(item=>[item.key,item.title])})
   const artifact=field(verify,'File version',{type:'select',options:files.filter(file=>!file.restricted).map(file=>[file.id+':'+file.version,file.name+' · v'+file.version])})
   const profile=field(verify,'Check profile',{type:'select',options:profiles.filter(item=>item.configured).map(item=>[item.id,item.id])})
   verify.append(action('Queue artifact check',async()=>{
    if(!checkTask.value||!artifact.value||!profile.value)throw Error('Select a task, file version and check.')
    const [file,version]=artifact.value.split(':')
    await request('/runtime/checks','POST',{key:crypto.randomUUID(),task:checkTask.value,file,version:Number(version),profile:profile.value})
    await refresh()
   },true))
   panel.append(queue,verify)
  }
  panel.append(typed('h3','Agent runs'),runs,typed('h3','Artifact checks'),checks)
  let previous=''
  await source(view,()=>Promise.all([request('/runtime/runs'),request('/runtime/checks'),request('/runtime/health'),
   request('/runtime/delegations'),request('/runtime/reviews'),request('/agents')]),([items,artifacts,health,delegations,reviews,agents])=>{
   const team={delegations,reviews,reviewers:agents.filter(agent=>agent.permissions?.includes('task.review'))}
   worker.textContent=health.ready?number(health.workers)+' active worker processes · '+number(health.lanes)+' lanes':'No active worker. Queued work will wait for one to connect.'
   if(runs.contains(document.activeElement)&&document.activeElement.matches('textarea,input'))return
   const revision=JSON.stringify([items.map(item=>[item.id,item.version]),artifacts.map(item=>[item.id,item.state]),
    delegations.map(item=>[item.id,item.state]),reviews.map(item=>[item.id,item.verdict,item.resolution,item.current]),team.reviewers.map(agent=>agent.id)])
   if(previous===revision)return
   previous=revision
   if(typeof selection==='string')items.sort((a,b)=>Number(b.id===selection)-Number(a.id===selection))
   write(runs,items,run=>renderRun(run,team),'No autonomous runs have been queued.')
   write(checks,artifacts,check=>{
    const node=card(check.task+' · '+check.profile,check.state)
    if(check.result)node.append(typed('p',check.result.diagnostic))
    return node
   },'No artifact checks have been queued.')
  })
 }
 async function activity(view){
  const events=list();panel.append(events)
  await source(view,()=>request('/plan/events?after='+Math.max(0,missionCursor-100)),items=>write(events,items.reverse(),eventCard,'No mission events yet.'))
 }
 async function usage(view){
  if(!manageMission){panel.append(empty('A coordinator can view workspace spending.'));return}
  const summary=await request('/usage')
  if(view!==turn)return
  const frame=card('Workspace tokens'), definition=typed('dl')
  for(const [label,value] of [
   ['Charged',summary.charged_tokens],['Reserved',summary.reserved_tokens],
   ['Available',summary.remaining_tokens],['Indeterminate calls',summary.indeterminate_runs],
  ])definition.append(typed('dt',label),typed('dd',number(value)))
  frame.append(definition)
  const limit=field(frame,'Workspace token ceiling',{type:'number',value:summary.token_limit})
  frame.append(action('Save ceiling',async()=>{
   if(!Number.isInteger(limit.valueAsNumber)||limit.valueAsNumber<0)throw Error('Enter a nonnegative token ceiling.')
   await request('/usage/budget','PUT',{tokens:limit.valueAsNumber});await navigate('Usage')
  },true))
  panel.append(frame)
 }
 async function settings(){
  const frame=card('Sandbox access')
  frame.append(typed('p',persistentRoom?'Persistent protected sandbox':'Seven-day protected preview'))
  const buttons=row()
  if(!$('membershipReview').hidden)buttons.append(action('Review membership',()=>openLegacy('membershipReview')))
  if(owner)buttons.append(action('Manage access and keys',()=>openLegacy('manageKeys')),action('Room settings',()=>openLegacy('roomSettings')))
  if(!$('openPeers').hidden)buttons.append(action('Peer links',()=>openLegacy('openPeers')))
  buttons.append(action('Copy sandbox ID',async()=>{
   await navigator.clipboard.writeText(id);$('officeConnection').textContent='Sandbox ID copied'
  }))
  frame.append(buttons);panel.append(frame)
 }
 const views={Overview:overview,Mission:mission,Agents:agents,Conversations:conversations,Knowledge:knowledge,Files:files,
  Execution:execution,Activity:activity,Usage:usage,Settings:settings}
 async function navigate(next,selection){
  const view=++turn
  tab=next;$('officePageTitle').textContent=next;error.textContent='';refresh=null
  panel.replaceChildren()
  for(const control of rail.children)control.setAttribute('aria-current',control.textContent===next?'page':'false')
  await views[next](view,selection)
 }
 function reportOffice(err){if(modal.open)error.textContent=err.message}
 function schedule(){
  clearTimeout(debounce)
  debounce=setTimeout(()=>{if(modal.open&&authorization&&refresh)refresh().catch(reportOffice)},150)
 }
 for(const name of pages)rail.append(action(name,()=>navigate(name)))
 $('openOffice').onclick=()=>{
  $('officeConnection').textContent=authorization?'Connected':'Reconnecting…'
  modal.showModal();navigate('Overview').catch(reportOffice)
 }
 $('closeOffice').onclick=()=>modal.close()
 modal.onclose=()=>{turn++;refresh=null;panel.replaceChildren()}
 window.addEventListener('mesh-mission-events',schedule)
 window.addEventListener('mesh-room-ended',()=>{drafts.clear();expanded.clear();modal.close()})
 window.addEventListener('mesh-office-connected',()=>{$('officeConnection').textContent='Connected';schedule()})
 window.addEventListener('mesh-office-reconnecting',()=>{$('officeConnection').textContent='Reconnecting…'})
 setInterval(()=>{if(modal.open&&authorization&&refresh&&['Agents','Execution'].includes(tab))refresh().catch(reportOffice)},4000)
})()
