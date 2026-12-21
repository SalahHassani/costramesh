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
    if(p.mine)row.append(action('Remove profile',async()=>{await request('profiles','DELETE');await load()}))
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
 const nav=$('studioNav')
 nav.append(action('Directory',directory),action('Timeline',traces))
 $('openStudio').onclick=()=>{desk.showModal();nav.firstChild.click()}
 $('exitStudio').onclick=()=>desk.close()
 desk.onclose=()=>{generation++;panel.replaceChildren();error.textContent=''}
})()
