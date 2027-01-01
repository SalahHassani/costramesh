(()=>{
 const modal=$('virtualOffice'), rail=$('officeRail'), panel=$('officePanel'), error=$('officeError')
 const labels={ready:'Queued',running:'Running',waiting_for_tool:'Awaiting tool',waiting_for_human:'Awaiting answer',verifying:'Ready for review',indeterminate:'Needs reconciliation'}
 const groups={Workspace:['Overview','Missions','Tasks','Agents','Conversations','Shared Memory','Knowledge','Files and Artifacts'],
  Operations:['Execution Monitor','Activity Timeline','Approvals','Audit Trail','Workers and Infrastructure'],
  Management:['Usage and Costs','Agent Capabilities','Permissions','Integrations','Settings']}
 // These pages show work that moves without a message to the browser.
 const live=['Overview','Missions','Tasks','Agents','Conversations','Files and Artifacts','Execution Monitor','Approvals','Workers and Infrastructure','Usage and Costs','Agent Capabilities','Integrations']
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
 const badge=(text,look)=>typed('span',text,'officeBadge state-'+(look||'none'))
 // The server says where each task stands. Every page names it from here.
 const stages={waiting:['Waiting','waiting'],waits:['Waits for inputs','waiting'],running:['Running','running'],review:['Needs you','verifying'],blocked:['Blocked','blocked'],failed:['Failed','failed'],unaccepted:['Done, not accepted','proposed'],accepted:['Accepted','completed'],cancelled:['Cancelled','cancelled']}
 const chip=task=>badge(...stages[task.stage])
 function facts(pairs){
  const node=typed('dl','','officeFacts')
  for(const [name,value] of pairs)if(value||value===0){const text=typed('dd');text.append(value);node.append(typed('dt',name),text)}
  return node
 }
 // On a narrow screen each cell names its column, so a wide table becomes a list.
 function table(names,rows){
  const box=typed('div','','officeTable'),node=typed('table'),head=typed('tr'),top=typed('thead'),body=typed('tbody')
  head.append(...names.map(name=>{const cell=typed('th',name);cell.scope='col';return cell}));top.append(head)
  for(const cells of rows){const line=typed('tr');cells.forEach((cell,index)=>{const place=typed('td');place.dataset.name=names[index];place.append(cell??'');line.append(place)});body.append(line)}
  node.append(top,body);box.append(node);return box
 }
 // The large numbers of a page. A number with a page behind it is a button.
 function numbers(items){
  const node=typed('div','','officeMetrics')
  for(const [label,value,tone,open,note] of items){
   const item=open?action('',open):typed('div');item.className='officeMetric '+(tone||'')
   item.append(typed('strong',value),typed('span',label));if(note)item.append(typed('small',note));node.append(item)
  }
  return node
 }
 function tabs(names,chosen,open){
  const node=typed('div','','officeTabs');node.setAttribute('role','tablist')
  for(const name of names){
   const tab=action(name,async()=>{await open(name);panel.querySelector('[role=tab][aria-selected=true]')?.focus({preventScroll:true})});tab.setAttribute('role','tab');tab.setAttribute('aria-selected',name===chosen?'true':'false');tab.tabIndex=name===chosen?0:-1;node.append(tab)
  }
  node.onkeydown=event=>{
   const all=[...node.children],at=all.indexOf(document.activeElement),to={ArrowRight:at+1,ArrowLeft:at-1,Home:0,End:all.length-1}[event.key]
   if(at<0||to===undefined)return
   event.preventDefault();all[(to+all.length)%all.length].focus()
  }
  return node
 }
 // Replace what is shown and keep the keyboard on the control that it was on.
 function swap(target,parts){
  const held=target.contains(document.activeElement)&&document.activeElement,label=held&&(held.dataset.key||held.dataset.task||held.textContent)
  target.replaceChildren(...parts)
  if(held&&!held.isConnected)[...target.querySelectorAll('button')].find(item=>(item.dataset.key||item.dataset.task||item.textContent)===label)?.focus({preventScroll:true})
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
 const permissionNames={'task.execute':'Work on tasks','agent.message':'Message, question and hand over to teammates','task.delegate':'Split its work into subtasks',
  'task.review':'Review the work of other agents','task.plan':'Propose plans','knowledge.read':'Read shared knowledge','knowledge.publish':'Publish findings','conversation.reply':'Reply in conversations','memory.recall':'Use its memory','memory.keep':'Keep and share memories','memory.verify':'Check shared memory'}
 const finished=['completed','failed','cancelled']
 const presence={available:'available',busy:'running',online:'none',disconnected:'superseded',blocked:'proposed',revoked:'rejected'}
 async function agents(view,selection){
  if(selection?.agent&&selection.connect)expanded.add(selection.agent)
  if(typeof selection==='string'||selection?.agent)return agentDetail(view,selection.agent||selection)
  const grid=typed('div','','officeCards officeWide')
  if(manageMission)panel.append(registration())
  panel.append(grid)
  let previous=''
  await source(view,()=>Promise.all([request('/agents'),request('/plan/roles'),request('/runtime/runs'),manageMission?request('/gateway'):[],request('/agent-contracts')]),([profiles,roles,runs,links,contracts])=>{
   if(grid.contains(document.activeElement)&&document.activeElement.matches('input,select'))return
   const revision=JSON.stringify([profiles,roles,runs.map(run=>[run.id,run.version]),links.map(link=>[link.paused,link.credentials,link.trusted,link.members,link.workers.map(({heartbeat,...worker})=>worker)]),contracts.map(item=>item.availability)])
   if(revision===previous)return
   previous=revision
   write(grid,profiles,profile=>{
    const node=card(profile.name),now=contracts.find(item=>item.identity.agent===profile.id)?.availability
    if(now){node.firstChild.append(badge(state(now.state),presence[now.state]));node.append(typed('p',now.reason))}
    const role=roles.find(role=>role.agent===profile.id)
    node.append(typed('p',[runtimeName(profile.runtime),role?.role,...profile.capabilities,...profile.languages].filter(Boolean).join(' · '),'officeMuted'))
    if(profile.description)node.append(typed('p',profile.description))
    for(const run of runs.filter(item=>item.agent===profile.id&&!finished.includes(item.state)).slice(0,3))node.append(action(run.task+' · '+state(run.state),()=>navigate('Tasks',{run:run.id})))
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
  form.append(instructionImport(instructions),typed('p','Instructions tell the agent what to do. They give no permission: that is set below.','officeMuted'))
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
 // What keeps an agent from working, and what to do about it. The key field repairs the
 // most common case without leaving the page. A saved key is never shown again.
 async function checked(profile){
  const seen=await request('/agents/'+profile.id+'/check')
  const titles={ready:'Ready to work',misconfigured:'A setting is wrong',unavailable:'Set up, but not running now',paused:'Paused'}
  const parts=[typed('h4',titles[seen.state]),...seen.findings.map(item=>typed('p',item.text+' '+item.fix,'officeText'))]
  if(profile.owner===nameTag&&['openai','anthropic'].includes(profile.provider)&&seen.findings.some(item=>item.text.includes('key'))){
   const form=typed('div'),key=field(form,'Service key',{type:'password'});key.autocomplete='off'
   parts.push(form,action('Save key',async()=>{
    const secret=key.value;key.value=''
    if(!secret)throw Error('Enter the key.')
    await api('/agents/'+profile.id+'/credential',{method:'PUT',headers:{'X-Provider-Key':secret}})
    parts[0].textContent='Key saved. Press Check setup again.'
   }))
  }
  return parts
 }
 async function agentDetail(view,aid){
  const body=list()
  panel.append(action('All agents',()=>navigate('Agents')),body)
  let previous=''
  await source(view,()=>Promise.all([request('/agents'),request('/plan/tasks'),request('/runtime/runs?limit=100'),request('/runtime/messages?newest=true&limit=100'),
   manageMission?request('/gateway'):[],manageMission?request('/analytics?days=30'):null,manageMission?request('/runtime/capabilities'):[],request('/office/agents/'+aid),request('/agents/'+aid+'/contract')]),([profiles,tasks,runs,messages,links,data,registry,record,terms])=>{
   const profile=profiles.find(item=>item.id===aid)
   if(!profile){body.replaceChildren(empty('This agent is not available.'));return}
   if(body.contains(document.activeElement)&&document.activeElement.matches('input,select,textarea'))return
   const own=runs.filter(run=>run.agent===aid),link=links.find(item=>item.agent===aid),known=registry.find(item=>item.agent===aid)
   const said=messages.filter(item=>item.author.id===aid||item.recipients.some(target=>target.agent===aid))
   const steps=(data?.timeline||[]).filter(item=>item.agent===aid),assigned=tasks.filter(task=>task.assignee===aid&&!['completed','cancelled'].includes(task.status))
   const revision=JSON.stringify([profile,own,said,known?.online,link?.credentials,link?.trusted,link?.members,link?.workers.map(({heartbeat,...worker})=>worker),steps.map(({ended,...step})=>step),assigned,record,terms.availability,terms.health.state])
   if(revision===previous)return
   previous=revision
   const head=card(profile.name)
   head.firstChild.append(badge(state(terms.availability.state),presence[terms.availability.state]));head.append(typed('p',terms.availability.reason))
   if(profile.description)head.append(typed('p',profile.description))
   const spent=steps.reduce((sum,item)=>sum+(Date.parse(item.ended)-Date.parse(item.started))/1000,0)
   const permissions=profile.permissions||known?.permissions||[]
   const usd=[record.reported_usd!==null&&'$'+Number(record.reported_usd).toFixed(4)+' reported',record.estimated_usd!==null&&'$'+Number(record.estimated_usd).toFixed(4)+' estimated',record.unknown&&number(record.unknown)+' tries of unknown cost'].filter(Boolean).join(', ')
   head.append(facts([
    ['Identity',aid.slice(0,8)+', the same whatever program or model runs it'],['Owner',profile.owner],
    ['Runs on',[runtimeName(profile.runtime),terms.runtime.version,terms.runtime.model].filter(Boolean).join(' · ')],
    ['Recent health',{unknown:'No tries yet',healthy:'Healthy',degraded:'Some tries were lost',failing:'The last tries were lost'}[terms.health.state]],
    ['Works on',own.filter(run=>!finished.includes(run.state)).map(run=>run.task+' ('+state(run.state).toLowerCase()+')').join(', ')||'Nothing now'],
    ['Capabilities',[...profile.capabilities,...profile.languages].join(', ')],
   ]))
   const past=numbers([['Accepted runs',record.accepted,''],['Failed runs',record.failed,''],['Success rate',record.success===null?'–':Math.round(record.success*100)+'%','',null,record.success===null?'nothing finished yet':'of '+(record.accepted+record.failed)+' finished'],
    ['Average try',record.seconds===null?'–':officeCharts.span(record.seconds),''],['Lost tries',record.lost,'',null,'of '+record.attempts],['Tokens',officeCharts.amount(record.tokens),'',null,usd]])
   if(spent)head.append(typed('p','Working time in the last 30 days: '+officeCharts.span(spent)+'.','officeMuted'))
   if(permissions.length)head.append(typed('p','Allowed: '+permissions.map(item=>(permissionNames[item]||item).toLowerCase()).join(', ')+'.','officeMuted'))
   const controls=row()
   if(manageMission&&profile.shared)controls.append(action(profile.paused?'Resume agent':'Pause agent',async()=>{
    await request('/gateway/agents/'+aid+'/pause','PUT',{paused:!profile.paused});await refresh?.()
   },profile.paused))
   if(profile.owner===nameTag&&!$('openStudio').hidden)controls.append(action('Edit profile',()=>openLegacy('openStudio','studioNav','Agents')))
   const found=typed('div','','officeColumn')
   controls.append(action('Check setup',async()=>found.replaceChildren(...await checked(profile))))
   head.append(controls,found)
   if(profile.paused)head.append(typed('p','A paused agent gets no new work. Pause a current run under its task.','officeMuted'))
   if(link)head.append(connection(profile,link))
   const parts=[head,past,contract(aid)]
   if(manageMission&&profile.owner===nameTag)parts.push(memories(aid))
   const problems=own.filter(run=>['failed','indeterminate'].includes(run.state)&&run.checkpoint.reason).slice(0,3)
   if(problems.length){
    parts.push(typed('h3','Needs attention'))
    for(const run of problems){
     const node=card(run.task,run.state)
     node.append(typed('p',run.checkpoint.reason),action('Inspect run',()=>navigate('Tasks',{run:run.id})));parts.push(node)
    }
   }
   if(steps.length)parts.push(chart('Activity in 30 days','',officeCharts.timeline(spans(steps),Object.values(kinds),moment)))
   parts.push(typed('h3','Assignments'))
   for(const task of assigned){
    const node=card(task.title),run=own.find(item=>item.task===task.key&&!finished.includes(item.state));node.firstChild.append(chip(task))
    if(run)node.append(action('Inspect run',()=>navigate('Tasks',{run:run.id})))
    else if(manageMission&&task.status==='waiting')node.append(action('Queue this task',()=>navigate('Tasks',{task:task.key,start:true})))
    parts.push(node)
   }
   if(!assigned.length)parts.push(empty('No open tasks.'))
   parts.push(typed('h3','Messages'),...said.slice(0,20).map(messageCard))
   if(!said.length)parts.push(empty('No messages yet.'))
   parts.push(typed('h3','Recent tasks'),record.tasks.length?table(['Task','State','Tries','Time','Started','Reason'],record.tasks.map(run=>[action(run.title,()=>navigate('Tasks',{run:run.run})),state(run.state),run.attempts,run.seconds?officeCharts.span(run.seconds):'',time(run.created),run.reason||''])):empty('No runs yet.'))
   if(record.memory.length)parts.push(typed('h3','What it added to shared memory'),table(['Record','Title','State','Added'],record.memory.map(item=>[action(item.id,()=>navigate('Shared Memory',item.id)),item.title,state(item.state),time(item.created)])))
   if(record.events.length){
    const events=typed('ol','','trailEvents');ui.trail.know(Object.fromEntries(profiles.map(item=>[item.id,item.name])))
    events.append(...record.events.map(event=>ui.trail.entry(event,key=>navigate('Audit Trail',key))));parts.push(typed('h3','Latest activity'),events)
   }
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
  if(link.members.length||link.trusted.length)node.append(exceptions(profile,link))
  const tool=field(node,'Tool on your computer',{type:'select',options:Object.entries(localTools),value:chosen.get(profile.id)?.tool||(localTools[profile.runtime]?profile.runtime:'claude')})
  const share=field(node,'What it may see',{type:'select',options:[['full','The task and the shared work of the mission'],['task','Only its task and what the task builds on']],value:chosen.get(profile.id)?.share||(profile.runtime==='a2a'?'task':'full')})
  const steps=typed('div','','officeCard')
  const show=()=>{
   const token=issued.get(profile.id)
   steps.hidden=!token
   if(!token)return
   const command=tool.value==='mcp'?'MESH_URL='+location.origin+' MESH_WORKER_TOKEN_FILE=/path/to/key .venv/bin/python -m bridges.mcp_agent'
    :'.venv/bin/python -m bridges.worker '+tool.value+' --url '+location.origin+' --root ~/costramesh-agents/'+profile.id.slice(0,8)+(toolOptions[tool.value]||'')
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
 // Another member's tasks need a container, unless the owner names that person here.
 function exceptions(profile,link){
  const node=typed('div','','officeCard'),path=member=>'/gateway/agents/'+profile.id+'/trust/'+encodeURIComponent(member)
  node.append(typed('p','Tasks from other members run only in a container. If you allow someone, their tasks also run without one: as you, with your files and network.'))
  for(const member of link.trusted){
   const line=row()
   line.append(typed('span',member+' may do without a container'),action('Withdraw for '+member,async()=>{await request(path(member),'DELETE');await refresh?.()}))
   node.append(line)
  }
  const others=link.members.filter(member=>!link.trusted.includes(member))
  if(others.length){
   const member=field(node,'Allow one person',{type:'select',options:others.map(name=>[name,name])})
   node.append(action('Allow without a container',async()=>{
    if(!confirm('Tasks from '+member.value+' will run on your computer as you. Allow this?'))return
    await request(path(member.value),'PUT');await refresh?.()
   }))
  }
  return node
 }
 async function agentMessages(view,keys){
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
  await source(view,()=>request('/runtime/messages?newest=true&limit='+(keys?100:50)),items=>write(feed,keys?items.filter(item=>!item.task||keys.has(item.task)):items,messageCard,'Agents have not exchanged any messages yet.'))
 }
 function messageCard(message){
   const node=card(message.author.name,message.kind)
   node.append(typed('p',message.text))
   const names=message.recipients.map(item=>item.name+' ('+state(item.state).toLowerCase()+')')
   node.append(typed('p','To '+(names.join(', ')||'the coordinator'),'officeMuted'))
   node.append(typed('p',[message.task,message.reply_to&&'Reply to message '+message.reply_to,message.evidence.length&&message.evidence.length+' cited findings',time(message.created)].filter(Boolean).join(' · '),'officeMuted'))
   return node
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
       await navigate('Files and Artifacts',made.id)
      },true))
     }
     node.append(start)
    }
    return node
   },'No projects yet.')
   write(desks,open,item=>{
    const node=card(names.get(item.agent)||'Another agent',item.state)
    const project=items.find(entry=>entry.id===item.project)
    node.append(typed('p',[project?.name,item.task,'revision '+item.revision].filter(Boolean).join(' · '),'officeMuted'),action('Review workspace',()=>navigate('Files and Artifacts',item.id)))
    return node
   },'No agent has a workspace yet.')
  })
 }
 async function workspaceDetail(view,wid){
  const summary=list(),controls=typed('section','','officeCard'),changes=list(),checks=list(),history=list()
  const path='/projects/workspaces/'+wid
  let current,merged,alone
  panel.append(action('Back to projects',()=>navigate('Files and Artifacts','Code')),summary)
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
    const entry=card(visible(change.path),change.change+(change.runs_by_itself?' · Other programs run this file on their own. Read it closely.':'')),code=typed('pre')
    for(const line of visible(change.diff).split('\n'))code.append(typed('span',line+'\n',line.startsWith('+')?'diffAdd':line.startsWith('-')?'diffRemove':''))
    entry.append(code)
    if(change.truncated)entry.append(typed('p','This change is longer. The rest is not shown, so do not approve it from here. Ask for smaller changes.','officeWorker'))
    return entry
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
 async function artifacts(view,selection){
  if(selection&&selection!=='Code')return projects(view,selection)
  const chosen=selection||'Files'
  panel.append(tabs(['Files','Code'],chosen,name=>navigate('Files and Artifacts',name)))
  await (chosen==='Code'?projects(view):files(view))
 }
 async function files(view){
  const [versions,agents]=await Promise.all([request('/files'),request('/agents')]),known=new Map(agents.map(agent=>['agent:'+agent.id,agent.name]))
  if(view!==turn)return
  const cards=typed('div','','officeCards officeWide')
  write(cards,versions,file=>{
   const node=card(file.name,'v'+file.version)
   node.append(typed('p',number(file.size)+' bytes · '+(known.get(file.author)||(file.author.startsWith('agent:')?'Removed agent':file.author)),'officeMuted'))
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
 const runtimeNames={native:'Native','claude-code':'Claude Code',codex:'Codex',acp:'ACP agent',mcp:'MCP client',a2a:'A2A agent',other:'Other',external:'External'}
 const runtimeName=value=>runtimeNames[value]||value
 const kinds={completed:{name:'Finished',color:'#257de0'},running:{name:'Running',color:'#00b894'},stopped:{name:'Stopped early',color:'#dc3c3d'}}
 const moment=value=>new Date(value).toLocaleString(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})
 const spans=steps=>steps.map(step=>({lane:step.name,name:step.task,kind:kinds[step.state]||(step.state==='reconciled'?kinds.completed:kinds.stopped),start:Date.parse(step.started),end:Date.parse(step.ended)})).toSorted((a,b)=>a.start-b.start)
 function chart(title,note,draw,wide=false){
  const node=card(title)
  if(wide)node.classList.add('wide')
  if(note)node.append(typed('p',note,'officeMuted'))
  node.append(draw||empty('Nothing recorded in this period.'));return node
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
 function waiting(count){
  const control=controls.get('Approvals');control.dataset.count=count||'';control.setAttribute('aria-description',count?count+' wait for a decision':'')
 }
 const ui={typed,row,list,empty,card,action,field,facts,badge,chip,table,tabs,swap,numbers,write,request,source,navigate,time,download,panel,state,number,drafts,expanded,
  permissionNames,runtimeName,chart,moment,spans,kinds,legacy:openLegacy,conversation:agentMessages,waiting,refresh:()=>refresh?.(),
  current:view=>view===turn,report:reportOffice,may:{get manage(){return manageMission}}}
 const auditTrail=officeTrail(ui)
 ui.tasks=officeTasks(ui);ui.missions=officeMissions(ui)
 const control=officeControl(ui),admin=officeAdmin(ui)
 const views=ui.pages={Overview:control.overview,Missions:ui.missions.page,Tasks:ui.tasks.page,Agents:agents,Conversations:conversations,'Shared Memory':officeMemory(ui),Knowledge:knowledge,'Files and Artifacts':artifacts,
  'Execution Monitor':control.monitor,'Activity Timeline':control.activity,Approvals:control.approvals,'Audit Trail':auditTrail,'Workers and Infrastructure':control.infrastructure,
  Example:control.example,'Usage and Costs':admin.usage,'Agent Capabilities':admin.capabilities,Permissions:admin.permissions,Integrations:admin.integrations,Settings:settings}
 const controls=new Map()
 async function navigate(next,selection){
  const view=++turn
  tab=next;$('officePageTitle').textContent=next;error.textContent='';refresh=null;menu(false)
  panel.replaceChildren();$('officeContent').scrollTop=0
  for(const [name,item] of controls)item.setAttribute('aria-current',name===next?'page':'false')
  await views[next](view,selection)
 }
 // On a phone the sections open from a button, so the page has the whole screen.
 function menu(open){
  $('officeShell').classList.toggle('menuOpen',open);$('officeMenu').setAttribute('aria-expanded',open?'true':'false')
 }
 function reportOffice(err){if(modal.open)error.textContent=err.message}
 function schedule(){
  clearTimeout(debounce)
  debounce=setTimeout(()=>{if(modal.open&&authorization&&refresh&&!document.hidden)refresh().catch(reportOffice)},150)
 }
 for(const [title,names] of Object.entries(groups)){
  const group=typed('div','','officeGroup'),label=typed('h3',title);label.id='office'+title;group.setAttribute('role','group');group.setAttribute('aria-labelledby',label.id)
  group.append(label,...names.map(name=>{const item=action(name,()=>navigate(name));controls.set(name,item);return item}));rail.append(group)
 }
 $('officeMenu').onclick=()=>{
  const open=$('officeMenu').getAttribute('aria-expanded')!=='true';menu(open)
  if(open)(controls.get(tab)||controls.get('Overview')).focus()
 }
 $('openOffice').onclick=()=>{
  $('officeConnection').textContent=authorization?'Connected':'Reconnecting…'
  modal.showModal();navigate('Overview').catch(reportOffice)
 }
 // The chat offers the example to a newcomer, who need not know the office.
 window.openExample=()=>{$('openOffice').onclick();navigate('Example').catch(reportOffice)}
 $('closeOffice').onclick=()=>modal.close()
 modal.onclose=()=>{turn++;refresh=null;panel.replaceChildren()}
 window.addEventListener('mesh-mission-events',schedule)
 window.addEventListener('mesh-room-ended',()=>{drafts.clear();issued.clear();expanded.clear();modal.close()})
 window.addEventListener('mesh-office-connected',()=>{$('officeConnection').textContent='Connected';schedule();receipt()})
 // A pull request links to the task that made it.
 function receipt(){
  const run=/^#run=([0-9a-f-]{36})$/.exec(location.hash)?.[1]
  if(!run||modal.open)return
  history.replaceState(null,'',location.pathname+location.search)
  modal.showModal();navigate('Tasks',{run}).catch(reportOffice)
 }
 window.addEventListener('mesh-office-reconnecting',()=>{$('officeConnection').textContent='Reconnecting…'})
 setInterval(()=>{if(modal.open&&authorization&&refresh&&live.includes(tab)&&!document.hidden)refresh().catch(reportOffice)},4000)
 // Nothing is polled for a tab nobody looks at. It catches up when it is seen again.
 document.addEventListener('visibilitychange',()=>{if(!document.hidden&&modal.open&&authorization&&refresh)refresh().catch(reportOffice)})
})()
