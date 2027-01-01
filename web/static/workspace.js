let authorization='', snapshot='', currentTasks=[], members=[]
const element=(type,text)=>{
 const el=document.createElement(type)
 el.textContent=text
 return el
}
// Characters that turn text around, hide it or end a line unseen are written out, so that
// what a person approves is what they read. Tabs, line ends and CR LF stay.
const visible=text=>text.replace(/\r(?!\n)|[\x00-\x08\v\f\x0e-\x1f\x7f-\x9f\xad\u061c\u180e\u200b\u200e\u200f\u2028-\u202e\u2060-\u206f\ufeff\u{e0000}-\u{e007f}]/gu,c=>'\\u{'+c.codePointAt(0).toString(16)+'}')
const button=(text,handler)=>{
 const el=element('button',text)
 el.type='button'
 el.onclick=handler
 return el
}
function report(err){$('roomError').textContent=err.message}
async function api(path,options={}){
 const session=authorization
 if(!session)throw Error('Waiting for connection.')
 const res=await fetch(path,{...options,headers:{Authorization:session,...options.headers},cache:'no-store'})
 if(session!==authorization)throw Error('Session changed. Please retry.')
 if(!res.ok){
  const detail=(await res.json()).detail
  throw Error(typeof detail==='string'?detail:'Check the information and try again.')
 }
 return res
}
async function save(path,data){
 await api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
 await refresh()
}
function badge(member){
 const tag=button(member.name,()=>profile(member.name))
 tag.className='tag'
 tag.style.background=member.human?'#e4e7eb':`hsl(${hueOf(member.name)} 62% 85%)`
 return tag
}
function profile(name){
 const m=members.find(person=>person.name===name)
 if(!m)return
 const tasks=currentTasks.filter(t=>t.assignee===name&&!['done','cancelled'].includes(t.status))
 const content=$('person')
 content.replaceChildren(element('h2',name),element('small',(m.human?'Human':'Agent')+' · '+m.role),element('h3','Current work'))
 for(const t of tasks)content.append(element('div',t.title+' · '+t.status))
 if(!tasks.length)content.append('No active tasks')
 content.append(element('h3','Powers'),element('div',m.powers.join(', ')),element('small',protectedRoom?'Assigned powers are enforced in this room.':'Roles are descriptive in this room.'))
 content.append(element('h3','Recent activity'))
 for(const e of JSON.parse(snapshot).activity.filter(e=>e.name===name).slice(0,5))content.append(element('div',eventLabel(e)))
 $('profile').showModal()
}
function eventLabel(e){
 const labels={join:'Joined',post:'Sent a message',plan:'Created a plan',create:'Opened the sandbox',rotate:'Changed the invite',extend:'Extended the room','memory.write':'Added memory','memory.approve':'Approved a fact','resource.share':'Uploaded a file','resource.read':'Downloaded a file','resource.write':'Added a file version'}
 return (labels[e.action]||e.action.replace('.',' · '))+(e.task?' · '+e.task:'')
}
function renderWorkspace(data){
 members=data.members
 $('people').replaceChildren()
 for(const m of members){
  const row=element('div','')
  row.dataset.name=m.name
  row.append(badge(m),element('small',m.role))
  $('people').append(row)
 }
 renderRoster()
 $('activity').replaceChildren()
 for(const e of data.activity){
  const row=element('div','')
  const m=members.find(person=>person.name===e.name)
  row.append(m?badge(m):element('strong',e.name+' '),element('small',new Date(e.at).toLocaleTimeString()),element('div',eventLabel(e)))
  $('activity').append(row)
 }
 $('notes').replaceChildren()
 for(const note of data.memory){
  const row=element('div','')
  row.className='card'
  row.append(element('strong',note.status==='proposed'?'Proposed fact':note.status==='fact'?'Fact':'Note'),element('div',note.text),element('small',note.author+' · '+note.source+(note.reviewer?' · Approved by '+note.reviewer:'')))
  if(note.status==='proposed'&&(!protectedRoom||!$('planner').hidden))row.append(button('Approve fact',()=>save('/memory/'+note.id+'/approve',{}).catch(report)))
  $('notes').append(row)
 }
 renderFiles(data.files)
 renderApprovals(data.approvals)
}
function renderFiles(files){
 const panel=$('files')
 const open=new Set([...panel.querySelectorAll('details[open]')].map(d=>d.id))
 panel.replaceChildren()
 const groups=new Map()
 for(const file of files){
  if(!groups.has(file.id)){
   const box=element('details','')
   box.id='file-'+file.id
   box.open=open.has(box.id)
   const summary=element('summary',file.name+' · v'+file.version)
   box.append(summary)
   if(file.author!==nameTag && Date.now()-Date.parse(file.created)<15*60*1000){
    box.append(element('small',file.author+' updated this file recently. Check v'+file.version+' before editing.'))
   }
   if(file.restricted){
    box.append(element('small',file.writable?'Restricted · write access':file.readable?'Restricted · read access':'Restricted · approval required'))
    if(!file.readable)box.append(button('Request read',()=>askAccess(file,'read')))
    if(canWrite&&!file.writable)box.append(button('Request write',()=>askAccess(file,'write')))
   }
   if(canWrite&&file.writable)box.append(button('New version',()=>pick(file)))
   panel.append(box)
   groups.set(file.id,box)
  }
  if(file.readable)groups.get(file.id).append(button('Download v'+file.version,()=>download(file).catch(report)),element('small',file.author+' · '+file.size.toLocaleString()+' bytes · '+new Date(file.created).toLocaleString()))
 }
}
async function download(file){
 const res=await api('/files/'+file.id+'/'+file.version)
 const link=document.createElement('a')
 link.href=URL.createObjectURL(await res.blob())
 link.download=file.name
 link.click()
 setTimeout(()=>URL.revokeObjectURL(link.href),30000)
}
function pick(item,restricted=false){
 const picker=$('picker')
 const session=authorization
 picker.value=''
 picker.onchange=async()=>{
  const file=picker.files[0]
  if(!file||session!==authorization)return
  try{
   if(file.size>5*1024*1024)throw Error('Maximum upload is 5 MiB.')
   await api('/files',{method:'POST',body:file,headers:{'X-Filename':encodeURIComponent(item?.name||file.name),'X-Base':String(item?.version||0),'X-Restricted':String(restricted)}})
   await refresh()
  }catch(err){report(err)}
 }
 picker.click()
}
$('upload').onclick=()=>pick(null)
$('restrictedUpload').onclick=()=>pick(null,true)
$('memoryForm').onsubmit=async e=>{
 e.preventDefault()
 try{
  await save('/memory',{text:$('note').value,source:$('source').value,kind:$('kind').value})
  e.target.reset()
 }catch(err){report(err)}
}
$('planForm').onsubmit=async e=>{
 e.preventDefault()
 $('planButton').disabled=true
 try{
  await save('/plan',{goal:$('goal').value})
  e.target.reset()
  $('planner').open=false
 }catch(err){report(err)}
 finally{$('planButton').disabled=false}
}
let sequence=0
async function refresh(){
 if(!authorization)return
 const n=++sequence
 const data=await (await api('/workspace')).json()
 if(n!==sequence||!authorization)return
 const next=JSON.stringify(data)
 if(snapshot===next)return
 snapshot=next
 renderWorkspace(data)
}
function resetWorkspace(){
 $('catalog').replaceChildren();$('plugins').open=false
 authorization='';snapshot='';members=[];currentTasks=[];sequence++
 for(const key of ['people','activity','files','notes','person','roomError'])$(key).replaceChildren()
 $('profile').close()
 $('requestDialog').close();$('approvals').replaceChildren();$('approvalPanel').open=false
 $('memoryForm').reset()
 $('planForm').reset()
 $('picker').value=''
}
setInterval(()=>refresh().catch(report),2000)

async function loadPlugins(){
 const {plugins,tools}=await (await api('/plugins')).json()
 const panel=$('catalog')
 panel.replaceChildren()
 for(const p of plugins){
  const card=element('div','')
  card.className='card'
  card.append(element('strong',p.title),element('small','v'+p.version+(p.installed?' · Installed':' · Available')))
  for(const permission of p.permissions)card.append(element('div','• '+permission))
  if(owner)card.append(button(p.installed?'Remove':'Install',async()=>{
   const action=p.installed?'Remove '+p.title+(p.id==='wasm'?' and all its shared tools?':'?'):'Install '+p.title+' for this room?\n'+p.permissions.join('\n')
   if(!confirm(action))return
   try{
    await api('/plugins/'+p.id,{method:'PUT',headers:{'Content-Type':'application/json','X-Owner':owner},body:JSON.stringify({version:p.version,permissions:p.permissions,enabled:!p.installed})})
    await loadPlugins()
   }catch(err){report(err)}
  }))
  panel.append(card)
  if(!p.installed||!canWrite)continue
  if(protectedRoom&&!owner&&['github','hosted'].includes(p.id)){
   const github=p.id==='github'
   pluginForm(card,'Request approval',github?['owner/repository','Reason']:['Model','Prompt','Reason'],async values=>{
    const reason=values.pop()
    const params=github?{repo:values[0]}:{model:values[0],prompt:values[1]}
    await api('/outbound',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({reason,params})})
    await loadPlugins()
   })
   continue
  }
  if(p.id==='github'){
   pluginForm(card,'Look up repository',['owner/repository'],async ([repo])=>{
    const data=await (await api('/plugins/github/lookup',{method:'POST',headers:{...(owner?{'X-Owner':owner}:{}),'Content-Type':'application/json'},body:JSON.stringify({repo})})).json()
    return [data.full_name,data.description,'Default branch · '+data.default_branch].join('\n')
   })
  }
  if(p.id==='hosted'&&owner){
   if(protectedRoom){
    card.append(element('small','Optional encrypted room key for individually approved agent requests. Replacing or deleting it cancels pending approvals.'))
    pluginForm(card,'Save or replace room key',['API key'],async ([key])=>{
     if(!confirm('Save this provider key on the server?'))return 'Cancelled'
     await api('/vault/hosted',{method:'PUT',headers:{'X-Owner':owner,'X-Provider-Key':key}})
     await loadPlugins()
    })
    card.append(button('Delete room key',async()=>{
     if(!confirm('Remove the saved room key and cancel approvals?'))return
     try{await api('/vault/hosted',{method:'DELETE',headers:{'X-Owner':owner}});await loadPlugins()}catch(error){report(error)}
    }))
    card.append(element('small','Direct owner call · billed separately with a one-time key'))
   }
   pluginForm(card,'Send to OpenAI',['Model','Prompt','API key'],async ([model,prompt,key])=>{
    const data=await (await api('/plugins/hosted/run',{method:'POST',headers:{'Content-Type':'application/json','X-Owner':owner,'X-Provider-Key':key},body:JSON.stringify({model,prompt})})).json()
    return data.text
   })
  }
  if(p.id==='wasm'){
   card.append(element('small','Share a run(i32) function with the SDK, then refresh.'))
   for(const tool of tools){
    card.append(element('strong',tool.name+' · '+tool.author))
    pluginForm(card,'Run '+tool.name,['Integer'],async ([v])=>{
     const result=await (await api('/tools/'+tool.name+'?value='+encodeURIComponent(v),{method:'POST'})).json()
     return 'Result · '+result.result
    })
   }
  }
 }
 if(protectedRoom&&canWrite)await outboundPanel(panel)
}
async function outboundPanel(panel){
 const headers=owner?{'X-Owner':owner}:{}
 const queue=await (await api('/outbound',{headers})).json()
 panel.append(element('h3','External requests'),element('small',queue.saved?'Room key saved':'No room key saved'))
 panel.append(element('small','Approvals cover one exact call and expire within 15 minutes. Hosted calls can cost money outside mission budgets.'))
 for(const item of queue.requests){
  const card=element('div','')
  card.className='card'
  const destination=item.plugin==='github'?'GitHub · public metadata':'OpenAI · up to 512 output tokens'
  card.append(element('strong',item.applicant+' → '+destination),element('div',item.reason),element('div',visible(JSON.stringify(item.params,null,2))),element('small',item.state+(item.outcome?' · '+({succeeded:'it worked',failed:'it failed',unknown:'result unknown, check before sending again'})[item.outcome]:'')+(item.problem?' · '+item.problem:'')+(item.external_id?' · '+item.external_id:'')+' · '+new Date(item.expires).toLocaleString()))
  const path='/outbound/'+item.id
  if(owner&&item.applicant!==nameTag){
   const decisions=item.state==='pending'?['approve','decline']:item.state==='approved'?['cancel']:[]
   for(const decision of decisions)card.append(button(decision,async()=>{
    if(decision==='approve'&&!confirm('Authorize this exact request once?\n'+destination+'\n'+visible(JSON.stringify(item.params))))return
    try{
     await api(path+'/review',{method:'POST',headers:{...headers,'Content-Type':'application/json'},body:JSON.stringify({decision})})
     await loadPlugins()
    }catch(error){report(error)}
   }))
  }
  if(item.applicant===nameTag&&item.state==='approved'){
   const execute=button('Execute once',async()=>{
    if(!confirm('Send this request to '+destination+'?'))return
    execute.disabled=true
    try{
     const data=await (await api(path+'/execute',{method:'POST'})).json()
     card.append(element('div',JSON.stringify(data,null,2)))
    }catch(error){report(error)}
   })
   card.append(execute)
  }
  panel.append(card)
 }
}

function pluginForm(card,label,fields,run){
 const form=element('form','')
 const inputs=fields.map(field=>{
  const input=document.createElement('input')
  input.placeholder=field;input.setAttribute('aria-label',field)
  input.required=true;input.autocomplete='off'
  if(field==='API key')input.type='password'
  form.append(input)
  return input
 })
 const submit=element('button',label),result=element('div','')
 form.append(submit,result)
 form.onsubmit=async e=>{
  e.preventDefault()
  const values=inputs.map(i=>i.value)
  inputs.filter(i=>i.type==='password').forEach(i=>i.value='')
  submit.disabled=true;result.textContent='Working…'
  try{result.textContent=await run(values)}catch(err){result.textContent=err.message}
  finally{submit.disabled=false}
 }
 card.append(form)
}
$('plugins').ontoggle=()=>{if($('plugins').open)loadPlugins().catch(report)}
$('reloadPlugins').onclick=()=>loadPlugins().catch(report)

$('security').onchange=()=>{
 const locked=$('security').value==='key'
 $('persistentOption').hidden=$('rememberOption').hidden=!locked
 $('keyHint').hidden=$('keyFields').hidden=!locked
 $('roleField').hidden=$('openHint').hidden=locked
}
$('security').onchange()
$('manageKeys').onclick=()=>$('keys').showModal()
$('exitKeys').onclick=()=>$('keys').close()
$('keys').onclose=()=>{
 issuedKey=undefined
 $('copyIssued').hidden=true
 $('keyStatus').textContent=''
 $('issueForm').reset()
}
async function copySecret(value,label){
 try{
  await navigator.clipboard.writeText(value)
  $('keyStatus').textContent=label+' copied. Store it privately.'
 }catch{
  $('keyStatus').textContent='Clipboard unavailable. Allow clipboard access and retry.'
 }
}
$('copyMine').onclick=()=>copySecret(memberKey,'Your member key')
$('copyOwner').onclick=()=>copySecret(owner,'Owner token')
$('copyIssued').onclick=()=>copySecret(issuedKey,issuedKey.startsWith('cm_')?'New key':'Invitation')
$('saveMember').onclick=async()=>{
 try{await navigator.clipboard.writeText(memberKey);$('roomError').textContent='Member key copied. Store it privately.'}
 catch{$('roomError').textContent='Allow clipboard access and retry.'}
}
$('inviteMember').onclick=()=>{if($('issueForm').reportValidity())manageKey(false,true)}
async function manageKey(revoke,invite=false){
 const name=$('keyName').value
 if(!$('keyName').reportValidity())return
 if(name===nameTag){$('keyStatus').textContent='Choose another participant.';return}
 if(revoke&&!confirm('Revoke access for '+name+'?'))return
 if(invite&&!confirm('Create an invitation for '+name+'? This replaces any pending invitation.'))return
 if(!revoke&&!invite&&members.some(m=>m.name===name)&&!confirm('Replace the existing key for '+name+'?'))return
 $('copyIssued').hidden=true;issuedKey=undefined
 try{
  const data=await (await api(revoke?'/keys/revoke':invite?'/invitations':'/keys',{method:'POST',headers:{'Content-Type':'application/json','X-Owner':owner},body:JSON.stringify({name,role:$('keyRole').value,human:$('keyKind').value==='human',hours:Number($('hours').value)})})).json()
  if(revoke){$('keyStatus').textContent='Revoked access for '+name;return}
  issuedKey=data.invitation||data.api_key
  $('copyIssued').textContent=invite?'Copy invitation':'Copy new key'
  $('copyIssued').hidden=false
  $('keyStatus').textContent=(invite?'Invitation for ':'Key for ')+name+' expires '+new Date(data.expires).toLocaleString()+'. Copy it before closing.'
 }catch(err){$('keyStatus').textContent=err.message}
}
$('issueForm').onsubmit=e=>{e.preventDefault();manageKey(false)}
$('revokeKey').onclick=()=>manageKey(true)

function askAccess(file,permission){
 $('requestTitle').textContent='Request '+permission+' access to '+file.name
 $('reason').value=''
 $('requestForm').onsubmit=async e=>{
  e.preventDefault()
  const reason=$('reason').value.trim()
  if(!reason)return
  $('requestDialog').close()
  try{
   await save('/files/'+file.id+'/requests',{permission,reason})
   showPlace('review');$('approvalPanel').open=true
   $('approvalPanel').scrollIntoView({block:'nearest'})
  }catch(err){report(err)}
 }
 $('requestDialog').showModal()
}
function renderApprovals(items){
 const panel=$('approvals')
 panel.replaceChildren()
 const pending=items.filter(item=>item.state==='pending').length
 $('approvalCount').textContent='File approvals · '+pending+' pending'
 countWaiting('files',items.filter(item=>item.state==='pending'&&item.can_review).length)
 if(!items.length)panel.append(element('small','No requests yet.'))
 for(const item of items){
  const card=element('div','')
  card.className='card'
  card.append(element('strong',item.applicant+' · '+item.permission+' · '+item.file),element('div',item.reason),element('small',item.state+(item.reviewer?' · '+item.reviewer:'')))
  if(['approved','pending'].includes(item.state)){
   card.append(element('small','Expires '+new Date(item.expires).toLocaleString()))
  }
  if(item.can_review){
   const actions=item.state==='pending'?['approve','decline']:item.state==='approved'?['revoke']:[]
   for(const action of actions)card.append(button(action[0].toUpperCase()+action.slice(1),()=>save('/approvals/'+item.id,{action}).catch(report)))
  }
  panel.append(card)
 }
}
