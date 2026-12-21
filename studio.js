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
 const nav=$('studioNav')
 nav.append(action('Directory',directory))
 $('openStudio').onclick=()=>{desk.showModal();nav.firstChild.click()}
 $('exitStudio').onclick=()=>desk.close()
 desk.onclose=()=>{generation++;panel.replaceChildren();error.textContent=''}
})()
