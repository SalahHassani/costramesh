// What happened: the timeline of a mission, every event, and the complete record of one task.
const officeTrail=ui=>{
 const {typed,row,empty,action,field,request,source,navigate,time,download,panel,state,number,current,may}=ui
 const groups={'':'Everything',progress:'Progress',context:'Context and memory',tools:'Tools',decisions:'Decisions of people',files:'File changes',tests:'Tests',teamwork:'Teamwork',workers:'Workers',problems:'Problems and recovery'}
 // Plain words for the events that people look for. Others keep their name.
 const words={
  'task.created':'Task created','task.edited':'Task changed','task.scheduled':'Assigned by the scheduler','task.started':'Task started','task.completed':'Task completed','task.failed':'Task failed','task.blocked':'Task blocked',
  'agent.run.decision':'A person decided','agent.run.ready':'Waiting for the agent','agent.run.running':'Agent took the task','agent.run.verifying':'Result submitted','agent.run.completed':'Result accepted, run completed','agent.run.failed':'Run failed','agent.run.cancelled':'Run cancelled','agent.run.waiting_for_human':'Asked a person','agent.run.waiting_for_tool':'Waiting for a tool','agent.run.recovery':'Attempt lost, another one may start','agent.run.indeterminate':'Outcome unknown','agent.run.progress':'Progress',
  'agent.context.provided':'Context provided','memory.retrieved':'Shared memory given','agent.tool.queued':'Tool requested, already allowed','agent.tool.checked':'A person checked an unknown result','agent.change.publish_approved':'Publication approved','agent.change.publish_declined':'Publication refused','agent.change.publish_withdrawn':'Publication taken back','agent.change.published':'Draft pull request opened','agent.change.publish_failed':'Publication failed','agent.tool.review_requested':'Tool requested, waits for a person','agent.tool.approved':'Tool approved','agent.tool.rejected':'Tool rejected','agent.tool.refused':'Tool refused by the server','agent.tool.completed':'Tool finished','agent.tool.failed':'Tool failed',
  'agent.artifact.added':'File returned','workspace.opened':'Workspace opened','workspace.changed':'Code changed','workspace.approve':'Code approved','workspace.reject':'Code rejected',
  'workspace.check.running':'Test started','workspace.check.passed':'Test passed','workspace.check.failed':'Test failed','artifact.check.running':'File check started','artifact.check.passed':'File check passed','artifact.check.failed':'File check failed',
  'agent.delegation.proposed':'Work delegated','agent.delegation.accepted':'Delegation accepted','agent.delegation.rejected':'Delegation rejected','agent.review.requested':'Review requested','agent.review.submitted':'Review submitted','agent.review.resolved':'Review decided','agent.question.answered':'Question answered',
  'agent.worker.connected':'Worker connected','agent.worker.disconnected':'Worker disconnected','agent.worker.returned':'Worker is back','agent.worker.reconnected':'Worker reconnected',
 }
 const title=kind=>words[kind]||state(kind.split('.').slice(-2).join(' ').replaceAll('_',' '))
 const bad=item=>item.groups.includes('problems')
 let agents={}
 const person=name=>name.startsWith('agent:')?(agents[name.slice(6)]||'Removed agent'):name.startsWith('system')?'CostraMesh':name
 const clock=value=>new Date(value).toLocaleTimeString()
 function facts(pairs){
  const node=typed('dl','','officeFacts')
  for(const [name,value] of pairs)if(value||value===0){const text=typed('dd');text.append(value);node.append(typed('dt',name),text)}
  return node
 }
 function detail(item){
  const p=item.payload
  if(p.erased)return 'The details were erased.'
  if(item.kind==='agent.run.decision')return state(p.action||'')
  return [p.reason||p.note,p.tool,p.name,p.read&&p.read.name+' version '+p.read.version,p.attempt&&'attempt '+p.attempt,p.runtime,p.model,p.verdict,
   p.changed&&p.changed+' files: '+Object.keys(p.files||{}).slice(0,4).join(', '),p.records&&p.records.join(', '),p.parts&&number(p.characters)+' characters'].filter(Boolean).join(' · ')
 }
 function entry(item,open){
  const line=typed('li','','trailEvent'+(bad(item)?' bad':'')),head=typed('div','','officeRow')
  head.append(typed('strong',title(item.kind)),typed('small',clock(item.created)));head.lastChild.title=time(item.created)
  line.append(head,typed('p',[person(item.source.name),open&&item.task,detail(item)].filter(Boolean).join(' · '),'officeMuted'))
  if(open&&item.task)head.append(action('Open task',()=>open(item.task)))
  const more=typed('details');more.append(typed('summary','Record '+item.cursor))
  more.addEventListener('toggle',()=>{if(more.open&&more.childElementCount===1)more.append(typed('pre',JSON.stringify({kind:item.kind,...item.payload,hash:item.hash},null,1)))})
  line.append(more);return line
 }
 function table(names,rows){
  const box=typed('div','','trailTable'),node=typed('table'),head=typed('tr')
  head.append(...names.map(name=>typed('th',name)));node.append(head)
  for(const cells of rows){const line=typed('tr');for(const cell of cells){const place=typed('td');place.append(cell??'');line.append(place)}node.append(line)}
  box.append(node);return box
 }
 function section(name,count,content){
  const node=typed('details','','trailPart');node.open=true
  node.append(typed('summary',name+(count===null?'':' · '+count)),content);return node
 }
 function money(run){
  const cost=run.cost,known=['reported','estimated'].filter(name=>cost[name+'_usd']!==null).map(name=>'$'+Number(cost[name+'_usd']).toFixed(4)+' '+name)
  if(cost.attempts_of_unknown_cost)known.push(cost.attempts_of_unknown_cost+' attempts of unknown cost')
  return known.join(', ')||'Cost unknown'
 }
 function origin(file){
  return facts([['Version',file.version+(file.previous?' after '+file.previous:', the first')],['Made by',person(file.author)],['Made',time(file.created)],['SHA-256',file.sha256?file.sha256.slice(0,16)+'…':'Shown to those who may read the file'],
   ['Tests',file.tests.length?file.tests.map(test=>test.profile+' '+test.state).join(', '):'None'],['Reviews',file.reviews.length?file.reviews.map(item=>person('agent:'+item.reviewer)+': '+(item.verdict||'open')).join(', '):'None'],
   ['Accepted',file.accepted?'By '+file.accepted.by+', '+time(file.accepted.at):'Not yet'],['Mission revision',file.mission],['Read by',file.used_by.join(', ')]])
 }
 function footprint(item,open){
  const parts=[],head=typed('div','','officeRow'),task=item.task
  head.append(typed('h3',task.title),typed('span',state(item.outcome),'officeBadge state-'+(item.outcome==='accepted'?'verified':['failed','rejected'].includes(item.outcome)?'failed':'')))
  const links=row()
  if(task.origin)links.append(action(state(task.origin.how)+' from '+task.origin.task,()=>open(task.origin.task)))
  links.append(...task.depends_on.map(key=>action('Needs '+key,()=>open(key))))
  links.append(action('Download the record',()=>download('/audit/tasks/'+encodeURIComponent(task.key),'task-'+task.key+'.json')))
  parts.push(head,links,facts([['Task',task.key],['Mission revision',item.mission.revision],['Started',item.started?time(item.started):'Not started'],['Ended',item.ended&&time(item.ended)],
   ['Retries',item.retries],['Cancelled',item.cancellations],['Accepted by',item.accepted_by||'Nobody yet'],['Done when',task.criteria]]))
  for(const run of item.runs){
   const box=typed('div'),used=run.tokens
   box.append(facts([['Program',[run.runtime.id,run.runtime.version].filter(Boolean).join(' ')],['Model',run.model.answered.join(', ')||run.model.requested||'Not reported'],['Tokens',number(used.input_tokens)+' in, '+number(used.output_tokens)+' out'],['Cost',money(run)],['Reason',run.reason]]),
    table(['Attempt','Outcome','Started','Seconds','Isolation'],run.attempts.each.map(one=>[one.attempt,state(one.state)+(one.reason?': '+one.reason:''),clock(one.started),one.elapsed_ms===null?'':(one.elapsed_ms/1000).toFixed(1),one.isolation||''])),
    action('Open the run',()=>navigate('Tasks',{run:run.run})))
   parts.push(section('Run of '+run.agent.name,run.attempts.count+' attempts',box))
  }
  if(item.tools.length)parts.push(section('Tool receipts',item.tools.length,table(['Tool','Permission','Outcome','Seconds','Input'],item.tools.map(call=>{
   const input=typed('details');input.append(typed('summary',call.input_sha256.slice(0,8)+'…'),typed('pre',JSON.stringify(call.input,null,1)))
   return [call.tool+' '+call.version,call.permission.decision+(call.permission.by?', '+call.permission.by:''),state(call.state)+(call.error?': '+call.error:''),call.seconds??'',input]
  }))))
  const {files,code}=item.deliverables
  if(files.length){
   const box=typed('div','','officeColumn')
   for(const file of files){
    const one=typed('div','','officeCard'),earlier=typed('div')
    one.append(typed('strong',file.name),origin(file),earlier,action('All versions',async()=>{
     const all=await request('/audit/files/'+encodeURIComponent(file.file))
     earlier.replaceChildren(...all.map(version=>origin(version)))
    }));box.append(one)
   }
   parts.push(section('Files',files.length,box))
  }
  if(code.length)parts.push(section('Code revisions',code.length,table(['Revision','By','When','Digest','State'],code.map(one=>[one.revision+(one.parent!==null?' after '+one.parent:'')+', base '+one.base,person(one.author),time(one.created),one.digest.slice(0,12)+'…',state(one.state)]))))
  const tests=item.events.filter(event=>/\.check\.(passed|failed|cancelled)$/.test(event.kind))
  if(tests.length)parts.push(section('Test receipts',tests.length,table(['Test','Outcome','When','What'],tests.map(event=>[event.payload.profile||'Code',state(event.kind.split('.').pop()),time(event.created),event.payload.revision?'revision '+event.payload.revision:event.payload.version?'version '+event.payload.version:'']))))
  const events=typed('ol','','trailEvents');events.append(...item.events.map(event=>entry(event)))
  parts.push(section('Everything in order',item.events.length+(item.events_left_out?'+':''),events))
  return parts
 }
 function chart(found,open,chosen){
  const starts=found.tasks.flatMap(task=>[...task.runs.flatMap(run=>run.attempts.map(one=>one.started)),...task.moments.map(one=>one.at)]).map(value=>+new Date(value))
  const now=+new Date(found.until),busy=found.tasks.some(task=>task.runs.some(run=>run.attempts.some(one=>!one.ended)))
  const from=Math.min(...starts,now),last=Math.max(...found.tasks.flatMap(task=>[...task.runs.flatMap(run=>run.attempts.map(one=>+new Date(one.ended||now))),...task.moments.map(one=>+new Date(one.at))]),from),until=busy?now:last
  const span=Math.max(until-from,1),at=value=>((+new Date(value)-from)/span*100).toFixed(2)
  const node=typed('div','','trailChart')
  node.setAttribute('role','list');node.setAttribute('aria-label','Timeline of tasks')
  for(const task of found.tasks){
   const line=typed('div','','trailLine'),track=typed('div','','trailTrack'),label=action(task.title,()=>open(task.key))
   line.setAttribute('role','listitem');label.dataset.task=task.key;label.setAttribute('aria-current',task.key===chosen?'true':'false')
   label.append(typed('small',[state(task.state),task.runs.map(run=>run.name).filter((name,index,all)=>all.indexOf(name)===index).join(', '),task.depends_on.length&&'needs '+task.depends_on.join(', ')].filter(Boolean).join(' · ')))
   for(const run of task.runs)for(const one of run.attempts){
    const bar=typed('span','','trailBar state-'+one.state),end=one.ended||found.until
    bar.style.left=at(one.started)+'%';bar.style.width=Math.max(at(end)-at(one.started),.4)+'%'
    bar.title=run.name+', attempt '+one.attempt+': '+state(one.state)+', '+clock(one.started)+' to '+(one.ended?clock(one.ended):'now')
    track.append(bar)
   }
   for(const moment of task.moments){
    const kind=['problems','decisions','tests','files','teamwork'].find(name=>moment.groups.includes(name)),mark=typed('span','','trailMark '+kind)
    mark.style.left=at(moment.at)+'%';mark.title=title(moment.kind)+', '+clock(moment.at);track.append(mark)
   }
   line.append(label,track);node.append(line)
  }
  const scale=typed('div','','trailScale');scale.append(typed('span',time(from)),typed('span',busy?'Now':time(until)))
  const legend=typed('div','','trailLegend')
  for(const [kind,text] of [['bar','Attempt'],['problems','Problem'],['decisions','Decision'],['tests','Test'],['files','File'],['teamwork','Teamwork']]){const key=typed('span');key.append(typed('i','',kind==='bar'?'trailBar':'trailMark '+kind),text);legend.append(key)}
  node.append(scale,legend);return node
 }
 // The activity page and the overview tell the same events in the same words.
 ui.trail={title,entry,groups,know:found=>{agents=found}}
 return async function(view,selection){
  const proof=typed('p','','officeMuted'),buttons=row(),lines=typed('section'),filters=row(),split=typed('div','','officeSplit'),left=typed('div','','officeColumn'),right=typed('section','','officeDetail'),events=typed('ol','','trailEvents')
  proof.setAttribute('role','status');right.setAttribute('aria-label','Selected task');right.tabIndex=-1
  panel.append(typed('p','Written down by the server while it happened. Nobody can edit it, and a change in the database would show.','officeMuted'),proof,buttons,lines)
  buttons.append(action('Download the report',()=>download('/audit/report','mission-record.json')))
  if(may.manage)buttons.append(action('Download the signed records',()=>download('/audit/export','audit-records.jsonl.gz')))
  const group=field(filters,'Show',{type:'select',options:Object.entries(groups)}),agent=field(filters,'Agent',{type:'select',options:[['','All agents']]}),tool=field(filters,'Tool',{type:'select',options:[['','All tools']]})
  const only=field(filters,'Only the selected task',{type:'checkbox'})
  const more=action('Show older events',()=>search(true))
  left.append(typed('h3','Events'),filters,events,more);split.append(left,right);panel.append(split)
  let chosen='',oldest=0
  function fill(select,options,all){const value=select.value;select.replaceChildren(new Option(all,''),...options);select.value=value}
  async function search(older=false){
   const found=await request('/audit/events?'+new URLSearchParams({group:group.value,agent:agent.value,tool:tool.value,task:only.checked?chosen:'',before:older?oldest:0,limit:50}))
   if(!current(view))return
   agents=found.agents
   fill(agent,Object.entries(agents).map(([id,name])=>new Option(name,id)),'All agents');fill(tool,found.tools.map(name=>new Option(name,name)),'All tools')
   const nodes=found.events.map(item=>entry(item,show))
   if(older)events.append(...nodes);else events.replaceChildren(...(nodes.length?nodes:[empty('No event fits these filters.')]))
   oldest=found.events.at(-1)?.cursor||0;more.hidden=!found.more
  }
  async function verify(){
   const found=await request('/audit/integrity')
   if(!current(view))return
   const mark=found.checkpoint
   proof.className=found.intact?'officeMuted':'officeAlert'
   proof.textContent=found.intact?'✓ All '+number(Object.values(found.streams).reduce((sum,value)=>sum+value,0))+' records fit together. '+(mark?(mark.signed?'Last signed ':'Last checkpoint, not signed, ')+time(mark.made)+(mark.copied?', with a copy outside the database.':'.'):'The first checkpoint comes within ten minutes.')
    :'Records were changed or removed outside CostraMesh: '+found.problems.map(item=>[item.stream||'checkpoint '+item.checkpoint,item.at,item.problem].filter(Boolean).join(' ')).join('; ')+'. Ask the operator to compare with the copies.'
  }
  async function draw(){
   const found=await request('/audit/timeline')
   if(!current(view))return
   lines.replaceChildren(typed('h3','Timeline'),found.tasks.some(task=>task.runs.length||task.moments.length)?chart(found,show,chosen):empty('The timeline starts with the first task that an agent works on.'))
  }
  async function show(key){
   const item=await request('/audit/tasks/'+encodeURIComponent(key))
   if(!current(view))return
   const moved=chosen!==key;chosen=key
   right.replaceChildren(...footprint(item,show))
   for(const label of lines.querySelectorAll('[data-task]'))label.setAttribute('aria-current',label.dataset.task===key?'true':'false')
   if(only.checked)await search()
   if(moved)right.focus({preventScroll:innerWidth>900})
  }
  for(const input of [group,agent,tool,only])input.onchange=()=>search().catch(ui.report)
  right.append(empty('Select a task to see how it went, from the first event to the acceptance.'))
  await source(view,async()=>{await search();await Promise.all([draw(),verify()]);return null},()=>{})
  if(selection)await show(selection)
 }
}
