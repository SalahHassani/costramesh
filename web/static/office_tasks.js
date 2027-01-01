// Tasks: what has to be done, who does it, and every control for a run.
const officeTasks=ui=>{
 const {typed,row,empty,card,action,field,facts,badge,request,source,navigate,time,download,panel,state,number,current,report,refresh,drafts,expanded,runtimeName,swap,chip}=ui
 const ended=['completed','failed','cancelled']
 function contractText(contract){
  const needs=[contract.output,contract.format&&'format '+contract.format,contract.files?.length&&'files '+contract.files.join(', '),contract.tests&&'passed tests',contract.evidence&&contract.evidence+' cited findings',
   ...(contract.conditions||[]),...(contract.failures||[]).map(item=>'must not happen: '+item),contract.verification&&'checked by '+contract.verification,
   contract.other_model&&'a reviewer with another tool or model',contract.second_person&&'acceptance by a second person'].filter(Boolean)
  return typed('p','The result must have · '+(needs.join(' · ')||'nothing more'),'officeMuted')
 }
 function delegationCard(item){
  const node=typed('section','','officeResult')
  node.append(typed('strong','Proposed split of work'),typed('p',item.rationale))
  for(const task of item.tasks)node.append(typed('p',task.title+' · '+task.criteria))
  const controls=row(), decide=choice=>request('/runtime/delegations/'+item.id,'POST',{action:choice}).then(()=>refresh())
  controls.append(action('Approve split',()=>decide('accept'),true),action('Reject split',()=>decide('reject')))
  node.append(controls);return node
 }
 // The commits and their diff come with one run only, because they are long.
 async function changed(rid,box){
  const made=(await request('/runtime/runs/'+rid)).changes,parts=[]
  if(!made){box.replaceChildren();return}
  parts.push(typed('p',`${made.commits.length} commit(s) on ${made.branch} in ${made.repository}: ${made.files.join(', ')}`))
  if(made.pull_url?.startsWith('saved:'))parts.push(typed('p','Saved to the folder: '+made.pull_url.slice(6)))
  else if(made.pull_url){const link=typed('a','Draft pull request');link.href=made.pull_url;link.target='_blank';link.rel='noreferrer';parts.push(link)}
  if(made.pull_error)parts.push(typed('p','Pull request not opened: '+made.pull_error+' Publish it again from Approvals.'))
  if(!made.pull_url&&made.publish_state)parts.push(typed('p',made.publish_state==='approved'?made.publish_by+' asked to publish this. The worker that holds it opens the draft pull request.':made.publish_by+' kept this change from GitHub.'))
  if(!made.pull_url&&made.publish_state==='approved'&&manageMission)parts.push(action('Take back the approval',()=>request('/repository/changes/'+rid,'POST',{decision:'withdraw',head:made.head}).then(()=>changed(rid,box))))
  if(made.redacted)parts.push(typed('p','Text that looks like a credential is hidden here, so no pull request is opened for this change.'))
  if(made.conflicts.length)parts.push(typed('p','Conflicts with the main branch: '+made.conflicts.join(', ')))
  const shown=document.createElement('details');shown.append(typed('summary','Show the changes'),typed('pre',visible(made.diff)+(made.truncated?'\n[The diff is longer. Read the rest in the repository.]':'')));parts.push(shown)
  box.replaceChildren(...parts)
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
   note.dataset.draft=item.id
   note.oninput=()=>drafts.set(item.id,note.value)
   node.append(action('Overrule review',async()=>{
    if(!note.value.trim())throw Error('Enter a reason.')
    await request('/runtime/reviews/'+item.id+'/resolve','POST',{resolution:'overruled',note:note.value})
    drafts.delete(item.id);await refresh()
   }))
  }
  return node
 }
 const sending=new Set()
 function renderRun(run,team={delegations:[],reviews:[],reviewers:[]}){
  const pending=team.delegations.find(item=>item.id===run.checkpoint.delegation&&item.state==='pending')
  const node=card(run.task,run.state),checkpoint=run.checkpoint
  const controls=row()
  const worker=team.agents?.find(agent=>agent.id===run.agent)
  node.append(typed('p',[worker&&worker.name+' on '+runtimeName(worker.runtime),run.step_count+(run.step_count===1?' step':' steps'),run.profile_revision&&(run.profile_revision==='unknown'?'profile revision unknown':'profile revision '+run.profile_revision),time(run.created)].filter(Boolean).join(' · '),'officeMuted'))
  const spent=run.usage
  if(spent)node.append(typed('p','Tokens · '+[spent.input_tokens!==undefined&&number(spent.input_tokens)+' in ('+number(spent.cached_input_tokens)+' from cache) · '+number(spent.output_tokens)+' out',spent.unreported&&'not known for '+number(spent.unreported)+(spent.unreported===1?' attempt':' attempts')].filter(Boolean).join(' · '),'officeMuted'))
  if(run.state==='running'&&checkpoint.progress)node.append(typed('p',checkpoint.progress,'officeWorker'))
  if(checkpoint.reason)node.append(typed('p',checkpoint.reason))
  if(run.state==='ready'&&checkpoint.budget_wait)node.append(typed('p','Waiting for budget. '+checkpoint.budget_wait.reason,'officeWorker'))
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
  if(run.trust?.from.length)node.append(typed('p','This task comes from '+run.trust.from.join(', ')+'.'+(run.trust.needs_container.length?' Only a worker that uses containers takes it, until the agent’s owner allows '+run.trust.needs_container.join(', ')+'.':'')))
  if(checkpoint.submission){
   const result=typed('div','','officeResult')
   result.append(typed('p',checkpoint.submission.summary))
   if(checkpoint.submission.limitations)result.append(typed('p',checkpoint.submission.limitations))
   for(const item of checkpoint.submission.artifacts||[])result.append(action('Download '+item.name,()=>download('/files/'+item.file+'/'+item.version,item.name)))
   if(checkpoint.submission.changes){
    const box=typed('div','Loading the changes');result.append(box)
    changed(run.id,box).catch(error=>box.replaceChildren(typed('p','The changes could not be read: '+error.message,'officeAlert')))
   }
   if(checkpoint.submission.workspace)result.append(action('Review code changes',()=>navigate('Files and Artifacts',checkpoint.submission.workspace.id)))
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
  // Each question or result belongs to one step, so a draft never lands on the next one.
  const draft=run.id+':'+run.step_count
  let vouch=null
  async function send(command,message='',charged=null){
   // A redrawn button is a new one, so a second press is stopped here.
   if(sending.has(run.id))return
   if(['answer','revise'].includes(command)&&!message.trim())throw Error(command==='answer'?'Write an answer first.':'Write what has to change first.')
   sending.add(run.id)
   try{
    await request('/runtime/runs/'+run.id+'/control','POST',{action:command,version:run.version,message,charged_tokens:charged,confirmed:!!vouch?.checked})
    drafts.delete(draft);drafts.delete(run.id);await refresh()
   }finally{sending.delete(run.id)}
  }
  if(['ready','running','waiting_for_tool'].includes(run.state)&&!run.directive)controls.append(action('Pause',()=>send('pause')))
  if(run.state==='paused'&&checkpoint.cost_review)controls.append(action('Allow unknown cost',()=>send('approve_cost'),true))
  else if(run.state==='paused')controls.append(action('Resume',()=>send('resume'),true))
  if(run.state==='failed')controls.append(action('Retry',()=>send('retry')))
  if(!['completed','failed','cancelled'].includes(run.state)&&run.directive!=='cancel')controls.append(action('Cancel run',async()=>{
   if(confirm('Cancel this run?'))await send('cancel')
  }))
  if(run.state==='waiting_for_human'&&pending)node.append(delegationCard(pending))
  else if(['waiting_for_human','verifying'].includes(run.state)){
   const planned=team.tasks?.find(item=>item.key===run.task)
   const response=field(node,run.state==='waiting_for_human'?'Answer':'Revision instructions',{type:'textarea',value:drafts.get(draft)||''})
   response.dataset.draft=draft
   response.oninput=()=>drafts.set(draft,response.value)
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
      drafts.delete(draft);await refresh()
     }))
    }).catch(report)
   }
   const needed=planned?.reviews||0
   const support=new Set(team.reviews.filter(item=>item.run===run.id&&item.exact&&(item.other_model||!planned?.contract?.other_model)&&((item.verdict==='supports'&&item.explicit)||item.resolution==='overruled')).map(item=>item.reviewer)).size
   lacking=needed>support||team.reviews.some(item=>item.run===run.id&&item.current&&!item.verdict)
   if(lacking){
    if(needed)node.append(typed('p',support+' of '+needed+' required reviews support this result.','officeMuted'))
    controls.append(action('Accept without reviews',async()=>{
     if(!response.value.trim())throw Error('Write the reason in the text field first.')
     await request('/runtime/runs/'+run.id+'/control','POST',{action:'accept',version:run.version,message:response.value,without_reviews:true,confirmed:!!vouch?.checked})
     drafts.delete(draft);await refresh()
    }))
   }
  }
  const reviewers=team.reviewers.filter(agent=>agent.id!==run.agent)
  if(run.state==='verifying'&&reviewers.length&&(!team.reviews.some(item=>item.run===run.id&&item.current)||(team.tasks?.find(item=>item.key===run.task)?.reviews||0)>team.reviews.filter(item=>item.run===run.id&&item.exact).length)){
   const reviewer=field(node,'Reviewer',{type:'select',options:reviewers.map(agent=>[agent.id,agent.name])})
   controls.append(action('Ask for a review',async()=>{
    await request('/runtime/reviews','POST',{run:run.id,reviewer:reviewer.value});await refresh()
   }))
  }
  const others=(team.agents||[]).filter(agent=>agent.id!==run.agent&&agent.owner===run.actor&&agent.shared&&agent.permissions?.includes('task.execute'))
  if(others.length&&!['completed','cancelled'].includes(run.state)&&(run.state!=='running'||worker?.runtime!=='native')){
   const move=typed('details'),target=field(move,'Agent',{type:'select',options:others.map(agent=>[agent.id,agent.name+' · '+runtimeName(agent.runtime)])})
   const why=field(move,'Note for the next agent')
   move.prepend(typed('summary','Move to another agent'))
   move.append(action('Move this task',async()=>{
    if(!confirm('Stop this run and give the task to the selected agent? It may use its configured model service.'))return
    await request('/runtime/runs/'+run.id+'/reassign','POST',{agent:target.value,version:run.version,allow_provider:true,note:why.value});await refresh()
   }))
   node.append(move)
  }
  if(run.state==='waiting_for_tool'&&checkpoint.pending_tool){
   const tool=typed('details')
   tool.append(typed('summary',checkpoint.pending_tool.tool),typed('pre',visible(JSON.stringify(checkpoint.pending_tool,null,2))))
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
 // Three ways to start work. None of them runs before somebody presses its button.
 async function forms(view,wanted,done){
  const [tasks,catalog,profiles,files,registry,members]=await Promise.all([
   request('/plan/tasks'),request('/runtime/tools'),request('/runtime/execution-profiles'),request('/files'),request('/tools/registry'),request('/agents'),
  ])
  if(!current(view))return []
  const profilesById=new Map(members.map(agent=>[agent.id,agent]))
  const queue=typed('details','','officeCard')
  queue.open=!!wanted
  queue.append(typed('summary','Queue work'))
  const task=field(queue,'Assigned task',{type:'select',options:tasks.filter(item=>item.assignee&&item.status==='waiting').map(item=>[item.key,item.title])})
  if(wanted)task.value=wanted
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
   await done(task.value)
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
  compare.addEventListener('toggle',()=>rank().catch(report))
  about.onchange=goal.onchange=()=>rank().catch(report)
  compare.append(ranked);crew.append(compare)
  crew.append(action('Start team',async()=>{
   const chosen=boxes=>boxes.filter(([,box])=>box.checked).map(([id])=>id)
   if(!chosen(jobBoxes).length||!chosen(staffBoxes).length)throw Error('Choose at least one task and one agent.')
   await request('/runtime/team','POST',{key:crypto.randomUUID().slice(0,32),tasks:chosen(jobBoxes),agents:chosen(staffBoxes),goal:goal.value,
    allow_provider:crewConsent.checked,external:{access:'write',commands:crewCommands.checked,isolated:crewIsolated.checked}})
   await navigate('Tasks')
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
  const found=[queue,crew,verify]
  found.pick=key=>{task.value=key;offer()}
  return found
 }
 // What the server knows about tasks and runs, read together.
 async function crew(){
  const [tasks,runs,delegations,reviews,agents]=await Promise.all([request('/plan/tasks'),request('/runtime/runs?limit=100'),request('/runtime/delegations'),request('/runtime/reviews'),request('/agents')])
  return {tasks,runs,delegations,reviews,agents,reviewers:agents.filter(agent=>agent.permissions?.includes('task.review'))}
 }
 // One task with its runs. The task list, the graph and the approvals show the same panel.
 function detail(task,team,{open,start}){
  const parts=[],head=row(),links=row(),runs=team.runs.filter(run=>run.task===task.key),who=team.agents.find(agent=>agent.id===task.assignee)
  head.append(typed('h3',task.title),chip(task))
  for(const key of task.depends_on){
   const before=team.tasks.find(item=>item.key===key)
   links.append(action('Needs '+(before?.title||key)+' · '+state(before?.status||'missing').toLowerCase(),()=>open(key)))
  }
  for(const next of team.tasks.filter(item=>item.depends_on.includes(task.key)))links.append(action('Needed by '+next.title,()=>open(next.key)))
  parts.push(head,facts([['Task',task.key],['Agent',who?.name||(task.assignee?'Another agent':'Nobody yet')],['Done when',task.criteria],['Accepted by',task.accepted],
   ['Needs',task.requires?.length&&task.requires.map(need=>need.capability+(need.verified?' (verified)':'')).join(', ')||''],['Tries',task.attempts||'']]))
  if(links.children.length)parts.push(links)
  parts.push(typed('p',task.instructions,'officeText'))
  if(task.contract)parts.push(contractText(task.contract))
  if(task.result)parts.push(typed('h4','Result'),typed('p',task.result,'officeResult'))
  const tools=row()
  if(task.status==='completed'&&!task.accepted){
   parts.push(typed('p','Finished by a worker. Nobody has accepted the result yet.','officeAlert'))
   if(manageMission)tools.append(action('Accept result',async()=>{await request('/plan/tasks/'+encodeURIComponent(task.key)+'/accept','POST',{revision:task.revision});await refresh()},true))
  }
  if(manageMission&&task.assignee&&task.status==='waiting'&&start)tools.append(action('Run assigned agent',()=>start(task.key),true))
  tools.append(action('Everything that happened',()=>navigate('Audit Trail',task.key)));parts.push(tools)
  if(runs.length)parts.push(typed('h4','Work on this task'),...runs.map(run=>renderRun(run,team)))
  return parts
 }
 const waits=['blocked','failed']
 // Tasks of the chat board are shown beside the mission's, with a way to move them in.
 function boardCard(task){
  const node=card(task.title);node.firstChild.append(chip(task))
  node.append(typed('p',[task.assignee||'nobody assigned',task.note].filter(Boolean).join(' · '),'officeMuted'))
  if(manageMission)node.append(action('Move into the mission',async()=>{
   await request('/plan/tasks?from_board='+task.id+'&from_revision='+task.revision,'PUT',{key:'board-'+task.id.slice(0,12),title:task.title,instructions:[task.title,task.note&&'Note: '+task.note,(task.result||task.partial)&&'Result so far: '+(task.result||task.partial)].filter(Boolean).join('\n\n').slice(0,6000),criteria:'A person accepts the result.'})
   await refresh()
  }))
  return node
 }
 const filters={open:['Open',task=>!['completed','cancelled'].includes(task.status)],running:['Running',task=>task.status==='running'],
  blocked:['Blocked or failed',task=>waits.includes(task.stage)],needs:['Needs you',task=>task.stage==='review'],decide:['Waiting for acceptance',task=>task.stage==='unaccepted'],
  done:['Accepted',task=>task.stage==='accepted'],all:['All',()=>true]}
 async function page(view,selection={}){
  if(typeof selection==='string')selection={task:selection}
  let chosen=selection.task||'',latest=null,previous='',starters=[]
  const tools=row(),bar=row(),split=typed('div','','officeSplit'),left=typed('section','','officeColumn'),right=typed('section','','officeDetail'),worker=typed('p','','officeMuted')
  left.setAttribute('aria-label','Tasks');right.setAttribute('aria-label','Selected task');right.tabIndex=-1;worker.setAttribute('role','status')
  const filter=field(bar,'Show',{type:'select',options:Object.entries(filters).map(([id,[name]])=>[id,name]),value:selection.filter||'all'}),words=field(bar,'Find a task')
  bar.className='officeFilters'
  panel.append(worker,tools,bar,split);split.append(left,right)
  tools.append(action('Objective and task editor',()=>ui.legacy('openMissionWorkspace')))
  function open(key,focus=true){
   chosen=key;draw()
   if(focus)right.focus({preventScroll:innerWidth>900})
  }
  async function begin(key){
   starters[0].open=true;starters.pick(key);starters[0].scrollIntoView({block:'nearest'});starters[0].querySelector('select').focus()
  }
  function draw(){
   if(!latest)return
   const wanted=words.value.trim().toLowerCase(),shown=latest.tasks.filter(task=>filters[filter.value][1](task)&&(!wanted||(task.key+' '+task.title).toLowerCase().includes(wanted)))
   const live=new Map();for(const run of latest.runs)if(!live.has(run.task))live.set(run.task,run)
   left.replaceChildren(typed('h3',shown.length+' of '+latest.tasks.length+' tasks'),...shown.map(task=>{
    const run=live.get(task.key),agent=latest.agents.find(item=>item.id===(run?.agent||task.assignee)),busy=run&&!ended.includes(run.state)
    const item=action('',()=>open(task.key)),line=row();item.className='officeItem state-'+(busy?run.state:task.status);item.dataset.task=task.key
    item.setAttribute('aria-current',task.key===chosen?'true':'false')
    line.append(typed('strong',task.title),chip(task))
    item.append(line,typed('small',[task.key,agent?.name||'nobody assigned',task.inputs==='provisional'&&task.depends_on.length&&'may start on unaccepted inputs',task.depends_on.length&&!task.dependencies_satisfied&&'waits for '+task.depends_on.join(', '),busy&&run.checkpoint.progress].filter(Boolean).join(' · ')))
    return item
   }))
   if(!latest.tasks.length)left.append(empty('No mission tasks. Make them in the editor, from a template, or let an agent plan them.'))
   const task=latest.tasks.find(item=>item.key===chosen)
   right.replaceChildren(...(task?detail(task,latest,{open,start:manageMission&&begin}):[empty('Select a task to see its work and decide about it.')]))
  }
  filter.onchange=words.oninput=draw
  if(manageMission){
   starters=await forms(view,selection.start?selection.task:'',async key=>{chosen=key||chosen;await ui.refresh()})
   if(!current(view))return
   const box=typed('div','','officeStarters');box.append(...starters);bar.before(box)
  }
  if(selection.run){
   const run=await request('/runtime/runs/'+selection.run)
   if(!current(view))return
   chosen=run.task
  }
  const moved=typed('section','','officeColumn');panel.append(moved)
  await source(view,()=>Promise.all([crew(),request('/runtime/health'),request('/runtime/checks'),request('/tasks')]),([team,health,checks,chatBoard])=>{
   const open=chatBoard.filter(task=>!['accepted','cancelled'].includes(task.stage))
   swap(moved,open.length?[typed('h3','On the chat board'),typed('p','Made in the chat or by a connected client, outside the mission.','officeMuted'),...open.map(boardCard)]:[])
   worker.textContent=health.ready?number(health.workers)+' active worker processes · '+number(health.lanes)+' lanes':'No active worker process. Tasks of model agents wait until one starts.'
   const revision=JSON.stringify([team,checks.map(item=>[item.id,item.state])])
   if(revision===previous||(previous&&right.contains(document.activeElement)&&document.activeElement.matches('textarea,input,select')))return
   previous=revision;latest=team;checked(checks)
   if(!chosen&&innerWidth>1100)chosen=team.tasks.find(filters[filter.value][1])?.key||''
   draw()
  })
  function checked(items){
   const old=panel.querySelector('.officeChecks');if(old)old.remove()
   if(!items.length)return
   const box=typed('section','','officeColumn officeChecks');box.append(typed('h3','File checks'),...items.map(check=>{
    const node=card(check.task+' · '+check.profile,check.state)
    if(check.result)node.append(typed('p',check.result.diagnostic))
    return node
   }));panel.append(box)
  }
 }
 return {page,detail,crew,run:renderRun,contractText,reviewCard}
}
