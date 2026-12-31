// The shared memory of a sandbox: find a record, see where it comes from, decide about it.
const officeMemory=ui=>{
 const {typed,row,list,empty,action,field,request,source,navigate,time,download,panel,current,may}=ui
 const kinds={fact:'Fact',discovery:'Discovery',decision:'Decision',procedure:'Procedure',lesson:'Lesson learned',outcome:'Task outcome',issue:'Known issue',preference:'Preference',reference:'Reference',warning:'Warning'}
 const states={proposed:'Waits for a person',unverified:'Unverified',verified:'Verified',rejected:'Rejected',superseded:'Superseded',expired:'Expired',erased:'Erased'}
 const certainty={observed:'Observed',inferred:'Inferred',assumed:'Assumed'}
 const steering=['decision','procedure','preference'],open=['proposed','unverified','verified']
 const relations={corrects:'Corrects',supersedes:'Replaces',adds:'Adds to'}
 const badge=item=>typed('span',(item.state==='verified'?'✓ ':'')+states[item.state],'officeBadge state-'+item.state)
 const options=names=>Object.entries(names)
 function facts(pairs){
  const node=typed('dl','','officeFacts')
  for(const [name,value] of pairs)if(value){
   const text=typed('dd');text.append(value);node.append(typed('dt',name),text)
  }
  return node
 }
 // Evidence is somebody else's text. Only http links become links.
 function proof(item,show){
  if(item.kind==='url'&&/^https?:\/\//.test(item.id)){
   const link=typed('a',item.id);link.href=item.id;link.target='_blank';link.rel='noopener noreferrer';return link
  }
  if(item.kind==='memory')return action('Open the record',()=>show(item.id))
  if(item.kind==='run')return action('Open the run',()=>navigate('Tasks',{run:item.id}))
  if(item.kind==='task')return action('Task '+item.id,()=>navigate('Tasks',{task:item.id}))
  if(item.kind==='file')return typed('span','File '+item.id+(item.version?', version '+item.version:'')+(item.sha256?' · '+item.sha256.slice(0,12):''))
  return typed('span',item.kind+' '+item.id)
 }
 function proofs(items,show){
  const node=typed('div','','officeRow');node.append(...items.map(item=>proof(item,show)));return node
 }
 function contribution(parent,label,done,target){
  const form=typed('details','','officeCard');form.append(typed('summary',label))
  const relation=target&&field(form,'What it does',{type:'select',options:options(relations)})
  const category=field(form,'Kind',{type:'select',options:options(kinds).filter(([id])=>id!=='outcome'),value:target?.category})
  const title=field(form,'Title'),content=field(form,'What everybody here should know',{type:'textarea'})
  title.maxLength=160;content.maxLength=4000
  const link=field(form,'Link to the evidence (optional)')
  const how=field(form,'How you checked it (empty when you did not)')
  const hidden=field(form,'Only people may see it',{type:'checkbox'})
  form.append(action('Add to shared memory',async()=>{
   if(!title.value.trim()||!content.value.trim())throw Error('Write a title and what is known.')
   const made=await request('/shared-memory','POST',{category:category.value,title:title.value,content:content.value,verified:how.value,visibility:hidden.checked?'people':'sandbox',
    evidence:link.value.trim()?[{kind:'url',id:link.value.trim()}]:[],...(target?{relation:relation.value,target:target.id}:{})})
   for(const input of [title,content,link,how])input.value=''
   form.open=false;await done(made.id)
  },true));parent.append(form)
 }
 function decisions(item,done){
  const node=typed('div','','officeCard'),form=typed('div')
  node.append(typed('h4','Decide'))
  const basis=field(form,'Reason or evidence')
  const send=state=>async()=>{
   if(!basis.value.trim())throw Error(state==='verified'?'Say how you know it.':'Give a short reason.')
   await request('/shared-memory/'+item.id+'/decisions','POST',{seen:item.decided,state,basis:basis.value});await done(item.id)
  }
  const buttons=row()
  if(item.state!=='verified')buttons.append(action(steering.includes(item.category)?'Agree, agents may follow it':'It is true',send('verified'),true))
  if(item.state==='proposed'&&!steering.includes(item.category))buttons.append(action('Let agents see it as unverified',send('unverified')))
  buttons.append(action('It is wrong',send('rejected')),action('No longer true',send('expired')))
  form.append(buttons);node.append(form)
  return node
 }
 function erase(item,done){
  const form=typed('details');form.append(typed('summary','Erase the content'))
  form.append(typed('p','For personal data and mistakes that must not stay. The number, the author and the reason remain. Backups and what a model already received do not change.','officeMuted'))
  const reason=field(form,'Reason'),key=field(form,'Owner token',{type:'password'})
  key.autocomplete='off'
  form.append(action('Erase for good',async()=>{
   if(!confirm('Erase the content of '+item.id+'? This cannot be undone.'))return
   try{await api('/shared-memory/'+item.id+'/erase',{method:'POST',headers:{'Content-Type':'application/json','X-Owner':key.value},body:JSON.stringify({reason:reason.value})})}
   finally{key.value=''}
   await done(item.id)
  }));return form
 }
 function policies(){
  const node=typed('details','','officeCard'),body=list()
  node.append(typed('summary','Rules for new records'),typed('p','Decisions, procedures and preferences steer agents, so they always wait for a person.','officeMuted'),body)
  async function load(){
   body.replaceChildren(...(await request('/shared-memory/policy')).filter(item=>!item.fixed).map(item=>{
    const line=typed('div','','officeRow');line.append(typed('strong',kinds[item.category]))
    const start=field(line,'Agents see it',{type:'select',options:[['unverified','At once, as unverified'],['proposed','After a person agreed']],value:item.start})
    const verify=field(line,'Who verifies',{type:'select',options:[['people','People'],['agents','People, and other agents with evidence']],value:item.verify})
    start.onchange=verify.onchange=()=>request('/shared-memory/policy','PUT',{category:item.category,start:start.value,verify:verify.value}).catch(ui.report)
    return line
   }))
  }
  node.addEventListener('toggle',()=>{if(node.open)load().catch(ui.report)})
  return node
 }
 return async function(view,selection){
  const filters=row(),split=typed('div','','officeSplit'),left=typed('div','','officeColumn'),right=typed('section','','officeDetail'),records=list(),status=typed('p','','officeMuted')
  status.setAttribute('role','status');right.setAttribute('aria-label','Selected record');right.tabIndex=-1
  panel.append(typed('p','What this sandbox knows. Agents and people add to it, and nobody can edit or delete a record. A correction is a new record.','officeMuted'))
  const query=field(filters,'Search',{type:'search'}),category=field(filters,'Kind',{type:'select',options:[['','All kinds'],...options(kinds)]})
  const verification=field(filters,'State',{type:'select',options:[['','All states'],['waiting','Needs a decision'],...options(states)]})
  const author=field(filters,'Added by',{type:'select',options:[['','Everybody']]})
  const buttons=row();buttons.append(action('Export',()=>download('/shared-memory/export','shared-memory.json')))
  left.append(status,records);split.append(left,right)
  panel.append(filters,buttons)
  if(canWrite)contribution(panel,'Add a record',id=>show(id))
  if(may.manage)panel.append(policies())
  panel.append(split)
  let chosen='',count=50
  async function load(){
   const waiting=verification.value==='waiting'
   const search=new URLSearchParams({q:query.value,category:category.value,author:author.value,limit:count,...(waiting?{waiting:'true'}:{state:verification.value})})
   const found=await request('/shared-memory?'+search)
   if(!current(view))return
   const selected=author.value
   author.replaceChildren(new Option('Everybody',''),...options(found.authors).map(([id,name])=>new Option(name+' · '+found.counts.author[id],id)))
   author.value=selected
   const total=Object.values(found.counts.state).reduce((sum,value)=>sum+value,0)
   status.textContent=total?[total+' records',(found.counts.state.verified||0)+' verified',found.waiting+' need a decision'].join(' · '):''
   let day=''
   const nodes=[]
   for(const item of found.records){
    const date=new Date(item.created).toLocaleDateString(undefined,{dateStyle:'medium'})
    if(date!==day)nodes.push(typed('h4',day=date,'officeDay'))
    const entry=action('',()=>show(item.id));entry.className='officeItem state-'+item.state
    entry.setAttribute('aria-current',item.id===chosen?'true':'false');entry.dataset.memory=item.id
    const line=row();line.append(typed('strong',item.title),badge(item))
    entry.append(line,typed('small',[item.id,kinds[item.category],item.author_name,item.task,item.relation&&relations[item.relation]+' '+item.target].filter(Boolean).join(' · ')))
    nodes.push(entry)
   }
   if(found.more)nodes.push(action('Show more',async()=>{count=Math.min(200,count+50);await load()}))
   records.replaceChildren(...(nodes.length?nodes:[empty(total?'No record fits these filters.':'Nothing is known yet. Records appear when agents finish tasks, or when you add one.')]))
  }
  async function show(id){
   const item=await request('/shared-memory/'+encodeURIComponent(id))
   if(!current(view))return
   const moved=chosen!==item.id;chosen=item.id
   const head=row();head.append(typed('h3',item.title),badge(item))
   const parts=[head]
   if(!item.intact)parts.push(typed('p','The stored text does not match its integrity hash. Somebody changed it in the database.','officeAlert'))
   if(item.state==='superseded')parts.push(action('Replaced by '+item.by_memory,()=>show(item.by_memory)))
   parts.push(typed('p',item.content||'The content was erased.','officeText'))
   const target=item.target&&action(relations[item.relation]+' '+item.target,()=>show(item.target))
   const run=item.run&&action('Open the run',()=>navigate('Tasks',{run:item.run}))
   parts.push(facts([['Record',item.id],['Kind',kinds[item.category]],['Added by',item.author_name+(item.author_kind==='agent'?' (agent)':'')],['Added',time(item.created)],
    ['Basis',certainty[item.basis]+', '+item.confidence+' confidence'],['Task',item.task],['Mission revision',item.mission&&String(item.mission)],['Run',run],['Relation',target],
    ['Ends',item.expires&&time(item.expires)],['Visible to',item.visibility==='people'?'People only':'People and agents'],['Given to',item.used_by_runs?item.used_by_runs+' runs':'No run yet'],['Integrity',item.hash.slice(0,16)+'…']]))
   if(item.evidence.length)parts.push(typed('h4','Evidence'),proofs(item.evidence,show))
   if(item.related.length){const links=row();links.append(...item.related.map(ref=>action(ref,()=>show(ref))));parts.push(typed('h4','Related'),links)}
   if(item.later.length)parts.push(typed('h4','Later records about it'),...item.later.map(next=>action([next.id,relations[next.relation]||'Refers to it',next.title,states[next.state]].join(' · '),()=>show(next.id))))
   const history=typed('ol','','officeHistory')
   history.append(typed('li','Added by '+item.author_name+' · '+time(item.created)))
   for(const entry of item.history){
    const line=typed('li',[entry.state?states[entry.state]:'Visible to '+(entry.visibility==='people'?'people only':'people and agents'),entry.actor==='policy'?'by the rules':'by '+entry.actor_name,time(entry.created)].join(' · '))
    if(entry.basis)line.append(typed('p',entry.basis,'officeMuted'))
    if(entry.evidence.length)line.append(proofs(entry.evidence,show))
    history.append(line)
   }
   parts.push(typed('h4','History'),history)
   const live=open.includes(item.state)
   const done=async next=>{await load();await show(next)}
   if(may.manage&&live)parts.push(decisions(item,done))
   const more=typed('div');if(canWrite&&live)contribution(more,'Correct it or add to it',done,item)
   if(may.manage&&item.state!=='erased'){
    const other=item.visibility==='people'?'sandbox':'people'
    more.append(action(other==='people'?'Hide it from agents':'Show it to agents',async()=>{await request('/shared-memory/'+item.id+'/decisions','POST',{seen:item.decided,visibility:other});await done(item.id)}),erase(item,done))
   }
   parts.push(more);right.replaceChildren(...parts)
   for(const entry of records.querySelectorAll('[data-memory]'))entry.setAttribute('aria-current',entry.dataset.memory===chosen?'true':'false')
   if(moved)right.focus({preventScroll:innerWidth>900})
  }
  for(const input of [category,verification,author])input.onchange=()=>load().catch(ui.report)
  let typing
  query.oninput=()=>{clearTimeout(typing);typing=setTimeout(()=>load().catch(ui.report),250)}
  if(selection==='waiting')verification.value='waiting'
  right.append(empty('Select a record to see its source, evidence and history.'))
  await source(view,async()=>{await load();return null},()=>{})
  if(selection&&selection!=='waiting')await show(selection)
 }
}
