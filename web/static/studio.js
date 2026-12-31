(()=>{
 const desk=$('studio'),panel=$('studioPanel'),error=$('studioError')
 let generation=0
 async function request(path,method='GET',data){
  const res=await api('/studio/'+path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
  return res.json()
 }
 function action(label,fn){
  return button(label,async e=>{
   const el=e.currentTarget
   if(el.parentElement===nav)for(const tab of nav.children)tab.setAttribute('aria-pressed',String(tab===el))
   el.disabled=true
   error.textContent=''
   try{await fn()}catch(err){if(el.isConnected)error.textContent=err.message}
   finally{el.disabled=false}
  })
 }
 function field(title,kind='input'){
  const el=element(kind,'')
  el.placeholder=title
  el.setAttribute('aria-label',title)
  return el
 }
 function start(title){
  generation++
  panel.replaceChildren(element('h3',title))
  error.textContent=''
  return generation
 }
 async function directory(){
  const ticket=start('Find a teammate')
  const search=field('Name or skill'),list=element('div','')
  async function load(){
   const people=await request('profiles?q='+encodeURIComponent(search.value))
   if(ticket!==generation)return
   list.replaceChildren()
   if(!people.length)list.append(element('p','No matching profiles. Members choose whether to appear.'))
   for(const p of people){
    const row=element('article','')
    row.append(element('strong',p.name),element('div',p.description),element('small',p.skills.join(' · ')))
    if(p.mine)row.append(action('Export skills',()=>{
     const link=element('a','')
     const card={name:p.name,description:p.description,skills:p.skills.map(name=>({name}))}
     link.href=URL.createObjectURL(new Blob([JSON.stringify(card,null,2)],{type:'application/json'}))
     link.download=p.name+'-skills.json'
     link.click()
     setTimeout(()=>URL.revokeObjectURL(link.href),1000)
    }),action('Remove profile',async()=>{await request('profiles','DELETE');await load()}))
    else row.append(action('Copy name',()=>navigator.clipboard.writeText(p.name)))
    list.append(row)
   }
  }
  const desc=field('What can you help with?'),skills=field('Skills, separated by commas'),raw=field('Paste A2A or OASF JSON here','textarea')
  const consent=element('input',''),label=element('label',' List my profile in this room')
  consent.type='checkbox'
  label.prepend(consent)
  panel.append(search,action('Search',load),list,element('h3','Your profile'),raw,action('Preview import',()=>{
   const card=JSON.parse(raw.value)
   if(!Array.isArray(card.skills))throw Error('Expected skills with names.')
   desc.value=card.description||''
   skills.value=card.skills.map(s=>s.name||s.id).join(', ')
   consent.checked=false
  }),desc,skills,label,action('Publish profile',async()=>{
   if(!consent.checked)throw Error('Confirm sharing first.')
   await request('profiles','PUT',{description:desc.value,skills:skills.value.split(','),consent:true})
   consent.checked=false
   search.value=''
   await load()
  }))
  if(!$('manageKeys').hidden)panel.append(button('Invite a new member',()=>{desk.close();$('manageKeys').click()}))
  await load()
 }
 async function registry(){
  const ticket=start('Agents')
  async function agentRequest(path,method='GET',data){
   return (await api('/agents'+path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})).json()
  }
  const [agents,tools]=await Promise.all([agentRequest(''),(await api('/runtime/tools')).json()])
  if(ticket!==generation)return
  function edit(profile){
   const form=element('section'),name=field('Agent name'),description=field('Description'),provider=field('Provider','select')
   const model=field('Model'),instructions=field('Instructions','textarea'),rules=field('Rules','textarea')
   const capabilities=field('Capabilities, separated by commas'),languages=field('Languages, separated by commas')
   const alternatives=field('Alternative models, higher to lower cost')
   const allowance=field('Agent token allowance');allowance.type='number';allowance.min='0'
   allowance.value=profile?.token_budget??30000
   const output=field('Maximum tokens per model reply')
   output.type='number';output.min='1';output.max='4096'
   output.value=profile?.max_output_tokens??512
   const toolSettings=element('fieldset')
   toolSettings.append(element('legend','Runtime tools'))
   const toolRows=tools.map(tool=>{
    const allowed=element('input'),review=element('input')
    allowed.type=review.type='checkbox'
    allowed.checked=profile?.runtime_tools?.includes(tool.id)??true
    review.checked=profile?.review_tools?.includes(tool.id)??false
    review.disabled=!allowed.checked
    allowed.onchange=()=>{
     review.disabled=!allowed.checked
     if(review.disabled)review.checked=false
    }
    const label=element('label',' '+tool.description),gate=element('label',' Require approval')
    label.prepend(allowed);gate.prepend(review);toolSettings.append(label,gate)
    return {id:tool.id,allowed,review}
   })
   alternatives.value=profile?.alternative_models?.join(', ')||''
   const permissions=element('fieldset')
   permissions.append(element('legend','Agent permissions'))
   for(const permission of ['conversation.reply','knowledge.read','knowledge.publish','task.execute','task.plan','agent.message','task.delegate','task.review','memory.recall','memory.keep','memory.verify']){
    const label=element('label',' '+permission),box=element('input')
    box.type='checkbox';box.value=permission;box.checked=profile?.permissions.includes(permission)||false
    label.prepend(box);permissions.append(label)
   }
   const shared=element('input'),label=element('label',' Share this profile with the sandbox')
   const split=value=>value.split(',').map(tag=>tag.trim()).filter(Boolean)
   provider.append(...['deterministic','external','openai','anthropic','ollama'].map(value=>new Option(value,value)))
   name.value=profile?.name||'';description.value=profile?.description||''
   provider.value=profile?.provider||'deterministic';model.value=profile?.model||''
   instructions.value=profile?.instructions||'';rules.value=profile?.rules||''
   capabilities.value=profile?.capabilities.join(', ')||'';languages.value=profile?.languages.join(', ')||''
   shared.type='checkbox';shared.checked=!!profile?.shared;label.prepend(shared)
   form.append(name,description,provider,model,alternatives,allowance,output,instructions,instructionImport(instructions),rules,capabilities,languages,label,permissions,toolSettings,action(profile?'Save profile':'Register agent',async()=>{
    const save=agentRequest(profile?'/'+profile.id:'',profile?'PUT':'POST',{
     name:name.value,description:description.value,provider:provider.value,model:model.value,
     instructions:instructions.value,rules:rules.value,capabilities:split(capabilities.value),
     languages:split(languages.value),alternative_models:split(alternatives.value),shared:shared.checked,
     permissions:[...permissions.querySelectorAll('input:checked')].map(box=>box.value),token_budget:allowance.valueAsNumber,
     max_output_tokens:output.valueAsNumber,
     runtime_tools:toolRows.filter(tool=>tool.allowed.checked).map(tool=>tool.id),
     review_tools:toolRows.filter(tool=>tool.review.checked).map(tool=>tool.id),
     ...(profile?{revision:profile.revision,tool:profile.tool||'',memory_budget:profile.memory_budget??4000,model_languages:profile.model_languages||{},
      model_specs:Object.fromEntries(Object.entries(profile.model_specs||{}).filter(([id])=>[model.value,...split(alternatives.value)].includes(id)))}:{})
    })
    try{await save}catch(error){
     if(!error.message.startsWith('Reload the agent'))throw error
     throw Error('Someone else saved this agent meanwhile. Nothing was overwritten, and your text is still here: copy what you want to keep, then open Agents again.')
    }
    await refresh()
   }))
   return form
  }
  for(const profile of agents){
   const row=element('article')
   const available=element('small',profile.status)
   available.dataset.agentStatus=profile.id
   row.append(element('strong',profile.name),element('small',profile.owner),available,element('div',profile.description))
   if(profile.owner===nameTag){
    const settings=element('details')
    settings.append(element('summary','Edit agent'),edit(profile))
    row.append(settings)
    if(['openai','anthropic'].includes(profile.provider)){
     const key=field('Provider key')
     key.type='password';key.autocomplete='off'
     row.append(key,action('Save provider key',async()=>{
      await api('/agents/'+profile.id+'/credential',{method:'PUT',headers:{'X-Provider-Key':key.value}})
      key.value='';await refresh()
     }))
     if(profile.credential_configured)row.append(action('Remove provider key',async()=>{
      await api('/agents/'+profile.id+'/credential',{method:'DELETE'});await refresh()
     }))
    }
   }
   panel.append(row)
  }
  async function refresh(){if(ticket===generation)await registry()}
  panel.append(element('h3','Register an agent'),edit(),action('Refresh agents',refresh))
 }
 async function workspaceRequest(path,method='GET',data){
  return (await api(path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})).json()
 }
 async function conversations(){
  const ticket=start('Conversations')
  const [threads,agents]=await Promise.all([workspaceRequest('/conversations'),workspaceRequest('/agents')])
  if(ticket!==generation)return
  const picker=field('Conversation','select'),feed=element('div'),text=field('Message','textarea')
  const title=field('Conversation title'),visibility=field('Visibility','select'),peers=field('Participants','select')
  const replying=field('Replying agent','select'),language=field('Reply language tag')
  for(const agent of agents.filter(agent=>agent.owner===nameTag&&agent.permissions.includes('conversation.reply')&&agent.provider!=='external')){
   replying.add(new Option(agent.name,agent.id))
  }
  visibility.append(new Option('Private','private'),new Option('Sandbox','sandbox'))
  peers.multiple=true
  for(const agent of agents)peers.add(new Option(agent.name,agent.id))
  for(const thread of threads)picker.add(new Option(thread.title+' · '+thread.visibility,thread.id))
  let after=0,turn=0
  async function load(){
   const cid=picker.value,request=++turn
   if(!cid)return
   const rows=await workspaceRequest('/conversations/'+cid+'/messages?after='+after)
   if(ticket!==generation||request!==turn)return
   for(const message of rows){
    after=message.cursor
    const row=element('article')
    row.append(element('strong',message.author),element('small',message.kind),element('div',message.text))
    feed.append(row)
   }
  }
  picker.onchange=()=>{after=0;feed.replaceChildren();load().catch(err=>error.textContent=err.message)}
  panel.append(picker,action('Read messages',load),feed,text,action('Send',async()=>{
   if(!picker.value)throw Error('Open a conversation first.')
   await workspaceRequest('/conversations/'+picker.value+'/messages','POST',{key:crypto.randomUUID(),text:text.value})
   text.value='';await load()
  }),replying,language,action('Request agent reply',async()=>{
   if(!picker.value||!replying.value)throw Error('Choose a conversation and an attached agent.')
   const agent=agents.find(item=>item.id===replying.value)
   if(agent.provider!=='deterministic'&&!confirm('Send recent conversation context to '+agent.provider+'? Hosted calls may incur charges.'))return
   const run=await workspaceRequest('/conversations/'+picker.value+'/reply','POST',{
    key:crypto.randomUUID(),agent:agent.id,allow_external:agent.provider!=='deterministic',output_language:language.value.trim()||null
   })
   let state=run.state,why=''
   for(let check=0;check<90&&['queued','running'].includes(state)&&ticket===generation;check++){
    await new Promise(resolve=>setTimeout(resolve,750))
    if(ticket!==generation)return
    const runs=await workspaceRequest('/conversations/'+picker.value+'/runs')
    const found=runs.find(item=>item.id===run.id)
    state=found?.state||state;why=found?.receipt?.reason||''
   }
   if(state!=='completed'&&state!=='incomplete')throw Error('Reply '+state+'. Use Read messages to check again.')
   await load()
   if(state==='incomplete')throw Error(why||'The reply is incomplete.')
  }),element('h3','Open conversation'),title,visibility,peers,action('Create conversation',async()=>{
   await workspaceRequest('/conversations','POST',{title:title.value,visibility:visibility.value,agents:[...peers.selectedOptions].map(option=>option.value)})
   if(ticket===generation)await conversations()
  }))
  await load()
 }
 async function findings(){
  const ticket=start('Knowledge')
  const query=field('Search shared and private knowledge'),list=element('div'),title=field('Title'),text=field('Finding','textarea')
  const visibility=field('Visibility','select'),kind=field('Classification','select')
  visibility.append(new Option('Private','private'),new Option('Sandbox','sandbox'))
  for(const value of ['finding','verified','assumption','question','decision'])kind.add(new Option(value,value))
  async function load(){
   const rows=await workspaceRequest('/knowledge?q='+encodeURIComponent(query.value))
   if(ticket!==generation)return
   list.replaceChildren()
   for(const entry of rows){
    const row=element('article')
    row.append(element('strong',entry.title),element('small',entry.kind+' · '+entry.visibility+' · '+entry.owner),element('div',entry.content))
    list.append(row)
   }
  }
  panel.append(query,action('Search',load),list,element('h3','Publish knowledge'),title,text,kind,visibility,action('Save entry',async()=>{
   await workspaceRequest('/knowledge','POST',{title:title.value,content:text.value,kind:kind.value,visibility:visibility.value})
   title.value=text.value=query.value='';await load()
  }))
  await load()
 }
 async function traces(){
  const ticket=start('Trace a result')
  const jobs=await (await api('/missions')).json()
  if(generation!==ticket)return
  const picker=field('Result','select'),summary=element('div',''),view=element('div','')
  for(const t of currentTasks)picker.add(new Option('Task · '+t.title,t.id))
  for(const m of jobs)picker.add(new Option('Mission · '+m.id.slice(0,8),'m/'+m.id))
  if(!picker.length){panel.append(element('p','Create a task or mission first.'));return}
  let version=0
  async function replay(){
   const turn=++version,id=picker.value
   summary.replaceChildren()
   view.replaceChildren()
   const events=[]
   let metrics=''
   if(id.startsWith('m/')){
    const m=await (await api('/missions/'+id.slice(2))).json()
    for(const e of m.events)events.push({...e,action:e.kind})
    metrics=m.status+' · '+m.usage.calls+' metered calls · '+m.usage.used+' units used · '+m.usage.held+' held'
   }else{
    let cursor=0
    while(ticket===generation&&turn===version){
     const e=await (await api('/wait/task?seconds=0&after='+cursor+'&task_id='+id)).json()
     if(!e)break
     cursor=e.cursor
     events.push({...e,revision:e.task.revision})
    }
    const state=await (await api('/coding')).json()
    for(const h of state.history.filter(h=>h.task===id&&h.applied)){
     events.push({actor:h.reviewer,at:h.merged,action:'Applied '+h.actor+' · '+h.path,patch:h.id})
    }
    events.sort((a,b)=>Date.parse(a.at)-Date.parse(b.at))
    metrics=events.filter(e=>e.action==='revise').length+' revisions requested · External costs unreported'
   }
   if(ticket!==generation||turn!==version)return
   if(!events.length){summary.textContent='No recorded events.';return}
   const slider=field('Event','input'),list=element('div','')
   slider.type='range'
   slider.min='1'
   slider.max=slider.value=String(events.length)
   slider.value=slider.max
   summary.append(element('p',new Set(events.map(e=>e.actor)).size+' participants · '+events.length+' events · '+metrics))
   slider.oninput=()=>{
    list.replaceChildren()
    for(const e of events.slice(0,Number(slider.value)).reverse()){
     const row=element('article','')
     row.append(element('strong',e.actor+' · '+e.action),element('small',new Date(e.at).toLocaleString()+(e.revision?' · r'+e.revision:'')))
     if(e.task)row.append(element('div',e.task.status+' · '+(e.task.result||e.task.partial||e.task.note||'')))
     if(e.patch)row.append(action('Inspect patch',async()=>{
      const change=await (await api('/coding/changes/'+e.patch)).json()
      row.append(element('pre',change.diff))
     }))
     list.append(row)
    }
   }
   view.append(slider,list)
   slider.oninput()
  }
  panel.append(picker,action('Replay',replay),summary,view)
  picker.onchange=()=>{version++;summary.replaceChildren();view.replaceChildren()}
  await replay()
 }
 const secrets=new Map()
 const hex=bytes=>Array.from(new Uint8Array(bytes),n=>n.toString(16).padStart(2,'0')).join('')
 const bytes=s=>new Uint8Array(s.match(/../g).map(pair=>parseInt(pair,16)))
 async function topics(){
  const ticket=start('Private topics')
  const rows=await request('circles')
  if(ticket!==generation)return
  panel.append(element('p','Preview for synthetic data. Names, topics, times and sizes are visible to the server. Share each new key privately outside CostraMesh. Closing Team tools clears your keys.'))
  for(const g of rows){
   const path='circles/'+g.id
   const row=element('article',''),key=field('Topic key'),message=field('Private message','textarea')
   const feed=element('div',''),encoder=new TextEncoder()
   key.type='password'
   key.autocomplete='off'
   key.value=secrets.get(g.id)||''
   let after=0
   key.oninput=()=>{after=0;feed.replaceChildren();secrets.delete(g.id)}
   function params(sender,iv){
    return {name:'AES-GCM',iv,additionalData:encoder.encode(JSON.stringify(['CostraMesh/topics/1',signingScope,g.id,g.topic,g.members,sender]))}
   }
   async function loadKey(){
    if(!new RegExp('^'+g.id+'[.][0-9a-f]{64}$').test(key.value))throw Error('Use the key for this topic.')
    return crypto.subtle.importKey('raw',bytes(key.value.split('.')[1]),'AES-GCM',false,['encrypt','decrypt'])
   }
   async function read(){
    const supplied=key.value,secret=await loadKey(),cursor=after
    const entries=await request(path+'?after='+cursor)
    for(const entry of entries){
     if(entry.cursor<=after)continue
     let raw
     try{raw=await crypto.subtle.decrypt(params(entry.sender,bytes(entry.nonce)),secret,bytes(entry.ciphertext))}
     catch{raw=null}
     if(supplied!==key.value||ticket!==generation)return
     if(entry.cursor<=after)continue
     feed.append(element('div',raw?entry.sender+' · '+new TextDecoder().decode(raw):'Cannot verify message. Check the topic key.'))
     after=entry.cursor
    }
    if(ticket===generation&&supplied===key.value)secrets.set(g.id,supplied)
   }
   row.append(element('strong',g.topic),element('small',g.members.join(', ')+' · Expires '+new Date(g.expires).toLocaleString()),key,
    action('Copy topic key',async()=>{await loadKey();await navigator.clipboard.writeText(key.value)}),
    action('Read next 100',read),feed,message,action('Send encrypted',async()=>{
     const raw=encoder.encode(message.value)
     if(!raw.length||raw.length>4096)throw Error('Enter 1–4096 bytes.')
     const iv=crypto.getRandomValues(new Uint8Array(12))
     const data=await crypto.subtle.encrypt(params(nameTag,iv),await loadKey(),raw)
     if(ticket!==generation)return
     await request(path,'POST',{nonce:hex(iv),ciphertext:hex(data)})
     message.value=''
     await read()
    }))
   if(g.owner===nameTag)row.append(action('Retire topic',async()=>{
    if(!confirm('Delete this topic and its stored messages for all members?'))return
    await request(path,'DELETE')
    secrets.delete(g.id)
    if(ticket===generation)await topics()
   }))
   panel.append(row)
  }
  const name=field('Topic name'),people=field('Other member names, separated by commas')
  panel.append(element('h3','New group'),name,people,action('Create private topic',async()=>{
   const key=hex(crypto.getRandomValues(new Uint8Array(32)))
   const g=await request('circles','POST',{topic:name.value,members:people.value.split(',').map(s=>s.trim())})
   if(ticket!==generation)return
   secrets.set(g.id,g.id+'.'+key)
   await topics()
  }))
 }
 function benchmark(){
  const ticket=start('Routing lab')
  const route=field('Route','select'),budget=field('Work unit limit'),output=element('div','')
  for(const name of ['direct','single','team','adaptive'])route.add(new Option(name,name))
  budget.type='number'
  budget.min='0'
  budget.max='100'
  budget.value='40'
  panel.append(element('p','Eight inventory queries · No model calls. Unit costs are simulated. Direct lookup costs 1, single-store sums cost 2 and a two-store team costs 4.'),route,element('label','Work units per run'),budget)
  function option(title){
   const label=element('label',' '+title),box=element('input','')
   box.type='checkbox'
   label.prepend(box)
   panel.append(label)
   return box
  }
  const cache=option('Reuse identical answers within each run'),escalate=option('Allow more expensive retries within budget')
  async function run(compare){
   const rows=await request('evaluate?all_routes='+compare,'POST',{route:route.value,budget:budget.valueAsNumber,cache:cache.checked,escalate:escalate.checked})
   if(ticket!==generation)return
   output.replaceChildren()
   for(const r of rows){
    const row=element('article',''),detail=element('details','')
    detail.append(element('summary','Inspect decisions'))
    for(const c of r.cases)detail.append(element('div',c.query+' · '+(c.attempts.join(' → ')||(c.ok?'cached':'skipped'))+' · '+c.status+' · '+c.cost+' units'))
    row.append(element('strong',r.route+' · '+r.accepted+'/'+r.cases.length+' accepted'),element('div',r.units+' units · '+(r.per_accepted?.toFixed(2)??'—')+' per accepted result'),element('small',r.failures+' failed · '+r.retries+' retries · '+r.hits+' cache hits · '+r.microseconds.toFixed(1)+' µs'),detail)
    output.append(row)
   }
  }
  panel.append(action('Run selected',()=>run(false)),action('Compare all',()=>run(true)),output)
 }
 window.setInterval(async()=>{
  const statuses=panel.querySelectorAll('[data-agent-status]')
  if(!desk.open||!statuses.length)return
  try{
   const profiles=await workspaceRequest('/agents')
   const current=new Map(profiles.map(profile=>[profile.id,profile.status]))
   for(const node of statuses)if(node.isConnected&&current.has(node.dataset.agentStatus))node.textContent=current.get(node.dataset.agentStatus)
  }catch{/* The next refresh can retry after reconnect. */}
 },3000)
 const nav=$('studioNav')
 nav.append(action('Directory',directory),action('Agents',registry),action('Conversations',conversations),action('Knowledge',findings),action('Timeline',traces),action('Private topics',topics),action('Routing lab',benchmark))
 $('openStudio').onclick=()=>{desk.showModal();nav.firstChild.click()}
 $('exitStudio').onclick=()=>desk.close()
 desk.onclose=()=>{secrets.clear();generation++;panel.replaceChildren();error.textContent=''}
})()
