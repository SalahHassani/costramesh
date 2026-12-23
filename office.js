(()=>{
 const modal=$('virtualOffice'), rail=$('officeRail'), panel=$('officePanel'), error=$('officeError')
 const pages=['Overview','Mission','Agents','Conversations','Shared Memory','Knowledge','Files','Tools','Projects','Execution','Activity','Audit Trail','Analytics','Usage','Settings']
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
  if(event.payload?.reason)node.append(typed('p',event.payload.reason))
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
 async function mission(view,selection){
  if(selection==='templates')return templates(view)
  const controls=row(), tasks=list()
  controls.append(action('Objective and task editor',()=>openLegacy('openMissionWorkspace')))
  controls.append(action('Mission templates',()=>navigate('Mission','templates')))
  if(manageMission)controls.append(action('Plan with an agent',()=>plannerForm(controls,view),true),action('Proposal inbox',()=>openLegacy('openMissionWorkspace','missionWorkspaceNav','Inbox')))
  panel.append(controls,tasks)
  await source(view,()=>request('/plan/tasks'),items=>write(tasks,items,task=>{
   const node=card(task.title,task.status)
   node.append(typed('p',task.instructions),typed('p','Completion criteria · '+task.criteria))
   if(task.depends_on.length)node.append(typed('p','Depends on '+task.depends_on.join(', '),'officeMuted'))
   if(task.requires?.length)node.append(typed('p','Needs '+task.requires.map(need=>need.capability+(need.verified?' (verified)':'')).join(', '),'officeMuted'))
   if(task.contract)node.append(contractText(task.contract))
   if(task.result)node.append(typed('p',task.result,'officeResult'))
   if(task.status==='completed'&&!task.accepted){
    node.append(typed('p','Finished by a worker. Nobody has accepted the result yet.'))
    if(manageMission)node.append(action('Accept result',async()=>{await request('/plan/tasks/'+encodeURIComponent(task.key)+'/accept','POST',{revision:task.revision});await refresh?.()},true))
   }
   if(manageMission&&task.assignee&&task.status==='waiting')node.append(action('Run assigned agent',()=>navigate('Execution',{task:task.key})))
   return node
  },'No mission tasks.'))
 }
 function contractText(contract){
  const needs=[contract.output,contract.format&&'format '+contract.format,contract.files?.length&&'files '+contract.files.join(', '),contract.tests&&'passed tests',contract.evidence&&contract.evidence+' cited findings',
   ...(contract.conditions||[]),...(contract.failures||[]).map(item=>'must not happen: '+item),contract.verification&&'checked by '+contract.verification,
   contract.other_model&&'a reviewer with another tool or model',contract.second_person&&'acceptance by a second person'].filter(Boolean)
  return typed('p','The result must have · '+(needs.join(' · ')||'nothing more'),'officeMuted')
 }
 async function templates(view){
  const cards=list(),controls=row()
  controls.append(action('Back to the mission',()=>navigate('Mission')))
  panel.append(controls,typed('p','A template is a mission that you can use again. It names the goal, the roles, the tasks and what each result must prove. It never starts an agent and never gives one a permission.','officeMuted'))
  if(manageMission)panel.append(await templateEditor(view))
  if(view!==turn)return
  panel.append(cards)
  const [items,agents,projects,runtimes]=await Promise.all([request('/templates'),request('/agents'),request('/projects'),request('/projects/runtimes')])
  if(view!==turn)return
  const staff=agents.filter(agent=>agent.owner===nameTag&&agent.shared&&agent.permissions.includes('task.execute'))
  write(cards,items,item=>templateCard(item,staff,projects,runtimes),'No templates.')
 }
 function templateCard(item,staff,projects,runtimes){
  const node=card(item.title,item.builtin?'built in':'version '+item.version)
  node.append(typed('p',item.description))
  const steps=typed('ol')
  for(const task of item.tasks){
   const line=typed('li',task.title+' '),who=item.roles.find(role=>role.name===task.role)
   line.append(typed('small',[who?.title||'Anyone',task.depends_on.length&&'after '+task.depends_on.join(', '),task.reviews&&task.reviews+' independent review'+(task.reviews>1?'s':''),task.contract?.tests&&'passed tests',task.contract?.files?.length&&'files '+task.contract.files.join(', ')].filter(Boolean).join(' · ')))
   steps.append(line)
  }
  node.append(steps)
  const tools=row()
  tools.append(action('Export',()=>{
   const {title,description,objective,constraints,mode,blanks,roles,tasks}=item
   const url=URL.createObjectURL(new Blob([JSON.stringify({title,description,objective,constraints,mode,blanks,roles,tasks},null,1)],{type:'application/json'})),link=typed('a')
   link.href=url;link.download=item.key+'.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
  }))
  if(manageMission&&!item.builtin)tools.append(action('Delete',async()=>{
   if(!confirm('Delete this template with all its versions? Missions made from it stay.'))return
   await request('/templates/'+item.key,'DELETE');await navigate('Mission','templates')
  }))
  node.append(tools)
  if(!manageMission)return node
  const form=typed('details');form.append(typed('summary','Use '+item.title))
  const values=item.blanks.map(blank=>{
   const input=field(form,blank.label+(blank.required?'':' (optional)'),{type:'textarea',value:blank.default})
   input.maxLength=2000;return [blank.name,input]
  })
  const able=role=>staff.filter(agent=>role.permissions.every(name=>agent.permissions.includes(name)))
  const roles=item.roles.map(role=>[role.name,field(form,'Who is the '+role.title,{type:'select',options:[['','Decide later'],...able(role).map(agent=>[agent.id,agent.name+' · '+runtimeName(agent.runtime)])]})])
  for(const role of item.roles)if(!able(role).length)form.append(typed('p','None of your shared agents may be the '+role.title+'. It needs: '+['task.execute',...role.permissions].map(name=>permissionNames[name]||name).join(', ')+'.','officeMuted'))
  const coded=item.tasks.some(task=>task.code)
  const project=coded&&field(form,'Project for the code',{type:'select',options:[['','Decide later'],...projects.map(entry=>[entry.id,entry.name])]})
  const profile=coded&&field(form,'Test command',{type:'select',options:runtimes.map(entry=>[entry.id,entry.id+' · '+entry.command+(entry.configured?'':' · not set up')])})
  const place=field(form,'Where it goes',{type:'select',options:[['new','A new mission'],['add','More tasks in the current mission']]})
  const shown=typed('div','','officeCard');shown.hidden=true;shown.setAttribute('role','status')
  const answers=()=>({version:item.version,values:Object.fromEntries(values.map(([name,input])=>[name,input.value])),roles:Object.fromEntries(roles.map(([name,input])=>[name,input.value||null]))})
  let key=crypto.randomUUID()
  form.oninput=()=>{key=crypto.randomUUID();shown.hidden=true}
  form.append(action('Show the mission',async()=>{
   const plan=await request('/templates/'+item.key+'/preview','POST',answers()),tasks=typed('ol')
   for(const task of plan.tasks){const line=typed('li',task.title);line.append(typed('p',task.instructions),typed('p','Completion criteria · '+task.criteria));if(task.contract)line.append(contractText(task.contract));tasks.append(line)}
   shown.replaceChildren(typed('h4',place.value==='new'?plan.objective:'Tasks for the current mission'),tasks,action('Create these tasks',async()=>{
    const mission=await request('/plan/mission')
    const made=await request('/templates/'+item.key+'/start','POST',{...answers(),key,revision:mission?.revision||0,place:place.value,...(project&&project.value?{project:project.value,profile:profile.value}:{})})
    await navigate('Mission')
    const left=[made.without_agent.length&&'Without an agent: '+made.without_agent.join(', '),made.without_workspace.length&&'Without a code workspace: '+made.without_workspace.join(', ')].filter(Boolean)
    panel.prepend(typed('p',['Created '+made.tasks.length+' tasks. No agent has started.',...left,'Go to Execution to start them.'].join(' '),'officeWorker'))
   },true));shown.hidden=false
  },true),shown)
  node.append(form)
  return node
 }
 async function templateEditor(view){
  const node=typed('details','','officeCard');node.append(typed('summary','Make a template'))
  const tasks=(await request('/plan/tasks')).filter(task=>task.status!=='cancelled')
  if(view!==turn)return node
  const title=field(node,'Name'),about=field(node,'What it is for')
  title.maxLength=48;about.maxLength=1000
  const from=typed('fieldset');from.append(typed('legend','Tasks of this mission to keep'))
  const boxes=tasks.slice(0,40).map(task=>[task.key,field(from,task.title,{type:'checkbox',value:true})])
  if(boxes.length)node.append(from)
  const text=field(node,'Template as JSON',{type:'textarea'}),file=field(node,'Or open an exported template',{type:'file'})
  file.accept='.json';text.rows=12
  file.onchange=()=>file.files[0]?.text().then(value=>{text.value=value;try{title.value||=JSON.parse(value).title.slice(0,48)}catch{/* Saving reports what is wrong. */}})
  if(boxes.length)node.append(action('Fill in from this mission',async()=>{
   const chosen=boxes.filter(([,box])=>box.checked).map(([key])=>key)
   if(!title.value.trim()||!chosen.length)throw Error('Enter a name and choose at least one task.')
   text.value=JSON.stringify(await request('/templates/draft','POST',{title:title.value,description:about.value,tasks:chosen}),null,1)
  }))
  node.append(typed('p','Write {{name}} where the text changes each time, and list the name under "blanks" with a label. Read the text before you save it, because it is shown to everyone who uses the template.','officeMuted'),action('Save template',async()=>{
   let template
   try{template=JSON.parse(text.value)}catch{throw Error('This is not a valid template file.')}
   const key=title.value.trim().toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'')
   if(!key)throw Error('Enter a name with letters or numbers.')
   const known=(await request('/templates')).find(item=>item.key===key)
   if(known&&!known.builtin&&!confirm('Save this as a new version of '+known.title+'?'))return
   await request('/templates/'+key,'PUT',{version:known&&!known.builtin?known.version:0,template})
   await navigate('Mission','templates')
  },true))
  return node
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
 const permissionNames={'task.execute':'Work on tasks','agent.message':'Message, question and hand over to teammates','task.delegate':'Split its work into subtasks',
  'task.review':'Review the work of other agents','task.plan':'Propose plans','knowledge.read':'Read shared knowledge','knowledge.publish':'Publish findings','conversation.reply':'Reply in conversations','memory.recall':'Use its memory','memory.keep':'Keep and share memories','memory.verify':'Check shared memory'}
 const finished=['completed','failed','cancelled']
 async function agents(view,selection){
  if(typeof selection==='string')return agentDetail(view,selection)
  const grid=list()
  if(manageMission)panel.append(registration())
  panel.append(grid)
  let previous=''
  await source(view,()=>Promise.all([request('/agents'),request('/plan/roles'),request('/runtime/runs'),manageMission?request('/gateway'):[]]),([profiles,roles,runs,links])=>{
   if(grid.contains(document.activeElement)&&document.activeElement.matches('input,select'))return
   const revision=JSON.stringify([profiles,roles,runs.map(run=>[run.id,run.version]),links.map(link=>[link.paused,link.credentials,link.workers.map(({heartbeat,...worker})=>worker)])])
   if(revision===previous)return
   previous=revision
   write(grid,profiles,profile=>{
    const node=card(profile.name,profile.paused?'paused':profile.status)
    const role=roles.find(role=>role.agent===profile.id)
    node.append(typed('p',[runtimeName(profile.runtime),role?.role,...profile.capabilities,...profile.languages].filter(Boolean).join(' · '),'officeMuted'))
    if(profile.description)node.append(typed('p',profile.description))
    for(const run of runs.filter(item=>item.agent===profile.id&&!finished.includes(item.state)).slice(0,3))node.append(action(run.task+' · '+state(run.state),()=>navigate('Execution',run.id)))
    const link=links.find(item=>item.agent===profile.id)
    if(link)node.append(connection(profile,link))
    node.append(action('Open '+profile.name,()=>navigate('Agents',profile.id)))
    return node
   },'No visible agents.')
  })
 }
 // One form for every runtime. The full profile editor stays in Team tools.
 function registration(){
  const form=typed('details','','officeCard')
  form.append(typed('summary','Add an agent'))
  const runtime=field(form,'Runs on',{type:'select',options:[['claude-code','Claude Code on your computer'],['codex','Codex on your computer'],['acp','Another agent on your computer (ACP)'],['mcp','An app that uses MCP'],['a2a','An agent on another system (A2A)'],['native','CostraMesh, with a model service']]})
  const name=field(form,'Name'),description=field(form,'What it is for')
  const service=typed('fieldset');service.append(typed('legend','Model service'))
  const provider=field(service,'Service',{type:'select',options:[['anthropic','Anthropic'],['openai','OpenAI'],['ollama','Ollama'],['deterministic','None, fixed test replies']]})
  const model=field(service,'Model'),key=field(service,'Service key',{type:'password'})
  key.autocomplete='off'
  const capabilities=field(form,'Capabilities, separated by commas')
  const instructions=field(form,'Standing instructions',{type:'textarea'})
  const rights=typed('fieldset');rights.append(typed('legend','Permissions'))
  const boxes=Object.entries(permissionNames).map(([id,label])=>[id,field(rights,label,{type:'checkbox',value:['task.execute','agent.message','task.review'].includes(id)})])
  const outsider=['task.plan','conversation.reply']
  const show=()=>{
   const native=runtime.value==='native'
   service.hidden=!native
   key.parentElement.hidden=!['anthropic','openai'].includes(provider.value)
   for(const [id,box] of boxes)if(outsider.includes(id))box.parentElement.hidden=!native
  }
  runtime.onchange=provider.onchange=show;show()
  form.append(service,rights,typed('p','The agent is shared with this sandbox and keeps its identity when its model or worker changes.','officeMuted'),action('Add agent',async()=>{
   if(!name.value.trim())throw Error('Enter a name.')
   const native=runtime.value==='native'
   const profile=await request('/agents','POST',{name:name.value,description:description.value,shared:true,
    provider:native?provider.value:'external',tool:native?'':runtime.value,model:native?model.value:'',instructions:instructions.value,
    capabilities:capabilities.value.split(',').map(item=>item.trim()).filter(Boolean),
    permissions:boxes.filter(([id,box])=>box.checked&&(native||!outsider.includes(id))).map(([id])=>id)})
   const secret=key.value;key.value=''
   if(native&&secret&&!key.parentElement.hidden)await api('/agents/'+profile.id+'/credential',{method:'PUT',headers:{'X-Provider-Key':secret}})
   if(!native)expanded.add(profile.id)
   await navigate('Agents',profile.id)
  },true))
  return form
 }
 async function agentDetail(view,aid){
  const body=list()
  panel.append(action('All agents',()=>navigate('Agents')),body)
  let previous=''
  await source(view,()=>Promise.all([request('/agents'),request('/plan/tasks'),request('/runtime/runs?limit=100'),request('/runtime/messages?newest=true&limit=100'),
   manageMission?request('/gateway'):[],manageMission?request('/analytics?days=30'):null,manageMission?request('/runtime/capabilities'):[]]),([profiles,tasks,runs,messages,links,data,registry])=>{
   const profile=profiles.find(item=>item.id===aid)
   if(!profile){body.replaceChildren(empty('This agent is not available.'));return}
   if(body.contains(document.activeElement)&&document.activeElement.matches('input,select,textarea'))return
   const own=runs.filter(run=>run.agent===aid),link=links.find(item=>item.agent===aid),known=registry.find(item=>item.agent===aid)
   const said=messages.filter(item=>item.author.id===aid||item.recipients.some(target=>target.agent===aid))
   const steps=(data?.timeline||[]).filter(item=>item.agent===aid),assigned=tasks.filter(task=>task.assignee===aid&&!['completed','cancelled'].includes(task.status))
   const revision=JSON.stringify([profile,own,said,known?.online,link?.credentials,link?.workers.map(({heartbeat,...worker})=>worker),steps.map(({ended,...step})=>step),assigned])
   if(revision===previous)return
   previous=revision
   const head=card(profile.name,profile.paused?'paused':profile.status),facts=typed('dl')
   if(profile.description)head.append(typed('p',profile.description))
   const spent=steps.reduce((sum,item)=>sum+(Date.parse(item.ended)-Date.parse(item.started))/1000,0)
   const permissions=profile.permissions||known?.permissions||[]
   for(const [label,value] of [
    ['Runs on',runtimeName(profile.runtime)+(profile.model?' · '+profile.model:'')],['Owner',profile.owner],
    ['Capabilities',[...profile.capabilities,...profile.languages].join(', ')],
    ['Unfinished runs',own.filter(run=>!finished.includes(run.state)).length],
    ['Accepted and failed runs',known?known.completed_runs+' and '+known.failed_runs:''],
    ['Working time in 30 days',spent?officeCharts.span(spent):''],
   ])if(value!=='')facts.append(typed('dt',label),typed('dd',value))
   head.append(facts)
   if(permissions.length)head.append(typed('p','Allowed: '+permissions.map(item=>(permissionNames[item]||item).toLowerCase()).join(', ')+'.','officeMuted'))
   const controls=row()
   if(manageMission&&profile.shared)controls.append(action(profile.paused?'Resume agent':'Pause agent',async()=>{
    await request('/gateway/agents/'+aid+'/pause','PUT',{paused:!profile.paused});await refresh?.()
   },profile.paused))
   if(profile.owner===nameTag&&!$('openStudio').hidden)controls.append(action('Edit profile',()=>openLegacy('openStudio','studioNav','Agents')))
   head.append(controls)
   if(profile.paused)head.append(typed('p','A paused agent gets no new work. Pause a current run under its task.','officeMuted'))
   if(link)head.append(connection(profile,link))
   const parts=[head,contract(aid)]
   if(manageMission&&profile.owner===nameTag)parts.push(memories(aid))
   const problems=own.filter(run=>['failed','indeterminate'].includes(run.state)&&run.checkpoint.reason).slice(0,3)
   if(problems.length){
    parts.push(typed('h3','Needs attention'))
    for(const run of problems){
     const node=card(run.task,run.state)
     node.append(typed('p',run.checkpoint.reason),action('Inspect run',()=>navigate('Execution',run.id)));parts.push(node)
    }
   }
   if(steps.length)parts.push(chart('Activity in 30 days','',officeCharts.timeline(spans(steps),Object.values(kinds),moment)))
   parts.push(typed('h3','Assignments'))
   for(const task of assigned){
    const node=card(task.title,task.status),run=own.find(item=>item.task===task.key&&!finished.includes(item.state))
    if(run)node.append(action('Inspect run',()=>navigate('Execution',run.id)))
    else if(manageMission&&task.status==='waiting')node.append(action('Queue this task',()=>navigate('Execution',{task:task.key})))
    parts.push(node)
   }
   if(!assigned.length)parts.push(empty('No open tasks.'))
   parts.push(typed('h3','Messages'),...said.slice(0,20).map(messageCard))
   if(!said.length)parts.push(empty('No messages yet.'))
   parts.push(typed('h3','Run history'))
   for(const run of own.slice(0,20)){
    const node=card(run.task,run.state)
    node.append(typed('p',time(run.created)+' · '+run.step_count+' steps','officeMuted'))
    if(run.checkpoint.submission)node.append(typed('p',run.checkpoint.submission.summary))
    node.append(action('Open run',()=>navigate('Execution',run.id)));parts.push(node)
   }
   if(!own.length)parts.push(empty('No runs yet.'))
   body.replaceChildren(...parts)
  })
 }
 const proof={verified:'Verified',failed:'Does not work',expired:'Proof expired',unverified:'Not verified'}
 // Loaded when opened. A claim, a permission and a proof are different things, so each has its own word.
 function contract(aid){
  const node=typed('details','','officeCard'),body=list(),path='/agents/'+aid+'/capabilities',past=typed('p','','officeMuted')
  node.append(typed('summary','What it can do'),past,body)
  async function load(){
   const seen=(await request('/runtime/records'))[aid]
   past.textContent=seen?number(seen.accepted)+' of '+number(seen.runs)+' finished runs were accepted in the last 90 days.'+(seen.enough?'':' That is too few to judge it.'):'No finished runs in the last 90 days.'
   const found=(await request(path)).capabilities.filter(item=>item.declared||item.runtime||item.verified.state!=='unverified')
   write(body,found,item=>{
    const entry=card(item.title,item.verified.state),line=[item.available?'available now':item.granted?'not available now':'not allowed here']
    entry.querySelector('.officeBadge').textContent=proof[item.verified.state]
    if(item.runtime===null)line.push(item.kind==='skill'?'claimed in its profile':'its worker did not say')
    if(item.runtime===false)line.push('its program cannot do this')
    entry.append(typed('p',item.id+' · '+line.join(' · '),'officeMuted'))
    if(item.promises)entry.append(typed('p',item.promises+' '+item.limits))
    if(item.verified.by)entry.append(typed('p',[item.verified.how,item.verified.by,time(item.verified.at),item.verified.reason,item.verified.note].filter(Boolean).join(' · '),'officeMuted'))
    if(manageMission){
     const form=typed('details');form.append(typed('summary','Record a check'))
     const note=field(form,'What you saw')
     const send=works=>async()=>{if(!note.value.trim())throw Error('Write what you saw.');await request(path+'/'+encodeURIComponent(item.id)+'/proofs','POST',{works,note:note.value});await load()}
     const both=row();both.append(action('It works',send(true),true),action('It does not work',send(false)));form.append(both);entry.append(form)
    }
    return entry
   },'Nothing is declared.')
  }
  node.addEventListener('toggle',()=>{if(node.open){expanded.add('can:'+aid);load().catch(reportOffice)}else if(node.isConnected)expanded.delete('can:'+aid)})
  node.open=expanded.has('can:'+aid)
  return node
 }
 const kindsOfMemory={working:'For one task',episodic:'What happened',semantic:'Facts',procedural:'How to work',preference:'What people want'}
 // What one agent keeps for itself. Shared Memory holds what all of them know.
 function memories(aid){
  const node=typed('details','','officeCard'),key='memory:'+aid,query='?agent='+aid,body=list()
  node.append(typed('summary','Memory'))
  const form=typed('details');form.append(typed('summary','Add a memory'))
  const category=field(form,'Kind',{type:'select',options:['semantic','procedural','preference','episodic'].map(id=>[id,kindsOfMemory[id]])})
  const content=field(form,'What to remember',{type:'textarea'}),sure=field(form,'I checked this',{type:'checkbox'})
  form.append(action('Remember',async()=>{
   if(!content.value.trim())throw Error('Write what to remember.')
   await request('/agent-memory','POST',{agent:aid,category:category.value,content:content.value,state:sure.checked?'verified':'assumed',confidence:sure.checked?'high':'medium'})
   content.value='';await load()
  },true))
  node.append(form,action('Export',()=>download('/agent-memory/export'+query,'memory.json')),body)
  async function load(){
   const found=await request('/agent-memory'+query)
   write(body,found,item=>{
    const live=!['rejected','superseded'].includes(item.state),waiting=live&&item.approved===null
    const entry=card(kindsOfMemory[item.category],waiting?'waiting':item.state)
    entry.append(typed('p',item.content))
    entry.append(typed('p',[waiting?'Not used until you agree':'',waiting?item.state:'',item.confidence+' confidence',item.source.task?'from '+item.source.task:'from '+(item.source.person||item.source.kind),time(item.created),item.used?'used '+item.used+' times':'not used yet',item.verifier?'checked by '+item.verifier:'',item.expires?'until '+time(item.expires):''].filter(Boolean).join(' · '),'officeMuted'))
    const rival=item.conflicts&&found.find(other=>other.id===item.conflicts)
    if(rival)entry.append(typed('p','This contradicts: '+rival.content))
    const decide=(decision,label,primary)=>action(label,async()=>{await request('/agent-memory/'+item.id+'/decision','POST',{version:item.version,decision});await load()},primary)
    const line=row()
    if(waiting)line.append(decide('approve',rival?'Use this instead':'Use it',true))
    if(live&&item.state!=='verified')line.append(decide('verify','It is true'))
    if(live)line.append(decide('reject','It is wrong'))
    line.append(action('Delete',async()=>{if(!confirm('Delete this memory and its history?'))return;await request('/agent-memory/'+item.id,'DELETE');await load()}))
    entry.append(line)
    if(live){
     const edit=typed('details');edit.append(typed('summary','Correct it'))
     const text=field(edit,'Corrected text',{type:'textarea',value:item.content})
     edit.append(action('Save correction',async()=>{await request('/agent-memory/'+item.id,'PUT',{version:item.version,content:text.value,state:'verified'});await load()},true));entry.append(edit)
    }
    return entry
   },'Nothing is remembered yet.')
  }
  node.addEventListener('toggle',()=>{if(node.open){expanded.add(key);load().catch(reportOffice)}else if(node.isConnected)expanded.delete(key)})
  node.open=expanded.has(key)
  return node
 }
 const localTools={claude:'Claude Code',codex:'Codex',acp:'Another agent (ACP)',mcp:'An app that uses MCP',a2a:'An agent on another system (A2A)'}
 const toolOptions={acp:' --allow-commands --agent-command "your-agent --acp"',a2a:' --agent-url https://agent.example.com/a2a'}
 const issued=new Map(),chosen=new Map()
 function connection(profile,link){
  const node=typed('details'),path='/gateway/agents/'+profile.id+'/credentials'
  node.open=expanded.has(profile.id)
  node.addEventListener('toggle',()=>{if(node.isConnected){if(node.open)expanded.add(profile.id);else expanded.delete(profile.id)}})
  const online=link.workers.filter(worker=>worker.online)
  node.append(typed('summary',online.length?'Connected worker':'Connect a worker'))
  for(const worker of link.workers.slice(0,3))node.append(typed('p',[worker.runtime,worker.version,worker.environment?.isolation==='container'&&'in a container',worker.online?'connected':'last seen '+time(worker.heartbeat)].filter(Boolean).join(' · '),'officeMuted'))
  for(const item of link.credentials.filter(item=>item.active)){
   const line=row()
   line.append(typed('span',item.label+(item.share==='task'?' · sees only its task':'')+' · valid until '+time(item.expires)),action('Revoke access',async()=>{
    if(!confirm('Disconnect this worker? Its current run returns to the queue.'))return
    await request(path+'/'+item.id,'DELETE');issued.delete(profile.id);await refresh?.()
   }))
   node.append(line)
  }
  if(profile.owner!==nameTag||!profile.shared)return node
  const tool=field(node,'Tool on your computer',{type:'select',options:Object.entries(localTools),value:chosen.get(profile.id)?.tool||(localTools[profile.runtime]?profile.runtime:'claude')})
  const share=field(node,'What it may see',{type:'select',options:[['full','The task and the shared work of the mission'],['task','Only its task and what the task builds on']],value:chosen.get(profile.id)?.share||(profile.runtime==='a2a'?'task':'full')})
  const steps=typed('div','','officeCard')
  const show=()=>{
   const token=issued.get(profile.id)
   steps.hidden=!token
   if(!token)return
   const command=tool.value==='mcp'?'MESH_URL='+location.origin+' MESH_WORKER_TOKEN_FILE=/path/to/key python -m bridges.mcp_agent'
    :'python -m bridges.worker '+tool.value+' --url '+location.origin+' --root ~/costramesh-agents/'+profile.id.slice(0,8)+(toolOptions[tool.value]||'')
   steps.replaceChildren(typed('p',tool.value==='mcp'?'Save the key in a file that only you can read, and add the last line as a local MCP server in your app. The key is shown only now.':'Run these in the CostraMesh folder on your computer. Paste the key when the first command waits for it. The key is shown only now.'),
    ...(tool.value==='mcp'?[]:[typed('pre','read -rs MESH_WORKER_TOKEN && export MESH_WORKER_TOKEN')]),action('Copy worker key',()=>navigator.clipboard.writeText(token)),typed('pre',command),action('Copy command',()=>navigator.clipboard.writeText(command)))
  }
  // A refresh draws this again and must not widen what the agent may see.
  const keep=()=>{chosen.set(profile.id,{tool:tool.value,share:share.value});show()}
  tool.onchange=()=>{share.value=tool.value==='a2a'?'task':'full';keep()}
  share.onchange=keep;show()
  node.append(action('Create worker key',async()=>{
   issued.set(profile.id,(await request(path,'POST',{label:localTools[tool.value],share:share.value})).token);show();await refresh?.()
  },true),steps)
  return node
 }
 async function agentMessages(view){
  const feed=list()
  panel.append(typed('h3','Agent messages'))
  if(manageMission){
   const [agents,roles,tasks]=await Promise.all([request('/agents'),request('/plan/roles'),request('/plan/tasks')])
   if(view!==turn)return
   const reachable=agents.filter(agent=>agent.shared&&(!agent.permissions||['task.execute','agent.message'].every(item=>agent.permissions.includes(item))))
   const compose=typed('details','','officeCard')
   compose.append(typed('summary','Write to agents'))
   if(!reachable.length)compose.append(typed('p','No shared agent accepts messages. Give one the agent.message permission in Team tools.'))
   else{
    const audience=field(compose,'Send to',{type:'select',options:[['mission','Everyone working on the mission'],['selected','Selected agents'],['task','The agent on a task'],['role','Agents with a role']]})
    const chosen=typed('fieldset');chosen.append(typed('legend','Agents'))
    const boxes=reachable.map(agent=>[agent.id,field(chosen,agent.name,{type:'checkbox'})])
    compose.append(chosen)
    const task=field(compose,'Task',{type:'select',options:tasks.filter(item=>item.assignee).map(item=>[item.key,item.title])})
    const role=field(compose,'Role',{type:'select',options:[...new Set(roles.map(item=>item.role))].map(item=>[item,item])})
    const kind=field(compose,'Type',{type:'select',options:[['message','Message'],['instruction','Instruction'],['question','Question'],['progress_request','Ask for progress']]})
    const text=field(compose,'Message to agents',{type:'textarea'})
    text.maxLength=2000
    const show=()=>{
     chosen.hidden=audience.value!=='selected'
     task.parentElement.hidden=audience.value!=='task'
     role.parentElement.hidden=audience.value!=='role'
    }
    audience.onchange=show;show()
    compose.append(typed('p','Agents read messages before their next step. A message never starts a run.','officeMuted'),action('Send to agents',async()=>{
     if(!text.value.trim())throw Error('Enter a message.')
     const to=audience.value==='selected'?boxes.filter(([,input])=>input.checked).map(([id])=>id):[]
     if(audience.value==='selected'&&!to.length)throw Error('Select at least one agent.')
     const target={task:task.value,role:role.value}[audience.value]||''
     await request('/runtime/messages','POST',{key:crypto.randomUUID(),text:text.value,kind:kind.value,audience:audience.value,to,target})
     text.value='';await refresh?.()
    },true))
   }
   panel.append(compose)
  }
  panel.append(feed)
  await source(view,()=>request('/runtime/messages?newest=true&limit=50'),items=>write(feed,items,messageCard,'Agents have not exchanged any messages yet.'))
 }
 function messageCard(message){
   const node=card(message.author.name,message.kind)
   node.append(typed('p',message.text))
   const names=message.recipients.map(item=>item.name+' ('+state(item.state).toLowerCase()+')')
   node.append(typed('p','To '+(names.join(', ')||'the coordinator'),'officeMuted'))
   node.append(typed('p',[message.task,message.reply_to&&'Reply to message '+message.reply_to,message.evidence.length&&message.evidence.length+' cited findings',time(message.created)].filter(Boolean).join(' · '),'officeMuted'))
   return node
 }
 async function tools(view){
  const approvals=list(),catalog=list(),receipts=list()
  const profiles=await request('/agents')
  if(view!==turn)return
  const mine=profiles.filter(agent=>agent.owner===nameTag&&agent.shared&&agent.permissions?.includes('task.execute'))
  const names=new Map(profiles.map(agent=>[agent.id,agent.name]))
  const named=agent=>names.get(agent)||'Another agent'
  const connections=row()
  panel.append(typed('p','A tool runs only when it is enabled, granted to the agent and selected for the run. Tools that change something also ask for approval.','officeMuted'),
   connections,typed('h3','Waiting for approval'),approvals,typed('h3','Available tools'),catalog,typed('h3','Tool receipts'),receipts)
  function toolCard(tool){
   const node=card(tool.name,tool.available?(tool.enabled?'enabled':'disabled'):'unavailable')
   node.append(typed('p',tool.description),typed('p',[tool.server,tool.risk,tool.requires_approval?'needs approval':'no approval needed'].join(' · '),'officeMuted'))
   const path='/tools/registry/'+encodeURIComponent(tool.id)
   for(const grant of tool.grants){
    const line=row()
    line.append(typed('span',named(grant.agent)+(grant.version!==tool.version?' · outdated grant':'')+(grant.skip_approval?' · runs without approval in automatic missions':'')))
    if(manageMission)line.append(action('Remove '+named(grant.agent),async()=>{await request(path+'/grants/'+grant.agent,'DELETE');await refresh?.()}))
    node.append(line)
   }
   if(!manageMission)return node
   const change=typed('details')
   change.open=expanded.has(tool.id)
   change.addEventListener('toggle',()=>{if(change.isConnected){if(change.open)expanded.add(tool.id);else expanded.delete(tool.id)}})
   change.append(typed('summary','Change access'))
   if(tool.server!=='built-in'){
    const effect=field(change,'This tool can change something outside CostraMesh',{type:'checkbox',value:tool.side_effect})
    const set=enabled=>request(path,'PUT',{enabled,version:tool.version,side_effect:effect.checked}).then(()=>refresh?.())
    change.append(action(tool.enabled?'Save setting':'Enable tool',()=>set(true),!tool.enabled))
    if(tool.enabled)change.append(action('Disable and remove access',()=>set(false)))
   }
   if(tool.enabled&&tool.available){
    const open=mine.filter(agent=>!tool.grants.some(grant=>grant.agent===agent.id&&grant.version===tool.version))
    if(open.length){
     const agent=field(change,'Agent',{type:'select',options:open.map(item=>[item.id,item.name])})
     const skip=tool.side_effect?field(change,'Run without approval in automatic missions',{type:'checkbox'}):null
     change.append(action('Allow agent',async()=>{
      await request(path+'/grants','PUT',{agent:agent.value,version:tool.version,skip_approval:!!skip?.checked});await refresh?.()
     },true))
    }else change.append(typed('p',mine.length?'All your shared agents can use this tool.':'Share an agent with the task.execute permission first.','officeMuted'))
   }
   node.append(change);return node
  }
  let previous=''
  await source(view,()=>Promise.all([request('/tools/registry'),request('/tools/executions'),request('/runtime/runs')]),([registry,executions,runs])=>{
   if(panel.contains(document.activeElement)&&document.activeElement.matches('select,input'))return
   const revision=JSON.stringify([registry,executions,runs.map(run=>[run.id,run.version])])
   if(revision===previous)return
   previous=revision
   connections.replaceChildren()
   if(manageMission){
    if(!registry.servers.length)connections.append(typed('p','No MCP server is connected. The operator adds one when starting CostraMesh.','officeMuted'))
    for(const server of registry.servers)connections.append(action('Find tools on '+server,async()=>{await request('/tools/servers/'+server+'/discover','POST');await refresh?.()}))
   }
   const waiting=runs.filter(run=>run.state==='waiting_for_tool'&&run.checkpoint.tool_review&&!run.checkpoint.tool_approved)
   write(approvals,waiting,run=>{
    const node=card(run.checkpoint.pending_tool.tool,'waiting')
    node.append(typed('p',named(run.agent)+' · '+run.task,'officeMuted'),typed('pre',JSON.stringify(run.checkpoint.pending_tool.arguments??run.checkpoint.pending_tool,null,2)))
    if(manageMission){
     const decide=command=>request('/runtime/runs/'+run.id+'/control','POST',{action:command,version:run.version}).then(()=>refresh?.())
     const controls=row()
     controls.append(action('Approve request',()=>decide('approve_tool'),true),action('Reject request',()=>decide('reject_tool')))
     node.append(controls)
    }
    return node
   },'No tool request is waiting.')
   write(catalog,registry.tools,toolCard,'No tools.')
   write(receipts,executions,item=>{
    const node=card(item.tool,item.state)
    node.append(typed('p',[named(item.agent),item.task,item.approver&&'approved by '+item.approver,time(item.finished||item.created)].filter(Boolean).join(' · '),'officeMuted'))
    if(item.error)node.append(typed('p',item.error))
    const detail=typed('details')
    detail.open=expanded.has(item.id)
    detail.addEventListener('toggle',()=>{if(detail.isConnected){if(detail.open)expanded.add(item.id);else expanded.delete(item.id)}})
    detail.append(typed('summary','Request and result'),typed('pre',JSON.stringify({input:item.input,output:item.output},null,2)))
    node.append(detail);return node
   },'No tool has run yet.')
  })
 }
 async function download(path,name){
  const blob=await (await api(path)).blob(),url=URL.createObjectURL(blob),link=typed('a')
  link.href=url;link.download=name;link.click()
  setTimeout(()=>URL.revokeObjectURL(url),1000)
 }
 async function projects(view,selection){
  if(selection){await workspaceDetail(view,selection);return}
  const [runtimes,agents,tasks]=await Promise.all([request('/projects/runtimes'),request('/agents'),request('/plan/tasks')])
  if(view!==turn)return
  const cards=list(),desks=list()
  const mine=agents.filter(agent=>agent.owner===nameTag&&agent.shared),names=new Map(agents.map(agent=>[agent.id,agent.name]))
  if(manageMission){
   if(!runtimes.some(item=>item.configured))panel.append(typed('p','Test containers are not set up on this server. Agents can edit code, but changes cannot be checked or approved until the operator adds a runtime image.','officeWorker'))
   const upload=typed('details','','officeCard')
   upload.append(typed('summary','Add a project'))
   const name=field(upload,'Project name'),file=field(upload,'Zip archive, up to 5 MiB',{type:'file'})
   name.maxLength=80;file.accept='.zip'
   upload.append(action('Upload project',async()=>{
    if(!name.value.trim()||!file.files.length)throw Error('Enter a name and choose a zip archive.')
    await api('/projects?name='+encodeURIComponent(name.value.trim()),{method:'POST',body:file.files[0]})
    name.value=file.value='';upload.open=false;await refresh?.()
   },true))
   panel.append(upload)
  }
  panel.append(typed('h3','Projects'),cards,typed('h3','Agent workspaces'),desks)
  let previous=''
  await source(view,()=>Promise.all([request('/projects'),request('/projects/workspaces')]),([items,open])=>{
   const revision=JSON.stringify([items,open])
   if(revision===previous)return
   previous=revision
   write(cards,items,project=>{
    const node=card(project.name,'version '+project.version)
    node.append(typed('p','Added by '+project.owner,'officeMuted'),action('Download version '+project.version,()=>download('/projects/'+project.id+'/export?version='+project.version,project.name+'-v'+project.version+'.zip')))
    if(manageMission){
     const start=typed('details')
     start.append(typed('summary','Give an agent a workspace'))
     const assigned=tasks.filter(task=>!['completed','cancelled'].includes(task.status))
     if(!mine.length||!assigned.length)start.append(typed('p','Add an open mission task and a shared agent first.','officeMuted'))
     else{
      const task=field(start,'Task',{type:'select',options:assigned.map(item=>[item.key,item.title])})
      const agent=field(start,'Agent',{type:'select',options:mine.map(item=>[item.id,item.name])})
      const match=()=>{const owner=assigned.find(item=>item.key===task.value)?.assignee;if(mine.some(item=>item.id===owner))agent.value=owner}
      task.onchange=match;match()
      const profile=field(start,'Test command',{type:'select',options:runtimes.map(item=>[item.id,item.id+' · '+item.command+(item.configured?'':' · not set up')])})
      start.append(action('Open workspace',async()=>{
       const made=await request('/projects/'+project.id+'/workspaces','POST',{task:task.value,agent:agent.value,profile:profile.value})
       await navigate('Projects',made.id)
      },true))
     }
     node.append(start)
    }
    return node
   },'No projects yet.')
   write(desks,open,item=>{
    const node=card(names.get(item.agent)||'Another agent',item.state)
    const project=items.find(entry=>entry.id===item.project)
    node.append(typed('p',[project?.name,item.task,'revision '+item.revision].filter(Boolean).join(' · '),'officeMuted'),action('Review workspace',()=>navigate('Projects',item.id)))
    return node
   },'No agent has a workspace yet.')
  })
 }
 async function workspaceDetail(view,wid){
  const summary=list(),controls=typed('section','','officeCard'),changes=list(),checks=list(),history=list()
  const path='/projects/workspaces/'+wid
  let current,merged,alone
  panel.append(action('Back to projects',()=>navigate('Projects')),summary)
  if(manageMission){
   const note=field(controls,'Review note',{type:'textarea',value:drafts.get(wid)||''}),buttons=row()
   note.maxLength=2000;note.oninput=()=>drafts.set(wid,note.value)
   merged=field(controls,'I read the merged code',{type:'checkbox'});merged.parentElement.hidden=true
   alone=field(controls,'Approve without the required reviews. The note says why',{type:'checkbox'});alone.parentElement.hidden=true
   const decide=choice=>async()=>{
    if(['reject','request_changes'].includes(choice)&&!note.value.trim())throw Error('Explain the decision in the note.')
    await request(path+'/review','POST',{action:choice,digest:current.digest,note:note.value,merge_read:merged.checked,without_reviews:alone.checked})
    merged.checked=alone.checked=false
    drafts.delete(wid);note.value='';await refresh?.()
   }
   buttons.append(action('Run tests',async()=>{await request(path+'/checks','POST');await refresh?.()}),action('Approve changes',decide('approve'),true),
    action('Request changes',decide('request_changes')),action('Update to latest version',decide('rebase')),action('Let the agent merge',decide('merge')),action('Reject workspace',decide('reject')))
   controls.append(buttons);panel.append(controls)
  }
  panel.append(typed('h3','Changes'),changes,typed('h3','Test results'),checks,typed('h3','History'),history)
  let previous=''
  await source(view,()=>request(path),item=>{
   const revision=JSON.stringify(item)
   if(revision===previous)return
   previous=revision;current=item
   controls.hidden=item.state!=='open'
   const node=card(item.task,item.state)
   node.append(typed('p','Revision '+item.head+' · based on project version '+item.base+' · '+item.profile,'officeMuted'))
   if(item.state==='open')node.append(typed('p',item.verified_by?'This exact revision passed its tests.':'This revision has not passed its tests yet.'))
   if(item.merge)node.append(typed('p','Merged with project version '+item.merge+'. Lines that fit together can still be wrong together, so read the result and wait for its tests.'))
   if(merged){merged.parentElement.hidden=!item.merge;alone.parentElement.hidden=!item.reviews.needed||item.reviews.support>=item.reviews.needed}
   if(item.reviews.needed)node.append(typed('p',item.reviews.support+' of '+item.reviews.needed+' required reviews support exactly this revision.','officeMuted'))
   if(item.unresolved?.length)node.append(typed('p','Conflict marks remain in: '+item.unresolved.join(', ')+'.'))
   for(const other of item.others||[])node.append(typed('p',other.agent+' is also changing '+other.paths.join(', ')+' for '+other.task+'.','officeMuted'))
   if(item.state==='open'&&item.stale)node.append(typed('p',item.conflicts.length?'The project changed in the same files: '+item.conflicts.join(', ')+'. Update first. If both changed the same lines, let the agent merge.':'The project has a newer version. Update the workspace before approving.'))
   if(item.note)node.append(typed('p','Review note · '+item.note))
   summary.replaceChildren(node)
   write(changes,item.changes,change=>{
    const entry=card(change.path,change.change+(change.runs_by_itself?' · Other programs run this file on their own. Read it closely.':'')),code=typed('pre')
    for(const line of change.diff.split('\n'))code.append(typed('span',line+'\n',line.startsWith('+')?'diffAdd':line.startsWith('-')?'diffRemove':''))
    entry.append(code);return entry
   },'No changes yet.')
   write(checks,item.checks,check=>{
    const entry=card('Revision '+check.revision,check.state)
    if(check.result){
     entry.append(typed('p',check.result.diagnostic))
     if(check.result.output)entry.append(typed('pre',check.result.output))
    }
    return entry
   },'No tests have run.')
   write(history,item.history.slice().reverse(),entry=>{
    const line=card('Revision '+entry.revision);line.append(typed('p',entry.message),typed('p',[time(entry.created),entry.base&&'on project version '+entry.base,entry.parent!==null&&'after revision '+entry.parent,entry.merged&&'merge of version '+entry.merged].filter(Boolean).join(' · '),'officeMuted'))
    const files=typed('details');files.append(typed('summary','Who changed what'));line.append(files)
    files.addEventListener('toggle',async()=>{
     if(!files.open||files.children.length>1)return
     try{
      const seen=await request(path+'/revisions/'+entry.revision),lines=Object.entries(seen.files||{})
      files.append(typed('p',seen.name+' for '+seen.task),...lines.map(([name,[old,now]])=>typed('p',name+' · '+(old?old.slice(0,12):'new')+' → '+(now?now.slice(0,12):'removed'))))
      if(!lines.length)files.append(typed('p',seen.files?'No file changed.':'The earlier revision is no longer kept.'))
     }catch(err){reportOffice(err)}
    })
    return line
   },'')
  })
 }
 async function conversations(view){
  const threads=(await request('/conversations')).filter(thread=>thread.title!=='Mission channel')
  if(view!==turn)return
  await agentMessages(view)
  if(view!==turn)return
  panel.append(typed('h3','Conversations'))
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
  if(item.verdict&&item.checks){
   const said=new Map(item.checks.map(entry=>[entry.id,entry])),words={met:'Checked',not_met:'Not met',not_checked:'Not checked'},lines=typed('ul')
   for(const need of item.requirements){const entry=said.get(need.id);lines.append(typed('li',words[entry?.result||'not_checked']+' · '+need.text+(entry?.how?' · '+entry.how:'')))}
   node.append(lines)
   if(item.limitations)node.append(typed('p','Could not check · '+item.limitations,'officeMuted'))
   if(item.verdict==='supports'&&!item.explicit)node.append(typed('p','This review names no check of its own that supports the result, so it does not count as a required review.'))
  }
  if(item.resolution)node.append(typed('p','Resolved by '+item.resolver+' · '+item.resolution+(item.note?' · '+item.note:'')))
  else if(manageMission&&item.current&&item.verdict&&(item.verdict!=='supports'||item.checks?.some(entry=>entry.result==='not_met'))){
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
  const worker=team.agents?.find(agent=>agent.id===run.agent)
  node.append(typed('p',[worker&&worker.name+' on '+runtimeName(worker.runtime),run.step_count+' model steps',time(run.created)].filter(Boolean).join(' · '),'officeMuted'))
  if(run.state==='running'&&checkpoint.progress)node.append(typed('p',checkpoint.progress,'officeWorker'))
  if(checkpoint.reason)node.append(typed('p',checkpoint.reason))
  if(run.directive)node.append(typed('p','Pending control · '+run.directive,'officeMuted'))
  if(checkpoint.handover){
   const taken=typed('details'),from=checkpoint.handover
   taken.append(typed('summary','Taken over from '+from.from),typed('p',from.reason))
   if(from.goal)taken.append(typed('p','Goal · '+from.goal.objective),typed('p','Needed · '+from.goal.requirements.map(item=>item).join(' · '),'officeMuted'))
   for(const [part,label] of [['done','Done'],['remaining','Remaining'],['warnings','Watch for'],['last_result','Last result'],['last_progress','Last progress']])if(from[part])taken.append(typed('p',label+' · '+from[part]))
   if(from.code)taken.append(typed('p','Code · revision '+from.code.revision+' on version '+from.code.base+' · '+(from.code.changed.join(', ')||'no changes')+' · tests '+(from.code.tests.state?from.code.tests.state+(from.code.tests.of_this_revision?'':', of an earlier revision'):from.code.tests)))
   for(const item of from.memory||[])taken.append(action(item.id+' · '+item.title,()=>navigate('Shared Memory',item.id)))
   if(from.not_said)taken.append(typed('p','The earlier agent did not say: '+from.not_said.map(part=>({done:'what is done',remaining:'what remains',warnings:'what to watch for'}[part])).join(', ')+'.','officeMuted'))
   for(const item of from.files||[])taken.append(action('Download '+item.name,()=>download('/files/'+item.file+'/'+item.version,item.name)))
   node.append(taken)
  }
  if(checkpoint.submission){
   const result=typed('div','','officeResult')
   result.append(typed('p',checkpoint.submission.summary))
   if(checkpoint.submission.limitations)result.append(typed('p',checkpoint.submission.limitations))
   for(const item of checkpoint.submission.artifacts||[])result.append(action('Download '+item.name,()=>download('/files/'+item.file+'/'+item.version,item.name)))
   if(checkpoint.submission.workspace)result.append(action('Review code changes',()=>navigate('Projects',checkpoint.submission.workspace.id)))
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
  let vouch=null
  async function send(command,message='',charged=null){
   await request('/runtime/runs/'+run.id+'/control','POST',{action:command,version:run.version,message,charged_tokens:charged,confirmed:!!vouch?.checked})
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
   const planned=team.tasks?.find(item=>item.key===run.task)
   const response=field(node,run.state==='waiting_for_human'?'Answer':'Revision instructions',{type:'textarea',value:drafts.get(run.id)||''})
   response.oninput=()=>drafts.set(run.id,response.value)
   if(run.state==='waiting_for_human')controls.append(action('Send answer',()=>send('answer',response.value),true))
   else controls.append(action('Accept result',()=>send('accept'),true),action('Request revision',()=>send('revise',response.value)))
   let lacking=false
   if(run.state==='verifying'&&planned?.contract){
    const points=typed('ul');node.append(contractText(planned.contract),points)
    request('/runtime/runs/'+run.id).then(found=>{
     points.replaceChildren(...found.contract.map(item=>typed('li',(item.met?'Found · ':item.disputed?'A reviewer disagrees · ':item.by==='judgement'?'Not checked yet · ':'Missing · ')+item.text)))
     if(found.contract.some(item=>item.by==='judgement'&&!item.met&&!item.disputed)){
      vouch=field(node,'I checked these conditions myself',{type:'checkbox'});node.append(controls)
     }
     if(found.contract.some(item=>!item.met))controls.append(action('Accept with gaps',async()=>{
      if(!response.value.trim())throw Error('Write the reason in the text field first.')
      await request('/runtime/runs/'+run.id+'/control','POST',{action:'accept',version:run.version,message:response.value,without_contract:true,without_reviews:lacking,confirmed:!!vouch?.checked})
      drafts.delete(run.id);await refresh?.()
     }))
    }).catch(reportOffice)
   }
   const needed=planned?.reviews||0
   const support=new Set(team.reviews.filter(item=>item.run===run.id&&item.exact&&(item.other_model||!planned?.contract?.other_model)&&((item.verdict==='supports'&&item.explicit)||item.resolution==='overruled')).map(item=>item.reviewer)).size
   lacking=needed>support||team.reviews.some(item=>item.run===run.id&&item.current&&!item.verdict)
   if(lacking){
    if(needed)node.append(typed('p',support+' of '+needed+' required reviews support this result.','officeMuted'))
    controls.append(action('Accept without reviews',async()=>{
     if(!response.value.trim())throw Error('Write the reason in the text field first.')
     await request('/runtime/runs/'+run.id+'/control','POST',{action:'accept',version:run.version,message:response.value,without_reviews:true,confirmed:!!vouch?.checked})
     drafts.delete(run.id);await refresh?.()
    }))
   }
  }
  const reviewers=team.reviewers.filter(agent=>agent.id!==run.agent)
  if(run.state==='verifying'&&reviewers.length&&(!team.reviews.some(item=>item.run===run.id&&item.current)||(team.tasks?.find(item=>item.key===run.task)?.reviews||0)>team.reviews.filter(item=>item.run===run.id&&item.exact).length)){
   const reviewer=field(node,'Reviewer',{type:'select',options:reviewers.map(agent=>[agent.id,agent.name])})
   controls.append(action('Ask for a review',async()=>{
    await request('/runtime/reviews','POST',{run:run.id,reviewer:reviewer.value});await refresh?.()
   }))
  }
  const others=(team.agents||[]).filter(agent=>agent.id!==run.agent&&agent.owner===run.actor&&agent.shared&&agent.permissions?.includes('task.execute'))
  if(others.length&&!['completed','cancelled'].includes(run.state)&&(run.state!=='running'||worker?.runtime!=='native')){
   const move=typed('details'),target=field(move,'Agent',{type:'select',options:others.map(agent=>[agent.id,agent.name+' · '+runtimeName(agent.runtime)])})
   const why=field(move,'Note for the next agent')
   move.prepend(typed('summary','Move to another agent'))
   move.append(action('Move this task',async()=>{
    if(!confirm('Stop this run and give the task to the selected agent? It may use its configured model service.'))return
    await request('/runtime/runs/'+run.id+'/reassign','POST',{agent:target.value,version:run.version,allow_provider:true,note:why.value});await refresh?.()
   }))
   node.append(move)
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
   const [tasks,catalog,profiles,files,registry,members]=await Promise.all([
    request('/plan/tasks'),request('/runtime/tools'),request('/runtime/execution-profiles'),request('/files'),request('/tools/registry'),request('/agents'),
   ])
   const profilesById=new Map(members.map(agent=>[agent.id,agent]))
   if(view!==turn)return
   const queue=typed('details','','officeCard')
   queue.open=!!selection?.task
   queue.append(typed('summary','Queue work'))
   const task=field(queue,'Assigned task',{type:'select',options:tasks.filter(item=>item.assignee&&item.status==='waiting').map(item=>[item.key,item.title])})
   if(selection?.task)task.value=selection.task
   const consent=field(queue,'Authorize the configured model service',{type:'checkbox'})
   const publish=field(queue,'Allow shared findings',{type:'checkbox'})
   const outside=typed('fieldset');outside.append(typed('legend','External agent'))
   const change=field(outside,'Let it change files in its folder',{type:'checkbox',value:true})
   const commands=field(outside,'Let it run commands on its computer. The worker must allow this too.',{type:'checkbox'})
   const isolated=field(outside,'Only use a worker that runs it in a container. Choose this for work you do not trust.',{type:'checkbox'})
   const tools=typed('fieldset');tools.append(typed('legend','Tools for this run'))
   const allowed=catalog.map(item=>[item.id,field(tools,item.description,{type:'checkbox'})])
   const connected=typed('fieldset');let granted=[]
   const offer=()=>{
    const agent=tasks.find(item=>item.key===task.value)?.assignee
    outside.hidden=(profilesById.get(agent)?.runtime||'native')==='native'
    tools.hidden=!outside.hidden
    connected.replaceChildren(typed('legend','Granted tools for this run'))
    granted=registry.tools.filter(tool=>tool.enabled&&tool.available&&tool.grants.some(grant=>grant.agent===agent&&grant.version===tool.version))
     .map(tool=>[tool.id,field(connected,tool.id+' · '+tool.description,{type:'checkbox'})])
    connected.hidden=!granted.length
   }
   task.onchange=offer;offer()
   queue.append(tools,outside,connected,action('Start agent run',async()=>{
    if(!task.value)throw Error('Choose a waiting assigned task.')
    await request('/runtime/runs','POST',{
     key:crypto.randomUUID(),task:task.value,allow_provider:consent.checked,publish_findings:publish.checked,
     tools:outside.hidden?allowed.filter(([,input])=>input.checked).map(([id])=>id):[],
     external:{access:change.checked?'write':'read',commands:commands.checked,isolated:isolated.checked},
     connected_tools:granted.filter(([,input])=>input.checked).map(([id])=>id),
    })
    await refresh()
   },true))
   const crew=typed('details','','officeCard'),jobs=typed('fieldset'),staff=typed('fieldset')
   crew.append(typed('summary','Start a team'))
   jobs.append(typed('legend','Tasks'));staff.append(typed('legend','Agents'))
   const jobBoxes=tasks.filter(item=>item.status==='waiting').slice(0,12).map(item=>[item.key,field(jobs,item.title,{type:'checkbox',value:true})])
   const staffBoxes=members.filter(agent=>agent.owner===nameTag&&agent.shared&&agent.permissions.includes('task.execute')).slice(0,12)
    .map(agent=>[agent.id,field(staff,agent.name+' · '+runtimeName(agent.runtime),{type:'checkbox',value:true})])
   crew.append(typed('p','CostraMesh gives each task to the best available agent. Once an agent has enough finished runs, their results count too. It keeps the task order and replaces a worker that is lost. The mission must be hybrid or automatic.','officeMuted'),jobs,staff)
   const crewConsent=field(crew,'Allow the model services of these agents',{type:'checkbox'})
   const crewCommands=field(crew,'Let external agents run commands. Each worker must allow this too.',{type:'checkbox'})
   const crewIsolated=field(crew,'Only use workers that run external agents in a container',{type:'checkbox'})
   const goal=field(crew,'What matters most',{type:'select',options:[['balanced','A balance'],['quality','Accepted results'],['fast','Speed'],['economy','Low cost']]})
   const compare=typed('details'),about=field(compare,'Task to compare',{type:'select',options:tasks.filter(item=>item.status==='waiting').map(item=>[item.key,item.title])}),ranked=typed('ol')
   compare.prepend(typed('summary','Who fits a task best'))
   async function rank(){
    if(!compare.open||!about.value)return
    const found=await request('/runtime/tasks/'+encodeURIComponent(about.value)+'/candidates?goal='+goal.value)
    ranked.replaceChildren(...found.map(item=>typed('li',item.name+' · '+(item.online?'':'not connected · ')+number(item.active_runs)+' of '+number(item.slots)+' places taken · '+item.reason)))
    if(!found.length)ranked.append(typed('li','No agent may take this task.'))
   }
   compare.addEventListener('toggle',()=>rank().catch(reportOffice))
   about.onchange=goal.onchange=()=>rank().catch(reportOffice)
   compare.append(ranked);crew.append(compare)
   crew.append(action('Start team',async()=>{
    const chosen=boxes=>boxes.filter(([,box])=>box.checked).map(([id])=>id)
    if(!chosen(jobBoxes).length||!chosen(staffBoxes).length)throw Error('Choose at least one task and one agent.')
    await request('/runtime/team','POST',{key:crypto.randomUUID().slice(0,32),tasks:chosen(jobBoxes),agents:chosen(staffBoxes),goal:goal.value,
     allow_provider:crewConsent.checked,external:{access:'write',commands:crewCommands.checked,isolated:crewIsolated.checked}})
    await navigate('Execution')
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
   panel.append(queue,crew,verify)
  }
  panel.append(typed('h3','Agent runs'),runs,typed('h3','Artifact checks'),checks)
  let previous=''
  await source(view,()=>Promise.all([request('/runtime/runs'),request('/runtime/checks'),request('/runtime/health'),
   request('/runtime/delegations'),request('/runtime/reviews'),request('/agents'),request('/plan/tasks')]),([items,artifacts,health,delegations,reviews,agents,planned])=>{
   const team={tasks:planned,delegations,reviews,agents,reviewers:agents.filter(agent=>agent.permissions?.includes('task.review'))}
   worker.textContent=health.ready?number(health.workers)+' active worker processes · '+number(health.lanes)+' lanes':'No active worker. Queued work will wait for one to connect.'
   if(runs.contains(document.activeElement)&&document.activeElement.matches('textarea,input'))return
   const revision=JSON.stringify([items.map(item=>[item.id,item.version,item.checkpoint.progress]),artifacts.map(item=>[item.id,item.state]),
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
 const runtimeNames={native:'Native','claude-code':'Claude Code',codex:'Codex',acp:'ACP agent',mcp:'MCP client',a2a:'A2A agent',other:'Other',external:'External'}
 const runtimeName=value=>runtimeNames[value]||value
 const runtimeSeries=[['native','#257de0'],['claude-code','#f47230'],['codex','#00b894'],['other','#8496a9']].map(([key,color])=>({key,color,name:runtimeNames[key]}))
 const progressParts=[['completed','Completed','#0aac23'],['running','In progress','#257de0'],['waiting','Not started','#8496a9'],['blocked','Blocked','#f47230'],['failed','Failed','#dc3c3d']]
 const loadSeries=[{key:'running',name:'Running',color:'#257de0'},{key:'waiting',name:'Needs a person',color:'#f47230'},{key:'queued',name:'Queued',color:'#00b894'}]
 const kinds={completed:{name:'Finished',color:'#257de0'},running:{name:'Running',color:'#00b894'},stopped:{name:'Stopped early',color:'#dc3c3d'}}
 const moment=value=>new Date(value).toLocaleString(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})
 const spans=steps=>steps.map(step=>({lane:step.name,name:step.task,kind:kinds[step.state]||(step.state==='reconciled'?kinds.completed:kinds.stopped),start:Date.parse(step.started),end:Date.parse(step.ended)})).toSorted((a,b)=>a.start-b.start)
 function chart(title,note,draw,wide=false){
  const node=card(title)
  if(wide)node.classList.add('wide')
  if(note)node.append(typed('p',note,'officeMuted'))
  node.append(draw||empty('Nothing recorded in this period.'));return node
 }
 async function analytics(view){
  if(!manageMission){panel.append(empty('A coordinator can view mission analytics.'));return}
  const grid=typed('div','','officeCharts')
  const range=field(panel,'Period',{type:'select',options:[[1,'Last 24 hours'],[7,'Last 7 days'],[30,'Last 30 days']],value:7})
  panel.append(grid);let previous=''
  range.onchange=()=>refresh?.().catch(reportOffice)
  await source(view,()=>request('/analytics?days='+range.value),data=>{
   // Keep the charts that somebody is reading until the numbers change.
   const revision=JSON.stringify(data)
   if(revision===previous||(previous&&grid.contains(document.activeElement)))return
   previous=revision
   const open=[...grid.querySelectorAll('details')].map(item=>item.open)
   const counted=data.progress.total-(data.progress.cancelled||0)
   const parts=progressParts.map(([key,name,color])=>({name,color,value:data.progress[key]||0,ink:['running','failed'].includes(key)?'#fff':'#0c1826'}))
   const periods=data.usage.map(item=>({...item,name:data.unit==='hour'?moment(item.period):new Date(item.period).toLocaleDateString(undefined,{month:'short',day:'numeric',timeZone:'UTC'})}))
   const present=runtimeSeries.filter(item=>periods.some(period=>period[item.key]))
   const money=value=>'$'+value.toLocaleString(undefined,{maximumFractionDigits:value<1?4:2})
   const busy=data.workload.filter(item=>item.running||item.queued||item.waiting)
   const charts=officeCharts
   grid.replaceChildren(
    chart('Mission progress',counted?(data.progress.completed||0)+' of '+counted+' tasks completed':'',counted&&charts.split(parts),true),
    chart('Workload','Unfinished runs of each agent now',busy.length&&charts.bars(busy,loadSeries)),
    chart('Results','Accepted and failed runs',data.outcomes.length&&charts.bars(data.outcomes,[{key:'completed',name:'Accepted',color:'#0aac23'},{key:'failed',name:'Failed',color:'#dc3c3d'}])),
    chart('Time on tasks','Agent time for each task, all attempts together',data.durations.length&&charts.bars(data.durations.map(item=>({...item,name:item.task})),[{key:'seconds',name:'Time',color:'#257de0'}],charts.span)),
    chart('Tokens','Input and output tokens that the runtimes reported',present.length&&charts.columns(periods,present)),
    chart('Cost','What the tools reported and what CostraMesh estimated from your prices. Not an invoice.'+(data.unpriced_steps?' '+number(data.unpriced_steps)+' steps have tokens but no cost.':''),periods.some(item=>item.cost||item.estimated)&&charts.columns(periods,[{key:'cost',name:'Reported',color:'#257de0'},{key:'estimated',name:'Estimated',color:'#0aac23'}],money)),
    chart('Agent activity','When each agent worked. Shows the latest 200 steps.',data.timeline.length&&charts.timeline(spans(data.timeline),Object.values(kinds),moment),true),
   )
   grid.querySelectorAll('details').forEach((item,index)=>{item.open=!!open[index]})
  })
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
  const spent=await request('/usage/spending')
  if(view!==turn)return
  const dollars=value=>value===null||value===undefined?'none':'$'+Number(value).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:4})
  const list=(title,rows)=>{const box=card(title),lines=typed('dl');for(const [label,value] of rows)lines.append(typed('dt',label),typed('dd',value));box.append(lines);panel.append(box);return box}
  const totals=spent.totals
  const money=list('Cost of this mission',[
   ['Reported by tools',dollars(totals.reported_usd)],['Estimated from your prices',dollars(totals.estimated_usd)],
   ['Confirmed by providers',dollars(totals.confirmed_usd)],['Invoiced',dollars(totals.invoiced_usd)],
   ['Attempts without a cost',number(totals.unpriced_attempts)],['Attempts without a usage report',number(totals.unreported_attempts)],
  ])
  money.append(typed('p','These are different sources for the same work, so do not add them. A tool may calculate its cost at list prices. Only an invoice shows what you pay.','officeMuted'))
  for(const item of spent.agents)money.append(typed('p',[item.name||'Removed agent',runtimeName(item.runtime),number(item.input_tokens+item.output_tokens)+' tokens',
   item.reported_usd!==null&&dollars(item.reported_usd)+' reported',item.estimated_usd!==null&&dollars(item.estimated_usd)+' estimated'].filter(Boolean).join(' · ')))
  const bounds=card('Usage limits'),names=new Map(spent.agents.map(item=>[item.agent,item.name]))
  bounds.append(typed('p','No new work starts after a limit is reached. Work in progress can pass it. Waiting runs are paused, and you resume them after raising the limit.','officeMuted'))
  for(const item of spent.limits){
   const line=typed('p',[item.scope==='mission'?'Whole mission':item.scope==='worker'?'Worker '+item.subject.slice(0,8):names.get(item.subject)||'Agent',
    item.tokens!==null&&number(item.used_tokens)+' of '+number(item.tokens)+' tokens',
    item.amount_usd!==null&&dollars(item.used_usd)+' of '+dollars(item.amount_usd),item.used_percent+'%'].filter(Boolean).join(' · '))
   line.append(' ',action('Remove',async()=>{await request('/usage/limits','PUT',{scope:item.scope,subject:item.subject||null});await navigate('Usage')}))
   bounds.append(line)
  }
  const subject=field(bounds,'Limit for',{type:'select',options:[['','Whole mission'],...[...names].filter(([id])=>id)]})
  const most=field(bounds,'Most tokens',{type:'number'}),price=field(bounds,'Most US dollars',{type:'number'})
  price.step='0.01'
  const warn=field(bounds,'Warn at percent',{type:'number',value:80})
  bounds.append(action('Save limit',async()=>{
   if(!most.value&&!price.value)throw Error('Enter tokens, dollars or both.')
   await request('/usage/limits','PUT',{scope:subject.value?'agent':'mission',subject:subject.value||null,
    tokens:most.value?most.valueAsNumber:null,amount_usd:price.value||null,warn_percent:warn.valueAsNumber})
   await navigate('Usage')
  },true))
  panel.append(bounds)
  const bills=card('Provider figures')
  bills.append(typed('p','Enter what the provider\'s console or invoice shows, and compare it with the records of the same days.','officeMuted'))
  for(const item of spent.statements)bills.append(typed('p',[item.provider,item.starts+' to '+item.ends,(item.basis==='invoiced'?'invoiced ':'confirmed ')+dollars(item.amount_usd),
   'tools reported '+dollars(item.recorded_reported_usd),'estimated '+dollars(item.recorded_estimated_usd)].join(' · ')))
  const provider=field(bills,'Provider'),basis=field(bills,'Source',{type:'select',options:[['confirmed','Provider console'],['invoiced','Invoice']]})
  const from=field(bills,'First day',{type:'date'}),until=field(bills,'Last day',{type:'date'}),amount=field(bills,'US dollars',{type:'number'})
  amount.step='0.01'
  let key=crypto.randomUUID()
  bills.append(action('Add figure',async()=>{
   if(!provider.value||!from.value||!until.value||!amount.value)throw Error('Fill in the provider, both days and the amount.')
   await request('/usage/statements','POST',{key,basis:basis.value,provider:provider.value,starts:from.value,ends:until.value,amount_usd:amount.value})
   key=crypto.randomUUID();await navigate('Usage')
  }))
  panel.append(bills)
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
 const ui={typed,row,list,empty,card,action,field,write,request,source,navigate,time,download,panel,state,number,
  current:view=>view===turn,report:reportOffice,may:{get manage(){return manageMission}}}
 const views={'Shared Memory':officeMemory(ui),'Audit Trail':officeTrail(ui),Overview:overview,Mission:mission,Agents:agents,Conversations:conversations,Knowledge:knowledge,Files:files,Tools:tools,Projects:projects,
  Execution:execution,Activity:activity,Analytics:analytics,Usage:usage,Settings:settings}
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
 window.addEventListener('mesh-room-ended',()=>{drafts.clear();issued.clear();expanded.clear();modal.close()})
 window.addEventListener('mesh-office-connected',()=>{$('officeConnection').textContent='Connected';schedule()})
 window.addEventListener('mesh-office-reconnecting',()=>{$('officeConnection').textContent='Reconnecting…'})
 setInterval(()=>{if(modal.open&&authorization&&refresh&&['Agents','Analytics','Conversations','Tools','Projects','Execution'].includes(tab))refresh().catch(reportOffice)},4000)
})()
