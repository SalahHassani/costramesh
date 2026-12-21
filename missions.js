// The desk keeps its own revision so a background workspace refresh cannot replace a decision.
{
 const desk=$('desk'),brief=$('brief'),out=$('outcome'),list=$('historyList')
 let key, generation=0
 const run=fn=>async e=>{
  e?.preventDefault()
  const current=++generation
  $('missionError').textContent=''
  try{await fn(current)}catch(error){
   if(current===generation)$('missionError').textContent=error.message
  }
 }
 const post=async(path,data)=>(await api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})).json()
 const box=(parent,cls,text='')=>{
  const node=element('div',text)
  node.className=cls
  parent.append(node)
  return node
 }
 const start=()=>{
  key=crypto.randomUUID()
  list.value=''
  out.hidden=true
  out.replaceChildren()
  brief.hidden=false
 }
 const history=async(current)=>{
  const items=await (await api('/missions')).json()
  if(current!==generation)return
  list.replaceChildren(new Option('New notice',''))
  for(const item of items)list.add(new Option('Notice · '+item.id.slice(0,8)+' · Due '+new Date(item.deadline).toLocaleString(),item.id))
 }
 async function load(id,current){
  if(!id)return start()
  const s=await (await api('/missions/'+id)).json()
  if(current!==generation)return
  list.value=id
  brief.hidden=true
  out.hidden=false
  out.replaceChildren()
  const action=(label,kind,values=()=>({}),cls='')=>{
   const b=button(label,run(async seq=>{
    const data=values()
    await post('/missions/'+id,{action:kind,revision:s.revision,...data})
    await load(id,seq)
   }))
   b.className=cls
   return b
  }
  const header=box(out,'summary')
  const labels={waiting:'Decision needed',review:'Review draft',repair:'Repair needed',accepted:'Verified draft',cancelled:'Cancelled',paused:'Paused',expired:'Expired',failed:'Checks failed',assigned:'Waiting for reader',running:'Reader working',declined:'Reader declined'}
  header.append(element('h2',labels[s.status]),element('small',s.usage.used+' / '+s.limit+' model tokens · '+s.usage.calls+' calls · Private draft · Revision '+s.revision))
  const grid=box(out,'columns'),plan=box(grid,''),main=box(grid,'')
  plan.append(element('h3','WORK PLAN'))
  const names=['Read first row','Read second row','Resolve evidence','Draft notice','Verify result']
  for(const [i,t] of Object.keys(s.plan).sort().entries()){
   const row=box(plan,'card',t+' · '+names[i])
   const status=i<2?s.facts[t]?'Complete':'Assigned':i===2?s.selected?'Resolved':'Waiting':i===3?s.draft?'Staged':'Blocked':s.digest?s.status:'Pending'
   row.append(element('small',status))
  }
  plan.append(element('h3','ACTIVITY'))
  for(const event of s.events)plan.append(element('div',event.revision+' · '+event.kind))
  main.append(element('h3','EVIDENCE'))
  const active=!['accepted','cancelled','failed','expired'].includes(s.status)
  if(s.stale){
   box(main,'fail','A newer source version is available.')
   if(active&&s.status!=='paused')main.append(action('Refresh affected work','refresh',undefined,'primary'))
  }
  const reason=element('input','')
  reason.placeholder='Why did you choose this source?'
  reason.setAttribute('aria-label','Decision reason')
  reason.maxLength=300
  if(s.status==='waiting'&&!s.stale)main.append(reason)
  for(const [i,t] of ['A','B'].entries()){
   const ref=s.refs[i],fact=s.facts[t]
   const row=box(main,'card',t+' · '+ref.name+' · v'+ref.version+' · Row 2')
   if(fact)row.append(element('div',fact.date+' · '+fact.place+' · '+fact.local_time))
   if(s.selected===t)row.append(element('strong','Selected'))
   if(s.status==='waiting'&&!s.stale)row.append(action('Use '+t,'choose',()=>{
    if(!reason.value.trim())throw Error('Add a decision reason first.')
    return {selected:t,reason:reason.value}
   },'primary'))
  }
  if(['assigned','running','declined'].includes(s.status)&&!s.stale){
   box(main,'','Assigned to '+s.request.reader)
   main.append(action('Use local reader','local'))
  }
  if(s.reason)box(main,'',s.reason)
  if(s.draft){
   main.append(element('h3','PRIVATE DRAFT'))
   box(main,'card',s.draft)
   if(s.status==='review'&&!s.stale)main.append(action('Verify draft','verify',undefined,'primary'))
   if(s.status==='repair'&&!s.stale)main.append(action('Repair and verify','repair',undefined,'primary'))
  }
  for(const [name,passed] of Object.entries(s.checks))box(main,passed?'pass':'fail',(passed?'Passed · ':'Failed · ')+name)
  if(s.status==='accepted')for(const [label,receipt] of [['Download notice',false],['Download receipt',true]])main.append(button(label,run(async seq=>{
   const verified=await (await api('/missions/'+id)).json()
   if(seq!==generation||verified.digest!==s.digest)return
   const a=document.createElement('a')
   a.href=URL.createObjectURL(new Blob([receipt?JSON.stringify(verified,null,2):verified.draft],{type:receipt?'application/json':'text/plain'}))
   a.download=receipt?'receipt.json':'notice.txt'
   a.click()
   setTimeout(()=>URL.revokeObjectURL(a.href),1000)
  })))
  if(s.status==='accepted'&&!s.stale&&protectedRoom&&owner)main.append(button('Share with peer',()=>window.openPeerDesk(s)))
  const controls=box(main,'row')
  controls.append(button('Reload',run(seq=>load(id,seq))))
  if(active)controls.append(s.status==='paused'?action('Resume','resume'):action('Pause','pause'),action('Cancel mission','cancel'))
 }
 $('openDesk').onclick=run(async seq=>{
  $('readerField').hidden=!protectedRoom
  desk.showModal()
  start()
  await history(seq)
  const caps=await (await api('/missions/capabilities')).json()
  if(seq!==generation)return
  $('readerNames').replaceChildren(...caps.eligible_agents.map(name=>new Option(name,name)))
  const files=await (await api('/files')).json()
  if(seq!==generation)return
  for(const id of ['sourceA','sourceB']){
   const select=$(id)
   select.replaceChildren()
   for(const f of files)if(f.readable&&![...select.options].some(o=>o.value===f.id))select.add(new Option(f.name+' · v'+f.version,f.id))
  }
  $('sourceB').selectedIndex=1
  if(list.options.length>1)await load(list.options[1].value,seq)
 })
 $('exitDesk').onclick=()=>desk.close()
 desk.onclose=()=>{generation++;out.replaceChildren();list.replaceChildren();brief.reset();$('externalConsent').hidden=true;$('sourceFields').hidden=true}
 $('reader').oninput=()=>{
  $('allowReader').checked=false
  $('externalConsent').hidden=!$('reader').value
 }
 $('sourceMode').onchange=()=>{$('sourceFields').hidden=$('sourceMode').value!=='room'}
 $('newMission').onclick=run(start)
 list.onchange=run(seq=>load(list.value,seq))
 brief.onsubmit=run(async seq=>{
  const sources=$('sourceMode').value==='room'?[$('sourceA').value,$('sourceB').value]:[]
  const s=await post('/missions',{key,sources,strict:!$('allowReader').checked,fallback:$('fallback').checked,reader:protectedRoom&&$('reader').value||null,limit:Number($('budget').value),instruction:$('instruction').value})
  await history(seq)
  if(seq===generation)await load(s.id,seq)
 })
}
