// Missions: the objective, its earlier versions, and one page with everything about a mission.
const officeMissions=ui=>{
 const {typed,row,list,empty,card,action,field,facts,badge,chip,table,tabs,swap,request,source,navigate,time,download,panel,state,number,current,write,refresh}=ui
 async function templates(view){
  const cards=list(),controls=row()
  controls.append(action('Back to the mission',()=>navigate('Missions')))
  panel.append(controls,typed('p','A template is a mission that you can use again. It names the goal, the roles, the tasks and what each result must prove. It never starts an agent and never gives one a permission.','officeMuted'))
  if(manageMission)panel.append(await templateEditor(view))
  if(!current(view))return
  panel.append(cards)
  const [items,agents,projects,runtimes]=await Promise.all([request('/templates'),request('/agents'),request('/projects'),request('/projects/runtimes')])
  if(!current(view))return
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
   await request('/templates/'+item.key,'DELETE');await navigate('Missions','templates')
  }))
  node.append(tools)
  if(!manageMission)return node
  const form=typed('details');form.append(typed('summary','Use '+item.title))
  const values=item.blanks.map(blank=>{
   const input=field(form,blank.label+(blank.required?'':' (optional)'),{type:'textarea',value:blank.default})
   input.maxLength=2000;return [blank.name,input]
  })
  const able=role=>staff.filter(agent=>role.permissions.every(name=>agent.permissions.includes(name)))
  const roles=item.roles.map(role=>[role.name,field(form,'Who is the '+role.title,{type:'select',options:[['','Decide later'],...able(role).map(agent=>[agent.id,agent.name+' · '+ui.runtimeName(agent.runtime)])]})])
  for(const role of item.roles)if(!able(role).length)form.append(typed('p','None of your shared agents may be the '+role.title+'. It needs: '+['task.execute',...role.permissions].map(name=>ui.permissionNames[name]||name).join(', ')+'.','officeMuted'))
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
   for(const task of plan.tasks){const line=typed('li',task.title);line.append(typed('p',task.instructions),typed('p','Completion criteria · '+task.criteria));if(task.contract)line.append(ui.tasks.contractText(task.contract));tasks.append(line)}
   shown.replaceChildren(typed('h4',place.value==='new'?plan.objective:'Tasks for the current mission'),tasks,action('Create these tasks',async()=>{
    const mission=await request('/plan/mission')
    const made=await request('/templates/'+item.key+'/start','POST',{...answers(),key,revision:mission?.revision||0,place:place.value,...(project&&project.value?{project:project.value,profile:profile.value}:{})})
    await navigate('Missions')
    const left=[made.without_agent.length&&'Without an agent: '+made.without_agent.join(', '),made.without_workspace.length&&'Without a code workspace: '+made.without_workspace.join(', ')].filter(Boolean)
    panel.prepend(typed('p',['Created '+made.tasks.length+' tasks. No agent has started.',...left,'Go to Tasks to start them.'].join(' '),'officeWorker'))
   },true));shown.hidden=false
  },true),shown)
  node.append(form)
  return node
 }
 async function templateEditor(view){
  const node=typed('details','','officeCard');node.append(typed('summary','Make a template'))
  const tasks=(await request('/plan/tasks')).filter(task=>task.status!=='cancelled')
  if(!current(view))return node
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
   await navigate('Missions','templates')
  },true))
  return node
 }
 // A public, signed page about the accepted mission. Nothing goes out before its preview.
 async function receiptForm(anchor,view){
  if(anchor.parentElement.querySelector('.officeReceipt'))return
  const form=typed('section','','officeCard officeReceipt')
  anchor.after(form)
  const names=field(form,'Show the names of people and agents',{type:'checkbox',value:true})
  const titles=field(form,'Show the objective, task titles and file names',{type:'checkbox',value:true})
  const days=field(form,'Days that the link works',{type:'number',value:30})
  const said=typed('p','','officeMuted'),shown=typed('div'),links=typed('div','','officeColumn')
  said.setAttribute('role','status')
  let seen=''
  const choices=()=>({names:names.checked,titles:titles.checked})
  const list=async()=>{
   const made=await request('/receipts')
   if(!current(view))return
   links.replaceChildren(...made.map(item=>{
    const line=row()
    line.append(typed('span','Made by '+item.by+' '+time(item.created)+' · '+(item.state==='open'?'works until '+time(item.expires):item.state)))
    if(item.state==='open')line.append(action('Revoke',async()=>{await request('/receipts/'+item.id+'/revoke','POST');await list()}))
    return line
   }))
  }
  const publish=action('Publish this receipt',async()=>{
   const made=await request('/receipts','POST',{seen,days:Number(days.value),...choices()})
   const link=location.origin+made.path,open=typed('a',link)
   open.href=made.path;open.target='_blank';open.rel='noreferrer'
   shown.replaceChildren(typed('p','Copy the link now. It is not shown again.'),open,
    action('Copy link',()=>navigator.clipboard.writeText(link)),
    typed('p','Give people this key by another way, so they can check the receipt: '+made.key))
   publish.hidden=true;await list()
  },true)
  publish.hidden=true
  const hide=()=>{publish.hidden=true;shown.replaceChildren()}
  names.onchange=titles.onchange=hide
  form.append(action('Show what will be public',async()=>{
   const found=await request('/receipts/preview?'+new URLSearchParams(choices()))
   const frame=typed('iframe','','officePreview')
   frame.title='Preview of the public receipt';frame.sandbox='';frame.srcdoc=found.page
   seen=found.digest;shown.replaceChildren(typed('p','Anyone with the link can read this. Check it for private text.'),frame)
   publish.hidden=false
  }),shown,publish,said,links)
  await list()
 }
 async function plannerForm(anchor,view){
  if(anchor.nextElementSibling?.classList.contains('officePlanner'))return
  const agents=(await request('/agents')).filter(agent=>agent.owner===nameTag&&agent.shared&&agent.permissions.includes('task.plan')&&agent.provider!=='external')
  if(!current(view))return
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
    if(!current(view))return
    const plan=await request('/runtime/plans/'+key)
    const phase=plan.generation.state
    result.textContent=phase==='completed'?(plan.auto_accept?'Plan accepted.':'Plan is ready in the proposal inbox.'):'Planning · '+state(phase)
    if(!['queued','running'].includes(phase)){await refresh();return}
   }
   result.textContent='The planner is still working. Check mission activity for its result.'
  },true),result)
 }
 const words={active:'Active',stopped:'Stopped',completed:'Reached',replaced:'Replaced'}
 const looks={active:'running',stopped:'blocked',completed:'verified',replaced:'superseded'}
 async function page(view,selection){
  if(selection==='templates')return templates(view)
  if(selection?.revision)return one(view,selection)
  const controls=row(),now=typed('section','','officeColumn'),past=typed('section','','officeColumn')
  controls.append(action('Objective and task editor',()=>ui.legacy('openMissionWorkspace')),action('Mission templates',()=>navigate('Missions','templates')))
  if(manageMission)controls.append(action('Plan with an agent',()=>plannerForm(controls,view)),action('Share a receipt',()=>receiptForm(controls,view)))
  panel.append(controls,now,past)
  let older=[],oldest=0
  const more=async()=>{
   const found=await request('/office/missions?before='+oldest);older.push(...found);await refresh()
  }
  await source(view,()=>Promise.all([request('/office/missions'),request('/office/overview')]),([missions,state])=>{
   const last=missions.at(-1)?.revision,[first,...recent]=missions
   const earlier=[...recent,...older.filter(item=>item.revision<last)]
   oldest=(earlier.at(-1)||first)?.revision||0
   swap(now,first?[typed('h3','Current mission'),missionCard(first,state)]:[empty('No objective yet. Write one in the editor, or start from a template.')])
   swap(past,earlier.length?[typed('h3','Earlier objectives'),...earlier.map(item=>{
    const line=action('',()=>navigate('Missions',{revision:item.revision})),head=row();line.className='officeItem state-'+looks[item.state]
    head.append(typed('strong',item.objective),badge(words[item.state],looks[item.state]))
    line.append(head,typed('small',['revision '+item.revision,time(item.created)+' to '+time(item.until),item.accepted?'accepted by '+item.accepted.by:'by '+item.actor].join(' · ')));return line
   }),...(oldest>1?[action('Show earlier objectives',more)]:[])]:[])
  })
 }
 // The current mission in short. The overview shows the same card.
 function missionCard(item,office){
  const node=typed('article','','officeCard officeMission'),head=row(),links=row(),status=office.status,now=office.mission
  head.append(typed('small',(item.accepted?'Reached':now.halted?'Stopped':'Active')+' · revision '+item.revision),badge({manual:'People start every task',hybrid:'Agents work, people decide',automatic:'Agents work on their own'}[item.mode]||item.mode,''))
  node.append(head,typed('h3',item.objective))
  if(now.constraints)node.append(typed('p',now.constraints,'officeMuted'))
  node.append(progress(office.tasks))
  if(now.halted)node.append(typed('p','The mission is stopped. No new agent steps will start.','officeAlert'))
  if(now.accepted)node.append(typed('p','Accepted by '+now.accepted_by+'.'))
  if(item.reopened)node.append(typed('p','Reopened after it was accepted.','officeWorker'))
  links.append(action('Open mission',()=>navigate('Missions',{revision:item.revision}),true),action('Task graph',()=>navigate('Missions',{revision:item.revision,tab:'Task Graph'})))
  if(manageMission&&item.accepted)links.append(action('Download package',()=>download('/export/package','costramesh-mission.zip')))
  if(manageMission&&!now.accepted){
   const ready=office.approvals.find(one=>one.kind==='mission')
   if(ready)links.append(action('Accept mission',async()=>{await request('/operations/accept','POST',{revision:item.revision});await refresh()},true))
   links.append(action(now.halted?'Resume mission':'Stop mission',async()=>{
    if(!now.halted&&!confirm('Stop new agent steps and tool calls in this mission?'))return
    await request('/operations/stop','PUT',{halted:!now.halted});await refresh()
   }))
  }
  if(!status.tasks)node.append(typed('p','There are no tasks yet.','officeMuted'))
  node.append(links);return node
 }
 const steps=[['accepted','accepted'],['open','waiting for a person'],['running','in progress'],['stuck','blocked or failed'],['waiting','not started']]
 // Finished and accepted are two colours, because only one of them has been checked.
 function progress(tasks){
  const live=tasks.filter(task=>task.status!=='cancelled'),count=Object.fromEntries(steps.map(([key])=>[key,0]))
  for(const task of live)count[{accepted:'accepted',unaccepted:'open',review:'open',running:'running',waiting:'waiting',waits:'waiting'}[task.stage]||'stuck']++
  const node=typed('div','','officeProgress'),bar=typed('div','','officeBar')
  const said=steps.filter(([key])=>count[key]&&key!=='accepted').map(([key,label])=>count[key]+' '+label).join(', ')
  bar.setAttribute('role','img');bar.setAttribute('aria-label',live.length?count.accepted+' of '+live.length+' tasks accepted'+(said?', '+said:''):'No tasks')
  for(const [key] of steps)if(count[key]){const part=typed('i','',key);part.style.flexGrow=count[key];bar.append(part)}
  node.append(bar,typed('p',live.length?count.accepted+' of '+live.length+' tasks accepted'+(said?' · '+said:''):'No tasks yet','officeMuted'));return node
 }
 // Columns by dependency, so that work flows from left to right.
 function graph(tasks,chosen,open){
  const byKey=new Map(tasks.map(task=>[task.key,task])),level=new Map()
  const depth=(key,seen)=>{
   if(level.has(key))return level.get(key)
   if(seen.has(key))return 0
   const before=byKey.get(key).depends_on.filter(item=>byKey.has(item)),value=before.length?1+Math.max(...before.map(item=>depth(item,new Set([...seen,key])))):0
   level.set(key,value);return value
  }
  for(const task of tasks)depth(task.key,new Set())
  const wide=216,high=114,gapX=56,gapY=16,columns=[],place=new Map()
  for(const task of tasks)(columns[level.get(task.key)]||=[]).push(task)
  // A task stands near the tasks it needs, which keeps most lines short.
  columns.forEach((column,x)=>{
   if(x)column.sort((a,b)=>middle(a)-middle(b))
   column.forEach((task,y)=>place.set(task.key,{x:x*(wide+gapX),y:y*(high+gapY)}))
  })
  function middle(task){const known=task.depends_on.map(key=>place.get(key)).filter(Boolean);return known.reduce((sum,item)=>sum+item.y,0)/(known.length||1)}
  const frame=typed('div','','officeGraph'),area=typed('div'),lines=document.createElementNS('http://www.w3.org/2000/svg','svg')
  const width=columns.length*(wide+gapX)-gapX,height=Math.max(...columns.map(column=>column.length))*(high+gapY)-gapY
  area.style.width=width+'px';area.style.height=height+'px';lines.setAttribute('width',width);lines.setAttribute('height',height);lines.setAttribute('aria-hidden','true')
  for(const task of tasks)for(const key of task.depends_on){
   const from=place.get(key),to=place.get(task.key);if(!from)continue
   const line=document.createElementNS('http://www.w3.org/2000/svg','path'),x1=from.x+wide,y1=from.y+high/2,x2=to.x,y2=to.y+high/2,bend=(x2-x1)/2
   line.setAttribute('d',`M${x1} ${y1}C${x1+Math.min(bend,60)} ${y1} ${x2-Math.min(bend,60)} ${y2} ${x2} ${y2}`)
   line.setAttribute('class',(byKey.get(key).status==='completed'?'met':'')+(chosen&&[key,task.key].includes(chosen)?' near':''));lines.append(line)
  }
  area.append(lines)
  for(const task of tasks.toSorted((a,b)=>level.get(a.key)-level.get(b.key)||place.get(a.key).y-place.get(b.key).y)){
   const node=action('',()=>open(task.key)),at=place.get(task.key),undecided=task.status==='completed'&&!task.accepted,line=row()
   node.className='officeNode state-'+(undecided?'proposed':task.status);node.dataset.task=task.key;node.style.left=at.x+'px';node.style.top=at.y+'px'
   node.setAttribute('aria-current',task.key===chosen?'true':'false')
   line.append(chip(task))
   if(task.lost_attempts)line.append(typed('small',task.lost_attempts+(task.lost_attempts===1?' lost try':' lost tries')))
   node.append(typed('strong',task.title),line,typed('small',[task.name||'Nobody assigned',task.blocker].filter(Boolean).join(' · ')));node.title=task.blocker||task.title;area.append(node)
  }
  frame.append(area);return frame
 }
 const names=['Overview','Task Graph','Agents','Conversation','Files','Shared Memory','Execution Trace','Replay','Usage','Reviews']
 async function one(view,selection){
  const revision=selection.revision,tab=names.includes(selection.tab)?selection.tab:'Overview',body=typed('div','','officeColumn')
  let item=await request('/office/missions/'+revision)
  if(!current(view))return
  const head=typed('div','','officeTitleRow'),text=typed('div')
  text.append(action('All missions',()=>navigate('Missions')),typed('h3',item.objective),typed('p',['Revision '+item.revision,'by '+item.actor,time(item.created),item.until&&'until '+time(item.until),item.accepted&&'accepted by '+item.accepted.by].filter(Boolean).join(' · '),'officeMuted'))
  text.firstChild.className='officeLink';head.append(text,badge(words[item.state],looks[item.state]))
  panel.append(head,tabs(names,tab,next=>navigate('Missions',{revision,tab:next})))
  if(item.until&&!['Overview','Task Graph'].includes(tab))panel.append(typed('p','This objective was replaced. The page shows the work that was done while it was valid.','officeMuted'))
  const draw={Overview:summary,'Task Graph':tasks,Agents:staff,Conversation:view=>ui.conversation(view,new Set(item.tasks.map(task=>task.key))),Files:files,'Shared Memory':view=>ui.pages['Shared Memory'](view),'Execution Trace':view=>ui.pages['Audit Trail'](view,selection.task),Usage:usage,Reviews:reviews,Replay:replayed}[tab]
  if([summary,tasks,staff,files,usage,reviews,replayed].includes(draw))panel.append(body)
  const read=async()=>{item=await request('/office/missions/'+revision);return item}
  await draw(view)
  // Read back from the records. It runs nothing, so looking twice changes nothing.
  async function replayed(){
   await source(view,()=>request('/office/missions/'+revision+'/replay'),found=>{
    const parts=[typed('p','This is what was recorded, in order. Nothing is run again: no model is asked and nothing is sent.','officeMuted')]
    if(found.inconsistencies?.length)parts.push(typed('h4','Records that disagree'),...found.inconsistencies.map(text=>typed('p',text,'officeAlert')))
    parts.push(typed('h4','What did not finish, and why'),found.failures.length?table(['Task','Who or what','State','Tries','Reason'],found.failures.map(item=>[item.task,item.agent,item.state,item.attempts,item.reason])):empty('Nothing failed.'))
    if(found.actions.length)parts.push(typed('h4','Tool calls'),table(['Tool','Task','State','Decided by','Outside effect'],found.actions.map(item=>[item.tool,item.task,item.state+(item.verification==='person'?' (a person checked)':''),item.approver||'',item.side_effect?'yes':'no'])))
    parts.push(typed('h4','In order'),found.events.length?table(['When','What','Who','Task'],found.events.map(item=>[time(item.at),ui.trail.title(item.kind),item.actor,item.task||''])):empty('Nothing was recorded.'))
    if(found.more)parts.push(typed('p','Only the first '+found.events.length+' events are shown. The Execution Trace has the rest.','officeMuted'))
    swap(body,parts)
   })
  }
  async function summary(){
   await source(view,async()=>[await read(),item.until?null:await request('/office/overview')],([found,office])=>{
    const stuck=found.tasks.filter(task=>['blocked','failed'].includes(task.stage)),parts=[]
    if(office?.mission)parts.push(missionCard(found,office))
    else parts.push(facts([['Constraints',found.constraints]]),progress(found.tasks))
    if(found.history==='partial')parts.push(typed('p','Partial history: no acceptance was recorded for this objective, so its tasks show their names and state as they are today.','officeWorker'))
    parts.push(ui.numbers([['Tasks',found.tasks.length],['Agents that worked',found.agents.length],['Files',found.files.length],['Code workspaces',found.code.length]]))
    if(stuck.length)parts.push(typed('h3','Blocked or failed'),...stuck.map(task=>taskLine(task,revision)))
    parts.push(typed('h3','Tasks'),...(found.tasks.length?found.tasks.map(task=>taskLine(task,revision)):[empty('No task belongs to this mission.')]))
    swap(body,parts)
   })
  }
  async function tasks(){
   let chosen=selection.task||'',team=null,previous=''
   const split=typed('div','','officeStage'),stage=typed('section'),side=typed('section','','officeDetail');side.setAttribute('aria-label','Selected task');side.tabIndex=-1;side.hidden=true;stage.setAttribute('aria-label','Task graph')
   split.append(stage,side);body.append(split)
   const legend=typed('p','Work goes from left to right. A line leads from a task to one that needs it, and turns green when the first one is done. Select a task to see its work.','officeMuted');body.prepend(legend)
   const draw=()=>{
    const held=stage.querySelector('.officeGraph'),left=held?.scrollLeft,top=held?.scrollTop
    swap(stage,[item.tasks.length?graph(item.tasks,chosen,open):empty('No tasks yet.')])
    const made=stage.querySelector('.officeGraph');if(made&&held){made.scrollLeft=left;made.scrollTop=top}
    const task=team?.tasks.find(one=>one.key===chosen);side.hidden=!task;split.classList.toggle('open',!!task)
    if(task)side.replaceChildren(action('Close',()=>{chosen='';draw()}),...ui.tasks.detail(task,team,{open,start:manageMission&&(key=>navigate('Tasks',{task:key,start:true}))}))
   }
   const open=key=>{chosen=key;draw();side.focus({preventScroll:innerWidth>900})}
   await source(view,()=>Promise.all([read(),ui.tasks.crew()]),([,found])=>{
    const next=JSON.stringify([item.tasks,found])
    if(next===previous||(side.contains(document.activeElement)&&document.activeElement.matches('textarea,input,select')))return
    previous=next;team=found;draw()
   })
  }
  async function staff(){
   await source(view,read,found=>swap(body,[found.agents.length?table(['Agent','Role','Tasks','Accepted runs','Failed runs','Worked on'],found.agents.map(agent=>[action(agent.name,()=>navigate('Agents',agent.agent)),agent.role||'',number(agent.tasks),number(agent.completed),number(agent.failed),agent.keys.join(', ')])):empty('No agent has worked on this mission yet.')]))
  }
  async function files(){
   await source(view,read,found=>swap(body,[typed('h3','Files that agents returned'),
    found.files.length?table(['File','Version','Task','Made','Tests','Accepted',''],found.files.map(file=>[file.name,file.version,file.task,time(file.created),file.tests.map(test=>test.profile+' '+test.state).join(', ')||'None',file.accepted?'By '+file.accepted.by:'Not yet',action('Download '+file.name,()=>download('/files/'+file.file+'/'+file.version,file.name))])):empty('No files yet.'),
    typed('h3','Code'),found.code.length?table(['Project','Task','Agent','Revision','State',''],found.code.map(code=>[code.project,code.task,code.name,code.head+' on version '+code.base,state(code.state),action('Review '+code.project,()=>navigate('Files and Artifacts',code.id))])):empty('No code workspace belongs to this mission.')]))
  }
  async function usage(){
   const dollars=value=>value===null?'':value>0&&value<0.01?'less than $0.01':'$'+Number(value).toFixed(4)
   await source(view,read,found=>swap(body,found.usage===null?[empty('A coordinator can see what a mission costs.')]:[
    typed('p','Reported comes from the tool, estimated from your price list. They are never added together, and neither is an invoice.','officeMuted'),
    found.usage.length?table(['Task','Agent','Runs on','Tries','Tokens','Reported','Estimated','Unknown cost','Time'],found.usage.map(line=>[line.task||'',line.name,ui.runtimeName(line.runtime),number(line.attempts),number(line.tokens),dollars(line.reported_usd),dollars(line.estimated_usd),line.unknown?number(line.unknown)+' tries':'',officeCharts.span(line.seconds)])):empty('No agent has used anything yet.')]))
  }
  async function reviews(){
   await source(view,async()=>[await read(),await ui.tasks.crew()],([found,team])=>{
    if(body.contains(document.activeElement)&&document.activeElement.matches('textarea'))return
    const keys=new Set(found.tasks.map(task=>task.key)),run=new Map(team.runs.map(one=>[one.id,one])),agent=id=>team.agents.find(one=>one.id===id)?.name||'Another agent'
    const mine=team.reviews.filter(one=>keys.has(run.get(one.run)?.task))
    swap(body,[typed('p','A review is advice. A person decides about the result.','officeMuted'),...(mine.length?mine.map(one=>{
     const node=card(found.tasks.find(task=>task.key===run.get(one.run).task).title,one.verdict||'running')
     node.append(typed('p',agent(one.reviewer)+' about the work of '+agent(one.author)+(one.other_model?', with another tool or model':', with the same tool and model'),'officeMuted'),ui.tasks.reviewCard(one),action('Open task',()=>navigate('Tasks',{run:one.run})));return node
    }):[empty('Nobody has reviewed work of this mission yet.')])])
   })
  }
 }
 function taskLine(task,revision){
  const line=action('',()=>navigate('Missions',{revision,tab:'Task Graph',task:task.key})),head=row(),undecided=task.status==='completed'&&!task.accepted
  line.className='officeItem state-'+(undecided?'proposed':task.status);head.append(typed('strong',task.title),chip(task))
  line.append(head,typed('small',[task.name||'Nobody assigned',task.progress,task.blocker,task.attempts&&task.attempts+(task.attempts===1?' try':' tries')].filter(Boolean).join(' · ')));return line
 }
 return {page,missionCard,progress,taskLine}
}
