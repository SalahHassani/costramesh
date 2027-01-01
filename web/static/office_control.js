// The control centre: what is going on, what waits for a person, and what the machines do.
const officeControl=ui=>{
 const {download,typed,row,empty,action,field,facts,badge,table,swap,numbers,request,source,navigate,time,panel,state,number,current,report,refresh,drafts,runtimeName}=ui
 const ago=value=>{
  if(!value)return 'never'
  const seconds=Math.max(0,(Date.now()-Date.parse(value))/1000)
  return seconds<5?'just now':officeCharts.span(seconds)+' ago'
 }
 const looks={available:'available',busy:'running',online:'',disconnected:'superseded',blocked:'proposed',revoked:'rejected'}
 function section(title,label,open){
  const node=typed('section','','officeArea'),head=row();head.append(typed('h3',title));if(label)head.append(action(label,open));node.append(head);return node
 }
 function line(title,tag,look,note,open){
  const node=action('',open),head=row();node.className='officeItem state-'+look
  head.append(typed('strong',title));if(tag)head.append(badge(tag,look))
  node.append(head);if(note)node.append(typed('small',note));return node
 }
 const dollars=value=>value>0&&value<0.01?'less than $0.01':'$'+Number(value).toFixed(2)
 function budget(money){
  if(money.fullest)return [money.fullest.percent+'%',money.fullest.scope==='mission'?'of the mission limit':'of the fullest limit',money.fullest.percent>=100?'bad':money.warnings.length?'wait':'']
  const known=[money.reported_usd!==null&&dollars(money.reported_usd)+' reported',money.estimated_usd!==null&&dollars(money.estimated_usd)+' estimated'].filter(Boolean)
  return known.length?[known[0].split(' ')[0],known.map((text,index)=>index?text:text.split(' ')[1]).join(', '),'']:[number(money.used_tokens),'tokens used, no limit set','']
 }
 async function overview(view){
  const body=typed('div','','officeOverview');panel.append(body)
  let previous=''
  await source(view,()=>request('/office/overview'),found=>{
   const mark=JSON.stringify(found);if(mark===previous)return
   previous=mark;ui.waiting(found.approvals.length)
   const s=found.status,parts=[]
   // A new sandbox shows the way to a first result until it has one.
   const first=found.setup.find(step=>!step.done)
   if(first){
    const guide=typed('article','','officeCard officeMission'),steps=typed('ol')
    steps.append(...found.setup.map(step=>{const item=typed('li',(step.done?'✓ ':'')+step.label);if(step===first)item.append(typed('p',step.text,'officeMuted'));return item}))
    guide.append(typed('h3','Getting started'),steps)
    if(manageMission)guide.append(action(first.label,()=>first.step==='mission'?ui.legacy('openMissionWorkspace'):navigate(first.page),true))
    parts.push(guide)
   }
   // 1. What are we trying to achieve?
   if(found.mission)parts.push(ui.missions.missionCard(found.mission,found))
   else{
    const start=typed('article','','officeCard officeMission'),links=row();links.append(action('Set the objective',()=>ui.legacy('openMissionWorkspace')),action('Add an agent',()=>navigate('Agents')))
    start.append(typed('small','No mission yet'),typed('h3','Set a workspace objective'),typed('p','Write what should be reached, or start from a template. Then add an agent and give it a task.'),links);parts.push(start)
    if(manageMission)links.prepend(action('Try a bug fix',()=>navigate('Example'),true),action('Use my project',()=>navigate('Missions','templates')),action('Invite your team',()=>ui.legacy('manageKeys')))
   }
   if(found.mission?.objective?.startsWith('Example: '))parts.push(action('Continue the example',()=>navigate('Example'),true))
   const spent=found.budget&&budget(found.budget)
   parts.push(numbers([
    [s.missions===1?'Active mission':'Active missions',s.missions,'',()=>navigate('Missions')],['Running tasks',s.running,'',()=>navigate('Tasks',{filter:'running'})],
    ['Available agents',s.available+' of '+s.agents,'',()=>navigate('Agents')],['Blocked tasks',s.blocked,s.blocked?'bad':'',()=>navigate('Tasks',{filter:'blocked'})],
    ['Pending approvals',s.approvals,s.approvals?'wait':'',()=>navigate('Approvals')],...(spent?[['Budget',spent[0],spent[2],()=>navigate('Usage and Costs','costs'),spent[1]]]:[]),
   ]))
   const columns=typed('div','','officeColumns'),left=typed('div','','officeColumn'),right=typed('div','','officeColumn')
   // 2 and 3. What happens now, and who does it?
   const live=section('Happening now','All tasks',()=>navigate('Tasks')),active=found.tasks.filter(task=>task.status==='running'),stuck=found.tasks.filter(task=>['blocked','failed'].includes(task.stage)),next=found.tasks.filter(task=>task.status==='waiting')
   const revision=found.mission?.revision
   for(const task of [...active,...stuck,...next].slice(0,8))live.append(ui.missions.taskLine(task,revision))
   if(live.children.length===1)live.append(empty(found.tasks.length?'No task is open.':'No tasks yet.'))
   const team=section('Agents','All agents',()=>navigate('Agents')),order=['busy','available','online','blocked','disconnected','revoked']
   const people=typed('div','','officeTeam');people.append(...found.agents.toSorted((a,b)=>order.indexOf(a.state)-order.indexOf(b.state)).slice(0,10).map(agent=>line(agent.name,state(agent.state),looks[agent.state],agent.tasks.length?'Works on '+agent.tasks.join(', '):agent.waiting?agent.waiting+' results or questions wait for you':agent.reason,()=>navigate('Agents',agent.agent))))
   team.append(people);if(!found.agents.length)team.append(empty('No agents yet. Add one to start.'))
   const latest=section('Latest events','Whole timeline',()=>navigate('Activity Timeline')),events=typed('ul','','officeFeed'),names=Object.fromEntries(found.agents.map(agent=>[agent.agent,agent.name]))
   ui.trail.know(names);events.append(...found.events.map(event=>{const item=typed('li','',event.groups.includes('problems')?'bad':'');item.append(typed('strong',ui.trail.title(event.kind)),typed('small',[event.task,event.payload.reason&&String(event.payload.reason).slice(0,120),ago(event.created)].filter(Boolean).join(' · ')));return item}))
   latest.append(found.events.length?events:empty('Nothing has happened yet.'))
   left.append(live,team,latest)
   // 4. What needs a person?
   const need=section('Needs you','Open inbox',()=>navigate('Approvals')),items=found.approvals.slice(0,7).map(item=>line(item.title,item.label,item.security?'rejected':'proposed',item.who+(item.why?' · '+item.why.slice(0,140):''),()=>navigate('Approvals',item.id)))
   items.push(...stuck.slice(0,5).map(task=>line(task.title,state(task.status),'failed',task.blocker,()=>navigate('Tasks',{task:task.key}))))
   for(const limit of found.budget?.warnings||[])items.push(line(limit.reached?'A usage limit is reached':'A usage limit is near',limit.percent+'%',limit.reached?'failed':'proposed',(limit.scope==='mission'?'Whole mission':state(limit.scope)+' '+(names[limit.subject]||limit.subject))+(limit.reached?'. New work waits until somebody raises it.':''),()=>navigate('Usage and Costs','costs')))
   if(found.security.length)items.push(line(found.security.length>4?'Several refused requests today':found.security.length+(found.security.length===1?' refused request':' refused requests')+' today','Security','rejected',found.security[0].actor+' · '+found.security[0].subject,()=>navigate('Permissions')))
   need.append(...items);if(!items.length)need.append(empty('Nothing waits for you.'))
   right.append(need)
   columns.append(left,right);parts.push(columns)
   // 5. What is completed and verified?
   const past=section('Completed and verified'),grid=typed('div','','officePast'),h=found.history
   const group=(title,items,render,none)=>{const box=typed('div','','officeColumn');box.append(typed('h4',title),...(items.length?items.map(render):[empty(none)]));grid.append(box)}
   group('Missions',h.missions,item=>line(item.objective.slice(0,120),'','verified','Accepted by '+item.by+', '+ago(item.at),()=>navigate('Missions',{revision:item.revision})),'No mission is accepted yet.')
   group('Accepted results',h.results,item=>line(item.title,'','verified',[item.name!=='Removed agent'&&item.name,'accepted by '+item.by,ago(item.at)].filter(Boolean).join(' · '),()=>navigate('Audit Trail',item.key)),'No result is accepted yet.')
   group('Agents, last 30 days',h.contributions,item=>line(item.name,'','verified',item.accepted+(item.accepted===1?' accepted result':' accepted results'),()=>navigate('Agents',item.agent)),'No contributions yet.')
   group('Shared memory',h.memory,item=>line(item.title,item.state==='verified'?'✓ Verified':state(item.state),item.state,item.name+' · '+ago(item.created),()=>navigate('Shared Memory',item.id)),'Nothing is written down yet.')
   past.append(grid);parts.push(past)
   swap(body,parts)
  })
 }
 // One inbox. The buttons use the same routes as the pages where the decision belongs.
 async function approvals(view,selection){
  let chosen=typeof selection==='string'?selection:'',items=[],previous=''
  const filter=field(panel,'Show',{type:'select',options:[['','Every decision']]}),split=typed('div','','officeSplit'),left=typed('section','','officeColumn'),right=typed('section','','officeDetail')
  left.setAttribute('aria-label','Open decisions');right.setAttribute('aria-label','Selected decision');right.tabIndex=-1;split.append(left,right);panel.append(split)
  // Closed until asked for, so that the page stays about what still waits.
  const history=typed('details','','officeCard'),past=typed('div');history.append(typed('summary','Decided'),past);panel.append(history)
  // A load can end after a newer one has drawn. Whoever already types here keeps the focus.
  const show=still=>{if(!right.contains(document.activeElement))right.focus({preventScroll:still})}
  const pick=id=>{chosen=id;draw();detail().then(()=>show(innerWidth>900)).catch(report)}
  function draw(){
   const kinds=[...new Map(items.map(item=>[item.kind,item.label]))],value=filter.value
   filter.replaceChildren(new Option('Every decision ('+items.length+')',''),...kinds.map(([id,name])=>new Option(name+' ('+items.filter(item=>item.kind===id).length+')',id)))
   filter.value=kinds.some(([id])=>id===value)?value:''
   const shown=items.filter(item=>!filter.value||item.kind===filter.value)
   swap(left,shown.length?shown.map(item=>{
    const node=line(item.title,item.label,item.security?'rejected':'proposed',[item.who,item.created&&ago(item.created)].filter(Boolean).join(' · '),()=>pick(item.id));node.dataset.key=item.id;node.setAttribute('aria-current',item.id===chosen?'true':'false');return node
   }):[empty('Nothing waits for a decision.')])
  }
  // Loads can overlap and answer out of order. Only the newest one may draw.
  let asked=0
  function place(parts){
   const held=right.contains(document.activeElement)&&document.activeElement.dataset.draft
   const at=held&&[document.activeElement.selectionStart,document.activeElement.selectionEnd]
   right.replaceChildren(...parts)
   // The person may have typed while this view was loading, so fill in what they have now.
   for(const box of right.querySelectorAll('[data-draft]')){
    box.value=drafts.get(box.dataset.draft)??''
    if(box.dataset.draft===held){box.focus({preventScroll:true});box.setSelectionRange(...at)}
   }
  }
  async function detail(){
   const item=items.find(one=>one.id===chosen),mine=++asked
   if(!item){right.replaceChildren(empty(items.length?'Select a decision to see who asks, why, and what your answer does.':'New requests of agents and people appear here.'));return}
   const head=row(),resources=typed('ul');head.append(typed('h3',item.title),badge(item.label,item.security?'rejected':'proposed'))
   resources.append(...item.resources.map(text=>typed('li',visible(text))))
   const parts=[head,facts([['Asked by',item.who],['Since',item.created&&time(item.created)],['Task',item.task&&action(item.task,()=>navigate('Tasks',{task:item.task}))],['Mission',item.mission],['Sandbox',id],['Status','Waiting for a decision']]),
    typed('h4','Why it is needed'),typed('p',item.why||'No reason was given.','officeText'),
    ...(item.resources.length?[typed('h4','What it is about'),resources]:[]),
    typed('h4','If you agree'),typed('p',item.yes),typed('h4','If you do not'),typed('p',item.no)]
   if(item.input!==undefined)parts.push(typed('h4','Exact input'),typed('pre',visible(JSON.stringify(item.input,null,2))))
   parts.push(...(manageMission?await answer(item):[typed('p','A coordinator decides about this.','officeMuted')]))
   if(current(view)&&chosen===item.id&&mine===asked)place(parts)
  }
  // What a person can do right here. Results, code and memory need reading first.
  async function answer(item){
   const buttons=row(),post=(path,body)=>async()=>{await request(path,'POST',body);chosen='';await refresh();await detail();show(true)}
   if(item.run){
    const team=await ui.tasks.crew(),run=team.runs.find(one=>one.id===item.run)||await request('/runtime/runs/'+item.run)
    const tasks=team.tasks||[],own=tasks.find(one=>one.key===run.task),word=one=>!one?'removed':one.status!=='completed'?'not finished':one.accepted?'accepted':'finished, not accepted'
    const inputs=(own?.depends_on||[]).map(key=>{const one=tasks.find(task=>task.key===key);return key+' · revision '+(one?.revision??'?')+' · '+word(one)})
    const waiting=tasks.filter(one=>one.depends_on.includes(run.task)).map(one=>one.key+' · '+one.title)
    const tested=run.checkpoint.submission?.workspace
    return [typed('h4','Built on'),typed('p',inputs.join('; ')||'No earlier task.','officeText'),
     typed('h4','Waits for this'),typed('p',waiting.join('; ')||'Nothing.','officeText'),
     ...(tested?[typed('h4','Code'),typed('p','Revision '+tested.revision,'officeText')]:[]),
     typed('h4','Decide'),ui.tasks.run(run,team)]
   }
   if(item.kind==='taken')buttons.append(action('Accept result',post('/plan/tasks/'+encodeURIComponent(item.ref)+'/accept',{revision:item.version}),true),action('Read the task',()=>navigate('Tasks',{task:item.ref})))
   if(item.kind==='mission')buttons.append(action('Accept mission',post('/operations/accept',{revision:item.version}),true),action('Read the results',()=>navigate('Missions',{revision:item.version})))
   if(item.kind==='plan')buttons.append(action('Accept plan',post('/plan/proposals/'+item.ref,{action:'accept'}),true),action('Reject plan',post('/plan/proposals/'+item.ref,{action:'reject'})),action('Read the plan',()=>ui.legacy('openMissionWorkspace','missionWorkspaceNav','Inbox')))
   if(item.kind==='code')buttons.append(action('Read the change and decide',()=>navigate('Files and Artifacts',item.ref),true))
   if(['memory','correction'].includes(item.kind))buttons.append(action('Read the record and decide',()=>navigate('Shared Memory',item.ref),true))
   if(item.kind==='board')buttons.append(action('Open the tasks',()=>navigate('Tasks'),true))
   if(item.kind==='connection')buttons.append(action('Connect this agent',()=>navigate('Agents',{agent:item.ref,connect:true}),true))
   if(item.kind==='tool_change')buttons.append(action('Read the tool and decide',()=>navigate('Integrations'),true))
   if(item.kind==='file')buttons.append(action('Allow for 24 hours',post('/approvals/'+item.ref,{action:'approve'}),true),action('Do not allow',post('/approvals/'+item.ref,{action:'decline'})))
   if(item.kind==='outbound'){
    // The server wants the owner's token, and someone other than the member who asks.
    if(!owner||item.applicant===nameTag)return [typed('h4','Decide'),typed('p','The sandbox owner decides this, and nobody can approve their own request.','officeMuted')]
    const review=decision=>async()=>{await api('/outbound/'+item.ref+'/review',{method:'POST',headers:{'Content-Type':'application/json','X-Owner':owner},body:JSON.stringify({decision})});chosen='';await refresh();await detail();show(true)}
    buttons.append(action('Approve this one request',review('approve'),true),action('Do not send',review('decline')))
   }
   if(item.kind==='publish'){
    const decide=(decision,to)=>post('/repository/changes/'+item.ref,{decision,to,head:item.version})
    const names={branch:'Save to a new branch in my folder',main:'Save to my main branch',pull:'Publish as a draft pull request'}
    buttons.append(...(item.places||['pull']).map((to,i)=>action(names[to],decide('publish',to),!i)),action('Do not publish',decide('decline')),action('Read the change',()=>navigate('Tasks',{task:item.task})))
   }
   if(item.kind==='outcome'){
    const form=typed('div'),note=field(form,'What you saw')
    const say=happened=>async()=>post('/tools/executions/'+item.ref+'/checked',{happened,note:note.value})()
    buttons.append(action('It happened',say(true),true),action('It did not happen',say(false)))
    return [typed('h4','Decide'),typed('p','Check at the other end first.','officeMuted'),form,buttons]
   }
   if(item.kind==='member'){
    const form=typed('div'),role=field(form,'Role',{type:'select',options:[['worker','Worker, takes part'],['observer','Observer, only reads']]})
    buttons.append(action('Let them in',async()=>post('/membership/requests/'+item.ref,{action:'approve',role:role.value})(),true),action('Turn down',post('/membership/requests/'+item.ref,{action:'reject'})))
    return [typed('h4','Decide'),form,buttons]
   }
   return [typed('h4','Decide'),buttons]
  }
  filter.onchange=draw
  // One loader for both lists, because a page has one way to refresh.
  let told=''
  await source(view,()=>Promise.all([request('/office/approvals'),request('/office/decisions')]),([found,done])=>{
   if(JSON.stringify(done)!==told){told=JSON.stringify(done);swap(past,[done.length?table(['Decision','About','Who','When','Note'],done.map(item=>[item.label,item.task?action(item.about||item.task,()=>navigate('Tasks',{task:item.task})):item.about,item.by,time(item.at),item.note])):empty('Nothing was decided yet.')])}
   const next=JSON.stringify(found),same=JSON.stringify(items.find(item=>item.id===chosen))===JSON.stringify(found.find(item=>item.id===chosen))
   ui.waiting(found.length);if(next===previous)return
   const first=!previous;previous=next;items=found;draw()
   if(first&&!chosen&&innerWidth>900)chosen=items[0]?.id||''
   if(first||!same){draw();return detail().catch(report)}
  })
 }
 // The first mission. It shows what will happen before anything is written.
 async function example(view){
  await source(view,()=>request('/example'),found=>{
   const node=typed('article','','officeCard officeMission')
   node.append(typed('small','Simulation · scripted agents, no model, no charges'),typed('h3',found.objective))
   if(!found.available){node.append(typed('p','This sandbox has its own mission. Try the example in a new one.'));swap(panel,[node]);return}
   for(const text of [...found.roles,found.permissions,found.isolation,found.cost,found.needs])node.append(typed('p',text,'officeText'))
   for(const [name,text] of Object.entries(found.files)){const box=typed('details');box.append(typed('summary',name+(name==='ticket.py'?' · has the bug':' · the failing case')),typed('pre',text));node.append(box)}
   const step=found.next
   if(step&&manageMission)node.append(typed('p','Next: '+step.label),action(step.label,async()=>{
    if(step.action==='start')await request('/example/start','POST')
    else if(step.action==='accept_task')await request('/plan/tasks/'+step.task+'/accept','POST',{revision:step.revision})
    else await request('/operations/accept','POST',{revision:step.revision})
    await refresh()
   },true))
   if(found.started)node.append(action('Read the results',()=>navigate('Tasks')))
   if(found.started&&!step)node.append(typed('p','Done. You accepted the fix, the review and the mission.','officeText'),action('Download the reviewed package',()=>download('/export/package','costramesh-mission.zip'),true))
   swap(panel,[node])
  })
 }
 const mode=item=>item.runtime==='native'?'Inside CostraMesh':[item.access==='write'?'may change files':'reads only',item.commands&&'may run commands',item.isolated&&'only in a container'].filter(Boolean).join(', ')
 async function monitor(view){
  const body=typed('div','','officeColumn');panel.append(body)
  await source(view,()=>request('/office/monitor'),found=>{
   const agents=found.workers.agents,online=agents.filter(item=>item.online),today=found.today,task=(key,run)=>action(key,()=>navigate('Tasks',run?{run}:{task:key}))
   const mission=found.mission,overdue=found.running.filter(item=>item.overdue)
   swap(body,[
    numbers([['Running now',found.running.length,''],['Queued',found.queued.length,''],['Lost or failed today',found.failed.length,found.failed.length?'bad':''],['Connected workers',online.length+found.workers.models.filter(item=>item.online).length,''],['Tokens today',officeCharts.amount(today.tokens),''],['Agent time today',officeCharts.span(today.seconds),'']]),
    typed('p',(mission?(mission.halted?'The mission is stopped, so nothing new starts. ':'Mission: '+mission.objective.slice(0,160)+'. '):'No mission is set. ')+'Tasks: '+(Object.entries(found.tasks).map(([name,count])=>count+' '+state(name).toLowerCase()).join(', ')||'none')+'.','officeMuted'),
    ...(overdue.length?[typed('p',overdue.length+(overdue.length===1?' run has':' runs have')+' passed the time of its last sign of life. CostraMesh takes it back within a few seconds.','officeAlert')]:[]),
    typed('h3','Running'),found.running.length?table(['Task','Agent','Try','For','Runs on','May do','Reserved','Last note'],found.running.map(item=>[task(item.task,item.run),item.name,item.attempt,officeCharts.span(item.seconds),runtimeName(item.runtime),mode(item),[item.reserved_tokens&&number(item.reserved_tokens)+' tokens',item.reserved_usd!==null&&dollars(item.reserved_usd),item.most_seconds&&'at most '+officeCharts.span(item.most_seconds)].filter(Boolean).join(', '),item.progress||''])):empty('No agent is working.'),
    typed('h3','Tools and tests'),found.programs.length?table(['What','Kind','Task','State','Since'],found.programs.map(item=>[item.what,state(item.kind),task(item.task),state(item.state),item.started?ago(item.started):''])):empty('No tool or test is running.'),
    typed('h3','Queue'),found.queued.length?table(['Task','Agent','Waits for','Why'],found.queued.map(item=>[task(item.task,item.run),item.name,officeCharts.span(item.seconds),item.reason||'The next free place of its agent'])):empty('The queue is empty.'),
    typed('h3','Lost and failed tries in the last 24 hours'),found.failed.length?table(['Task','Agent','Try','What happened','Reason','When'],found.failed.map(item=>[task(item.task,item.run),item.name,item.attempt,badge(state(item.state),'failed'),item.reason||'No reason was reported.',ago(item.started)])):empty('Nothing was lost.'),
    typed('h3','Workers'),agents.length||found.workers.models.length?workerTable(found):empty('No worker is connected.'),
    action('Workers and infrastructure',()=>navigate('Workers and Infrastructure')),
   ])
  })
 }
 const isolation=value=>({container:'In a container',none:'Not isolated',process:'Not isolated'}[value]||'Not reported')
 function workerTable(found){
  return table(['Worker','Runs on','State','Last sign','Work','Isolation','Commands'],[
   ...found.workers.agents.map(item=>[action(item.name,()=>navigate('Agents',item.agent)),runtimeName(item.runtime)+' '+(item.version||''),badge(item.online?'Connected':item.allowed?'Disconnected':'Key withdrawn',item.online?'available':item.allowed?'superseded':'rejected'),ago(item.heartbeat),item.running+' of '+item.slots,isolation(item.isolation),item.commands?'Allowed':'Not allowed']),
   ...found.workers.models.map(item=>['Model worker',item.kind==='embedded'?'Inside the server':'Own process',badge(item.online?'Connected':'Gone',item.online?'available':'superseded'),ago(item.seen),item.lanes+' lanes','Runs no programs','']),
  ])
 }
 async function infrastructure(view){
  const body=typed('div','','officeColumn');panel.append(body)
  await source(view,()=>request('/office/monitor'),found=>{
   const s=found.state,sum=counts=>Object.entries(counts).map(([name,count])=>count+' '+state(name).toLowerCase()).join(', ')||'none',size=s.storage_bytes
   const last=found.workers.agents
   swap(body,[
    numbers([['API processes',found.workers.api,''],['Model workers',s.workers,s.ready?'':'wait'],['Free and used lanes',s.lanes,''],['Agent workers',last.filter(item=>item.online).length+' of '+last.length,''],['Stored files',size>1048576?(size/1048576).toFixed(1)+' MiB':(size/1024).toFixed(0)+' KiB','']]),
    ...(s.ready?[]:[typed('p','No model worker is running, so tasks of model agents, tools and tests wait. The operator starts one with the server.','officeAlert')]),
    ...(s.stalled_runs.length?[typed('p',s.stalled_runs.length+' runs have an unknown outcome or lost their worker.','officeAlert')]:[]),
    typed('h3','Workers'),last.length||found.workers.models.length?workerTable(found):empty('No worker is connected.'),
    typed('p','A worker reports its isolation itself. To be sure, start it yourself with the container option and choose "only in a container" for the task.','officeMuted'),
    typed('h3','Connections'),last.length?table(['Agent','Key','Connected since','Reconnections','Key valid until'],last.map(item=>[item.name,item.label,time(item.connected),item.reconnections,time(item.expires)])):empty('No agent worker has connected in the last seven days.'),
    typed('h3','Work in the database'),facts([['Agent runs',sum(s.agent_runs)],['Tool calls',sum(s.tool_executions)],['Code tests',sum(s.workspace_checks)],['File checks',sum(s.artifact_checks)]]),
    typed('p','Model workers and API processes serve every sandbox of this installation. The operator checks backups, keys and disk space with the doctor command.','officeMuted'),
   ])
  })
 }
 async function activity(view){
  const bar=row(),body=typed('div','','officeColumn'),more=action('Show older events',()=>load(true));bar.className='officeFilters'
  const group=field(bar,'Show',{type:'select',options:Object.entries(ui.trail.groups)}),agent=field(bar,'Agent',{type:'select',options:[['','All agents']]});panel.append(bar,body,more)
  let shown=[],oldest=0
  async function load(older=false){
   const found=await request('/audit/events?'+new URLSearchParams({group:group.value,agent:agent.value,before:older?oldest:0,limit:60}))
   if(!current(view))return
   ui.trail.know(found.agents);const value=agent.value;agent.replaceChildren(new Option('All agents',''),...Object.entries(found.agents).map(([id,name])=>new Option(name,id)));agent.value=value
   // A refresh keeps the older events that somebody has already opened.
   shown=older?[...shown,...found.events]:[...found.events,...shown.filter(item=>item.cursor<(found.events.at(-1)?.cursor||0))]
   oldest=shown.at(-1)?.cursor||0;more.hidden=!found.more&&(older||shown.length===found.events.length);draw()
  }
  let previous=''
  function draw(){
   const next=shown.map(item=>item.cursor).join();if(next===previous&&next)return
   previous=next;const parts=[];let day=''
   for(const item of shown){
    const date=new Date(item.created).toLocaleDateString(undefined,{weekday:'long',year:'numeric',month:'long',day:'numeric'})
    if(date!==day){day=date;parts.push(typed('h3',date,'officeDay'),typed('ol','','trailEvents'))}
    parts.at(-1).append(ui.trail.entry(item,key=>navigate('Audit Trail',key)))
   }
   body.replaceChildren(...(parts.length?parts:[empty('No event fits these filters.')]))
  }
  group.onchange=agent.onchange=()=>{shown=[];load().catch(report)}
  await source(view,()=>load(),()=>{})
 }
 return {overview,approvals,monitor,infrastructure,activity,example}
}
