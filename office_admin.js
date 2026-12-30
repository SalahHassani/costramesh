// Costs, capabilities, permissions and connections: what people set up and keep an eye on.
const officeAdmin=ui=>{
 const {typed,row,list,empty,card,action,field,facts,badge,table,tabs,swap,write,request,source,navigate,time,panel,state,number,current,report,refresh,expanded,runtimeName,chart,moment,spans,kinds}=ui
 const progressParts=[['completed','Completed','#0aac23'],['running','In progress','#257de0'],['waiting','Not started','#8496a9'],['blocked','Blocked','#f47230'],['failed','Failed','#dc3c3d']]
 const runtimeSeries=[['native','#257de0'],['claude-code','#f47230'],['codex','#00b894'],['other','#8496a9']].map(([key,color])=>({key,color,name:runtimeName(key)}))
 const loadSeries=[{key:'running',name:'Running',color:'#257de0'},{key:'waiting',name:'Needs a person',color:'#f47230'},{key:'queued',name:'Queued',color:'#00b894'}]
 // The protocols that an outside agent can use, with the agents that use them here.
 const protocols=[['claude-code','Claude Code','A worker on your computer runs the installed program.'],['codex','Codex','A worker on your computer runs the installed program.'],['acp','Agent Client Protocol','A worker starts a local agent that speaks ACP.'],['mcp','Model Context Protocol','Your app connects to CostraMesh as an MCP server.'],['a2a','Agent2Agent','A worker passes tasks to an agent on another system.']]
 function outside(target,profiles){
  target.append(table(['Connection','How it works','Agents here'],protocols.map(([id,name,how])=>{
   const here=row();here.append(...profiles.filter(agent=>agent.runtime===id).map(agent=>action(agent.name,()=>navigate('Agents',agent.id))));return [name,how,here.children.length?here:'None']
  })),action('Add an agent',()=>navigate('Agents')))
  if(!$('openPeers').hidden)target.append(action('Link another sandbox',()=>ui.legacy('openPeers')))
 }
 async function integrations(view){
  const others=typed('div','','officeColumn'),catalog=typed('div','','officeCards officeWide'),receipts=list()
  const profiles=await request('/agents')
  if(!current(view))return
  const mine=profiles.filter(agent=>agent.owner===nameTag&&agent.shared&&agent.permissions?.includes('task.execute'))
  const names=new Map(profiles.map(agent=>[agent.id,agent.name]))
  const named=agent=>names.get(agent)||'Another agent'
  const connections=row()
  panel.append(typed('p','A tool runs only when it is enabled, granted to the agent and selected for the run. Tools that change something also ask for approval.','officeMuted'),
   typed('h3','Agents that run elsewhere'),others,typed('h3','Available tools'),connections,catalog,typed('h3','Tool receipts'),receipts)
  outside(others,profiles)
  function toolCard(tool){
   const node=card(tool.name,tool.available?(tool.enabled?'enabled':'disabled'):'unavailable')
   node.append(typed('p',tool.description),typed('p',[tool.server,tool.risk,tool.requires_approval?'needs approval':'no approval needed'].join(' · '),'officeMuted'))
   const path='/tools/registry/'+encodeURIComponent(tool.id)
   for(const grant of tool.grants){
    const line=row()
    line.append(typed('span',named(grant.agent)+(grant.version!==tool.version?' · outdated grant':'')+(grant.skip_approval?' · runs without approval in automatic missions':'')))
    if(manageMission)line.append(action('Remove '+named(grant.agent),async()=>{await request(path+'/grants/'+grant.agent,'DELETE');await refresh()}))
    node.append(line)
   }
   if(!manageMission)return node
   const change=typed('details')
   change.open=expanded.has(tool.id)
   change.addEventListener('toggle',()=>{if(change.isConnected){if(change.open)expanded.add(tool.id);else expanded.delete(tool.id)}})
   change.append(typed('summary','Change access'))
   if(tool.server!=='built-in'){
    const effect=field(change,'This tool can change something outside CostraMesh',{type:'checkbox',value:tool.side_effect})
    const set=enabled=>request(path,'PUT',{enabled,version:tool.version,side_effect:effect.checked}).then(()=>refresh())
    change.append(action(tool.enabled?'Save setting':'Enable tool',()=>set(true),!tool.enabled))
    if(tool.enabled)change.append(action('Disable and remove access',()=>set(false)))
   }
   if(tool.enabled&&tool.available){
    const open=mine.filter(agent=>!tool.grants.some(grant=>grant.agent===agent.id&&grant.version===tool.version))
    if(open.length){
     const agent=field(change,'Agent',{type:'select',options:open.map(item=>[item.id,item.name])})
     const skip=tool.side_effect?field(change,'Run without approval in automatic missions',{type:'checkbox'}):null
     change.append(action('Allow agent',async()=>{
      await request(path+'/grants','PUT',{agent:agent.value,version:tool.version,skip_approval:!!skip?.checked});await refresh()
     },true))
    }else change.append(typed('p',mine.length?'All your shared agents can use this tool.':'Share an agent with the task.execute permission first.','officeMuted'))
   }
   node.append(change);return node
  }
  let previous=''
  await source(view,()=>Promise.all([request('/tools/registry'),request('/tools/executions')]),([registry,executions])=>{
   if(panel.contains(document.activeElement)&&document.activeElement.matches('select,input'))return
   const revision=JSON.stringify([registry,executions])
   if(revision===previous)return
   previous=revision
   connections.replaceChildren()
   if(manageMission){
    if(!registry.servers.length)connections.append(typed('p','No MCP server is connected. The operator adds one when starting CostraMesh.','officeMuted'))
    for(const server of registry.servers)connections.append(action('Find tools on '+server,async()=>{await request('/tools/servers/'+server+'/discover','POST');await refresh()}))
   }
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
 async function charts(view){
  const grid=typed('div','','officeCharts')
  const range=field(panel,'Period',{type:'select',options:[[1,'Last 24 hours'],[7,'Last 7 days'],[30,'Last 30 days']],value:7})
  panel.append(grid);let previous=''
  range.onchange=()=>refresh().catch(report)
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
   const charts=officeCharts,priceSeries=[{key:'reported',name:'Reported',color:'#257de0'},{key:'estimated',name:'Estimated',color:'#0aac23'}]
   const priced=item=>({...item,reported:item.reported||0,estimated:item.estimated||0})
   const unknown=items=>{const sum=items.reduce((all,item)=>all+item.unknown,0);return 'Reported by the tool or estimated from your prices, never both for one attempt.'+(sum?' '+number(sum)+' attempts have no known cost.':'')}
   grid.replaceChildren(
    chart('Mission progress',counted?(data.progress.completed||0)+' of '+counted+' tasks completed':'',counted&&charts.split(parts),true),
    chart('Workload','Unfinished runs of each agent now',busy.length&&charts.bars(busy,loadSeries)),
    chart('Results','Accepted and failed runs',data.outcomes.length&&charts.bars(data.outcomes,[{key:'completed',name:'Accepted',color:'#0aac23'},{key:'failed',name:'Failed',color:'#dc3c3d'}])),
    chart('Time on tasks','Agent time for each task, all attempts together',data.durations.length&&charts.bars(data.durations.map(item=>({...item,name:item.task})),[{key:'seconds',name:'Time',color:'#257de0'}],charts.span)),
    chart('Accepted results','What people accepted in each period. Finished work that nobody accepted is not counted.',data.accepted.some(item=>item.results||item.missions)&&charts.columns(data.accepted.map((item,index)=>({...item,name:periods[index].name})),[{key:'results',name:'Results',color:'#0aac23'},{key:'missions',name:'Missions',color:'#257de0'}])),
    chart('Lost tries','Attempts that ended with a result, and attempts that were lost and had to start again',data.attempts.some(item=>item.completed||item.lost)&&charts.bars(data.attempts,[{key:'completed',name:'Ended with a result',color:'#257de0'},{key:'lost',name:'Lost',color:'#dc3c3d'}])),
    chart('Shared memory','Records that each contributor added',data.memory.length&&charts.bars(data.memory,[{key:'verified',name:'Verified',color:'#0aac23'},{key:'open',name:'Not verified',color:'#8496a9'},{key:'replaced',name:'Rejected or replaced',color:'#dc3c3d'}])),
    chart('Cost by agent',unknown(data.cost_by_agent),data.cost_by_agent.some(item=>item.reported||item.estimated)&&charts.bars(data.cost_by_agent.map(priced),priceSeries,money)),
    chart('Cost by mission',unknown(data.cost_by_mission),data.cost_by_mission.some(item=>item.reported||item.estimated)&&charts.bars(data.cost_by_mission.map(item=>({...priced(item),name:'Revision '+item.revision+' · '+item.objective.slice(0,60)})),priceSeries,money)),
    chart('Tokens','Input and output tokens that the runtimes reported',present.length&&charts.columns(periods,present)),
    chart('Cost','What the tools reported and what CostraMesh estimated from your prices. Not an invoice.'+(data.unpriced_steps?' '+number(data.unpriced_steps)+' steps have tokens but no cost.':''),periods.some(item=>item.cost||item.estimated)&&charts.columns(periods,[{key:'cost',name:'Reported',color:'#257de0'},{key:'estimated',name:'Estimated',color:'#0aac23'}],money)),
    chart('Agent activity','When each agent worked. Shows the latest 200 steps.',data.timeline.length&&charts.timeline(spans(data.timeline),Object.values(kinds),moment),true),
   )
   grid.querySelectorAll('details').forEach((item,index)=>{item.open=!!open[index]})
  })
 }
 async function costs(view){
  const summary=await request('/usage')
  if(!current(view))return
  const frame=card('Workspace tokens'), definition=typed('dl')
  for(const [label,value] of [
   ['Charged',summary.charged_tokens],['Reserved',summary.reserved_tokens],
   ['Available',summary.remaining_tokens],['Indeterminate calls',summary.indeterminate_runs],
  ])definition.append(typed('dt',label),typed('dd',number(value)))
  frame.append(definition)
  const limit=field(frame,'Workspace token ceiling',{type:'number',value:summary.token_limit})
  frame.append(action('Save ceiling',async()=>{
   if(!Number.isInteger(limit.valueAsNumber)||limit.valueAsNumber<0)throw Error('Enter a nonnegative token ceiling.')
   await request('/usage/budget','PUT',{tokens:limit.valueAsNumber});await navigate('Usage and Costs','costs')
  },true))
  panel.append(frame)
  const spent=await request('/usage/spending')
  if(!current(view))return
  const dollars=value=>value===null||value===undefined?'none':'$'+Number(value).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:4})
  const list=(title,rows)=>{const box=card(title),lines=typed('dl');for(const [label,value] of rows)lines.append(typed('dt',label),typed('dd',value));box.append(lines);panel.append(box);return box}
  const totals=spent.totals
  const money=list('Cost of this mission',[
   ['Reported by tools',dollars(totals.reported_usd)],['Estimated from your prices',dollars(totals.estimated_usd)],
   ['Confirmed by providers',dollars(totals.confirmed_usd)],['Invoiced',dollars(totals.invoiced_usd)],
   ['Attempts without a cost',number(totals.unpriced_attempts)],['Attempts without a usage report',number(totals.unreported_attempts)],
  ])
  money.append(typed('p','These are different sources for the same work, so do not add them. A tool may calculate its cost at list prices. Only an invoice shows what you pay.','officeMuted'))
  for(const item of spent.agents)money.append(typed('p',[item.name||'Removed agent',runtimeName(item.runtime),number(item.input_tokens+item.output_tokens)+' tokens'+(item.cached_input_tokens?' ('+number(item.cached_input_tokens)+' from cache)':''),
   item.reported_usd!==null&&dollars(item.reported_usd)+' reported',item.estimated_usd!==null&&dollars(item.estimated_usd)+' estimated'].filter(Boolean).join(' · ')))
  const bounds=card('Usage limits'),names=new Map(spent.agents.map(item=>[item.agent,item.name])),agents=await request('/agents'),tasks=await request('/plan/tasks'),links=await request('/gateway')
  if(!current(view))return
  for(const agent of agents)names.set(agent.id,agent.name)
  const subjects={mission:[],agent:agents.map(agent=>[agent.id,agent.name]),task:tasks.map(task=>[task.key,task.title]),worker:links.flatMap(link=>link.workers.map(worker=>[worker.instance,link.name+' · '+worker.instance.slice(0,8)])),
   provider:['openai','anthropic','ollama','a2a','acp','mcp'].map(name=>[name,name])}
  const scopes={mission:'Whole mission',agent:'One agent',task:'One task',worker:'One worker',provider:'One provider'}
  const measures=[['tokens','used_tokens','Most tokens',number,'tokens'],['amount_usd','used_usd','Most US dollars',dollars,''],['seconds','used_seconds','Most seconds of work',number,'seconds'],['attempts','used_attempts','Most attempts',number,'attempts'],['requests','used_requests','Most requests',number,'requests']]
  bounds.append(typed('p','CostraMesh reserves an amount before each attempt, so that two agents cannot spend the same rest. After a limit is reached no new work starts. Waiting runs are paused, and you resume them after raising the limit. '+spent.note,'officeMuted'))
  if(spent.reserved.attempts)bounds.append(typed('p',number(spent.reserved.attempts)+' attempts in progress hold '+number(spent.reserved.tokens)+' tokens'+(spent.reserved.amount_usd!==null?' and '+dollars(spent.reserved.amount_usd):'')+'.','officeWorker'))
  for(const item of spent.limits){
   const line=typed('div','','officeLimit'),track=typed('div','','officeBar'),part=typed('i','',item.used_percent>=100?'stuck':item.used_percent>=item.warn_percent?'open':'running')
   part.style.width=Math.min(item.used_percent,100)+'%';track.append(part)
   const who=item.scope==='mission'?'Whole mission':item.scope==='agent'?names.get(item.subject)||'Agent':(subjects[item.scope].find(([id])=>id===item.subject)||[])[1]||item.scope+' '+item.subject.slice(0,12)
   line.append(typed('p',[who,...measures.filter(([most])=>item[most]!==null).map(([most,used,,show,unit])=>show(item[used])+' of '+show(item[most])+' '+unit),item.used_percent+'%',item.unknown_attempts&&item.unknown_attempts+' attempts of unknown use'].filter(Boolean).join(' · ')),track,action('Remove limit for '+who,async()=>{await request('/usage/limits','PUT',{scope:item.scope,subject:item.subject||null});await navigate('Usage and Costs','costs')}))
   bounds.append(line)
  }
  const scope=field(bounds,'Limit for',{type:'select',options:Object.entries(scopes)}),subject=field(bounds,'Which one',{type:'select'})
  const pick=()=>{subject.replaceChildren(...subjects[scope.value].map(([id,name])=>new Option(name,id)));subject.parentElement.hidden=scope.value==='mission'}
  scope.onchange=pick;pick()
  const wanted=measures.map(([most,,label])=>[most,field(bounds,label,{type:'number'})])
  wanted[1][1].step='0.01'
  const warn=field(bounds,'Warn at percent',{type:'number',value:80})
  bounds.append(action('Save limit',async()=>{
   if(!wanted.some(([,input])=>input.value))throw Error('Enter at least one number.')
   if(scope.value!=='mission'&&!subject.value)throw Error('Choose what the limit is for.')
   await request('/usage/limits','PUT',{scope:scope.value,subject:scope.value==='mission'?null:subject.value,warn_percent:warn.valueAsNumber,...Object.fromEntries(wanted.map(([most,input])=>[most,input.value?(most==='amount_usd'?input.value:input.valueAsNumber):null]))})
   await navigate('Usage and Costs','costs')
  },true))
  panel.append(bounds)
  const rules=card('Work of unknown cost'),choices=[['allow','Allow it'],['approve','Ask a person first'],['refuse','Do not allow it']]
  rules.append(typed('p','Some agents cannot say what their work costs. This rule decides what happens before they start.','officeMuted'))
  const about=field(rules,'Rule for',{type:'select',options:[['','The whole sandbox'],...agents.map(agent=>[agent.id,agent.name])]}),rule=field(rules,'What happens',{type:'select',options:choices})
  const show=()=>{rule.replaceChildren(...[...(about.value?[['','Same as the sandbox']]:[]),...choices].map(([id,name])=>new Option(name,id)));rule.value=spent.unknown_cost[about.value||'sandbox']||(about.value?'':'allow')}
  about.onchange=show;show()
  rules.append(action('Save rule',async()=>{await request('/usage/policy','PUT',{agent:about.value||null,unknown_cost:rule.value||null});await navigate('Usage and Costs','costs')},true))
  panel.append(rules)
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
   key=crypto.randomUUID();await navigate('Usage and Costs','costs')
  }))
  panel.append(bills)
 }
 async function usage(view,selection){
  if(!manageMission){panel.append(empty('A coordinator can see usage and costs.'));return}
  const names={charts:'Charts',costs:'Costs and limits',attempts:'Every attempt'},tab=names[selection]?selection:'charts'
  panel.append(tabs(Object.values(names),names[tab],name=>navigate('Usage and Costs',Object.keys(names).find(key=>names[key]===name))))
  await {charts,costs,attempts}[tab](view)
 }
 // The history of reservations: what was held, what was used, and what stayed unknown.
 async function attempts(view){
  const body=typed('div','','officeColumn'),filter=field(panel,'Show',{type:'select',options:[['','All attempts'],['held','In progress'],['settled','Usage known'],['unknown','Usage unknown'],['released','Nothing used']]})
  panel.append(body);filter.onchange=()=>refresh().catch(report)
  const dollars=value=>value===null?'':value>0&&value<0.01?'less than $0.01':'$'+Number(value).toFixed(4),agents=new Map((await request('/agents')).map(agent=>[agent.id,agent.name])),states={held:'In progress',settled:'Known',unknown:'Unknown',released:'Nothing used'}
  if(!current(view))return
  await source(view,()=>request('/usage/attempts?limit=200'+(filter.value?'&state='+filter.value:'')),items=>swap(body,[items.length?table(['Started','Task','Agent','Provider','Reserved','Used','Cost','Source','State'],
   items.map(item=>[time(item.started),item.task||'',agents.get(item.agent)||'Removed agent',[item.provider,item.model].filter(Boolean).join(' · '),number(item.reserved_tokens)+' tokens'+(item.reserved_usd!==null?', '+dollars(item.reserved_usd):''),number(item.used_tokens)+' tokens',item.amount_usd===null?'Unknown':dollars(item.amount_usd),item.basis,states[item.state]||item.state])):empty('No attempts.')]))
 }
 const looks={available:'available',busy:'running',online:'',disconnected:'superseded',blocked:'proposed',revoked:'rejected'}
 // Four columns, because a claim, a proof, a permission and "works now" are different facts.
 async function capabilities(view){
  const body=typed('div','','officeColumn')
  panel.append(typed('p','What an agent says is a claim. Verified means that CostraMesh or a person saw it work. Allowed is what the owner permits. Works now is what all of them together make possible at this moment.','officeMuted'),body)
  await source(view,()=>request('/agent-contracts'),agents=>swap(body,agents.length?agents.map(agent=>{
   const node=typed('article','','officeCard'),head=row(),caps=agent.capabilities,all=[...new Set([...caps.declared,...caps.verified,...caps.granted,...caps.available])].sort(),mark=(list,name)=>{const cell=typed('span',list.includes(name)?'✓':'–',list.includes(name)?'officeYes':'officeMuted');cell.setAttribute('aria-label',list.includes(name)?'yes':'no');return cell}
   head.append(typed('h3',agent.identity.name),badge(state(agent.availability.state),looks[agent.availability.state]));node.append(head,typed('p',agent.availability.reason,'officeMuted'),
    facts([['Runs on',[runtimeName(agent.runtime.id),agent.runtime.version,agent.runtime.model].filter(Boolean).join(' · ')],['Protocol',agent.runtime.protocol.name],['Recent health',state(agent.health.state)+(agent.health.faults?', '+agent.health.faults+' of the last '+agent.health.attempts_looked_at+' tries were lost':'')],
     ['Takes',agent.formats.inputs.join(', ')],['Returns',agent.formats.outputs.join(', ')],['When cancelled',agent.cancellation.how],['Reports',[agent.usage_reporting.tokens&&'tokens',agent.usage_reporting.cost&&agent.usage_reporting.cost+' cost'].filter(Boolean).join(' and ')||'Nothing about its usage'],['Isolation',agent.isolation.now==='container'?'In a container':state(agent.isolation.now)]]))
   const more=typed('details');more.open=expanded.has('caps:'+agent.identity.agent);more.addEventListener('toggle',()=>{if(more.isConnected){if(more.open)expanded.add('caps:'+agent.identity.agent);else expanded.delete('caps:'+agent.identity.agent)}})
   more.append(typed('summary',all.length+' capabilities, '+caps.verified.length+' verified, '+caps.available.length+' work now'),all.length?table(['Capability','Claimed','Verified','Allowed','Works now'],all.map(name=>[name,mark(caps.declared,name),mark(caps.verified,name),mark(caps.granted,name),mark(caps.available,name)])):empty('Nothing is declared.'))
   node.append(more,action('Open '+agent.identity.name,()=>navigate('Agents',agent.identity.agent)));return node
  }):[empty('No shared agents.')]))
 }
 async function permissions(view){
  const rights=typed('div','','officeColumn'),keys=typed('div','','officeColumn'),events=typed('div','','officeColumn')
  panel.append(typed('p','The server checks every permission. Nothing that an agent reads or writes can change them. A change here counts from the next step of the agent.','officeMuted'),rights,typed('h3','Tools and connections'),keys)
  const [agents,registry,links]=await Promise.all([request('/agents'),request('/tools/registry'),manageMission?request('/gateway'):[]])
  if(!current(view))return
  rights.append(typed('h3','What agents may do'))
  if(!agents.length)rights.append(empty('No agents.'))
  for(const agent of agents){
   const box=typed('details','','officeCard'),mine=agent.owner===nameTag,held=agent.permissions
   box.append(typed('summary',agent.name+' · '+(held?held.length+' of '+Object.keys(ui.permissionNames).length+' permissions':'belongs to '+agent.owner)))
   if(!held)box.append(typed('p','Only its owner sees and changes its permissions.','officeMuted'))
   else{
    const native=agent.provider!=='external',boxes=Object.entries(ui.permissionNames).filter(([id])=>native||held.includes(id)||!['task.plan','conversation.reply'].includes(id)).map(([id,label])=>{const input=field(box,label,{type:'checkbox',value:held.includes(id)});input.disabled=!mine;return [id,input]})
    if(mine)box.append(action('Save permissions of '+agent.name,async()=>{
     // The form sends the whole profile back, so it is read again just before.
     const now=(await request('/agents')).find(item=>item.id===agent.id),skip=['id','owner','status','runtime','paused','worker','credential_configured']
     await request('/agents/'+agent.id,'PUT',{...Object.fromEntries(Object.entries(now).filter(([key])=>!skip.includes(key))),permissions:boxes.filter(([,input])=>input.checked).map(([id])=>id)})
     await navigate('Permissions')
    },true))
   }
   rights.append(box)
  }
  const lines=agents.map(agent=>{
   const granted=registry.tools.filter(tool=>tool.grants.some(grant=>grant.agent===agent.id&&grant.version===tool.version)),live=(links.find(item=>item.agent===agent.id)?.credentials||[]).filter(item=>item.active)
   return [action(agent.name,()=>navigate('Agents',agent.id)),granted.map(tool=>tool.id+(tool.requires_approval?' (asks first)':'')).join(', ')||'None',live.map(item=>item.label+(item.share==='task'?', sees only its task':'')+', until '+time(item.expires)).join('; ')||(agent.runtime==='native'?'Runs inside CostraMesh':'No key')]
  })
  keys.append(lines.length?table(['Agent','Granted tools','Worker keys'],lines):empty('No agents.'),action('Change tool access',()=>navigate('Integrations')))
  const people=row();panel.append(typed('h3','People'),people)
  if(!$('membershipReview').hidden)people.append(action('Review membership',()=>ui.legacy('membershipReview')))
  if(owner)people.append(action('Manage access and keys',()=>ui.legacy('manageKeys')))
  if(!people.children.length)people.append(typed('p','The owner of the sandbox decides who may enter.','officeMuted'))
  if(!manageMission)return
  const only=field(panel,'Only refused attempts',{type:'checkbox'});let oldest=0
  panel.insertBefore(typed('h3','Security records'),only.parentElement);panel.append(events)
  const more=action('Show older records',()=>load(true));panel.append(more)
  const words=kind=>state(kind.replaceAll('.',' '))
  let shown=[]
  async function load(older=false){
   const found=await request('/security/events?limit=50&refused='+only.checked+(older?'&before='+oldest:''))
   if(!current(view))return
   shown=older?[...shown,...found]:found;oldest=shown.at(-1)?.id||0;more.hidden=found.length<50
   events.replaceChildren(shown.length?table(['When','What','Who','About'],shown.map(item=>[time(item.at),item.refused?badge(words(item.kind),'failed'):words(item.kind),item.actor,item.subject])):empty('Nothing was refused.'))
  }
  only.onchange=()=>load().catch(report);await load()
 }
 return {usage,capabilities,permissions,integrations}
}
