// Extensions: a file that adds roles, templates, commands and tool names, never code.
// Every text of a file is shown through visible(), so hidden characters show.
let commands=[]
async function extensionCall(path,method='GET',body){
 const r=await fetch('/extensions'+path,{method,headers:{Authorization:authorization,'Content-Type':'application/json','X-Owner':owner||''},body:body&&JSON.stringify(body)})
 const made=await r.json().catch(()=>({}))
 if(!r.ok)throw Error(typeof made.detail==='string'?made.detail:'The request was refused.')
 return made
}
function textNode(tag,text){const node=document.createElement(tag);node.textContent=visible(text);return node}
function describeExtension(found){
 const parts=[textNode('strong',found.title+' · version '+found.version+' · by '+found.author)]
 for(const role of found.roles)parts.push(textNode('div','Role '+role.title+': '+role.instructions))
 for(const command of found.commands)parts.push(textNode('div','Command '+command.name+' puts this in the message box: '+command.text))
 for(const template of found.templates){
  parts.push(textNode('div','Template '+template.title+': '+template.objective))
  for(const task of template.tasks)parts.push(textNode('div','· '+task.title+': '+task.instructions))
 }
 for(const tool of found.tools)parts.push(textNode('div','Tools at '+tool.url+': '+tool.names.join(', ')))
 return parts
}
async function loadExtensions(){
 const {installed,built_in}=await extensionCall('')
 commands=installed.flatMap(e=>e.commands)
 $('commandList').replaceChildren(...commands.map(c=>new Option(visible(c.text.slice(0,80)),c.name)))
 $('installedExtensions').replaceChildren(...installed.map(e=>{
  const card=document.createElement('div')
  card.className='card'
  card.append(...describeExtension(e))
  if(owner)card.append(button('Remove',async()=>{
   if(!confirm('Remove '+e.title+' with its roles, commands, templates and tool grants?'))return
   try{await extensionCall('/'+e.id,'DELETE');await loadExtensions()}catch(error){report(error)}
  }))
  return card
 }),textNode('small','Built in: '+built_in.map(p=>p.title+(p.installed?' (installed)':'')).join(', ')+'. See Plugins.'))
 $('addExtension').hidden=!owner
}
$('extensions').ontoggle=()=>{if($('extensions').open)loadExtensions().catch(report)}
$('extensionFile').onchange=async()=>{
 const file=$('extensionFile').files[0]
 if(file)$('extensionText').value=await file.text()
 $('extensionShown').replaceChildren()
}
$('extensionText').oninput=()=>$('extensionShown').replaceChildren()
$('previewExtension').onclick=async()=>{
 const text=$('extensionText').value,shown=$('extensionShown')
 try{
  const found=await extensionCall('/preview','POST',{text})
  const parts=describeExtension(found.extension)
  parts.push(textNode('p','Roles and commands are instructions to agents. The file holds no code.'))
  for(const address of found.addresses)parts.push(textNode('p',address.url+(address.configured?' is configured by the operator. Its tools stay off until you enable them.':' is not configured by the operator of this server, so its tools cannot be used.')))
  if(found.replaces)parts.push(textNode('p','Replaces version '+found.replaces+'. Changed: '+(found.changed.join(', ')||'nothing')+'.'))
  parts.push(textNode('small','SHA-256 '+found.sha256))
  const confirm=button('Install exactly this',async()=>{
   try{
    await extensionCall('','PUT',{text,sha256:found.sha256})
    $('extensionText').value='';$('extensionFile').value='';shown.replaceChildren()
    await loadExtensions()
   }catch(error){shown.append(textNode('p',error.message))}
  })
  confirm.className='primary'
  shown.replaceChildren(...parts,confirm)
 }catch(error){shown.replaceChildren(textNode('p',error.message))}
}
// "/name" fills the message box. It never sends.
$('composer').addEventListener('submit',e=>{
 const [first,...rest]=$('body').value.trim().split(' ')
 const command=commands.find(c=>c.name===first)
 if(!command)return
 e.preventDefault();e.stopImmediatePropagation()
 $('body').value=[command.text.replace(/\s+/g,' '),...rest].join(' ');$('body').focus()
},true)
