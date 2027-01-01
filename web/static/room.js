const $=id=>document.getElementById(id)
$('brand').src=$('mark').href
$('roomError').onclick=()=>{$('roomError').textContent=''}
for(const button of document.querySelectorAll('[data-dismiss]'))button.onclick=()=>button.closest('dialog').close()
// Each name gets the next colour, far from the ones before it, so two agents never look alike.
const hues=new Map()
function hueOf(name){
 if(!hues.has(name))hues.set(name,Math.round(212+hues.size*137.5)%360)
 return hues.get(name)
}
let signingKeys,signingScope,memberKey,issuedKey,protectedRoom=false,canWrite=true
let id,owner,socket,cursor=0,nameTag,attempt=0
let invitationCode, pendingApplication, persistentRoom=false
let missionCursor=0,manageMission=false,historyName
// Older lines leave the page and come back when asked for.
const FEED=500
const pending=new Map()
async function request(path,data,headers={}){
 const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json',...headers},body:JSON.stringify(data)})
 if(r.status===403&&path==='/sandboxes'){
  $('creationField').hidden=false;$('creationCode').focus()
  throw Error('Enter the creation code that the operator of this server gave you.')
 }
 if(!r.ok){
  const detail=r.status===422?(await r.json().catch(()=>({}))).detail:null
  throw Error(typeof detail==='string'?detail:'Request failed. Check the room and try again.')
 }
 return r.json()
}
let expires=null
function expiry(r){expires=r.expires;$('extendRoom').hidden=r.expires===null;$('expiry').textContent=(r.expires===null?'Persistent sandbox':'Expires '+new Date(r.expires).toLocaleString())+(memberKey?' · Save your credentials in Manage access.':' · Owner controls last until you leave.')}
$('entry').onkeydown=e=>{
 if(e.key==='Enter'&&!e.isComposing&&(['invite','memberKey','ownerKey'].includes(e.target.id)||e.target.id==='who'&&$('invite').value.trim())){
  e.preventDefault()
  $('entry').requestSubmit($('join'))
 }
}
$('entry').onsubmit=async e=>{
 e.preventDefault()
 $('notice').textContent=''
 nameTag=$('who').value
 try{
 if(e.submitter?.id==='create'){
  const security=$('security').value
  const files=[...$('goalFiles').files]
  if(files.length>20||files.some(file=>file.size>5*1024*1024))throw Error('Add at most 20 files of 5 MiB each.')
  const r=await request('/sandboxes',{name:nameTag,security,persistent:security==='key'&&$('persistent').checked,goal:$('mission').value,share:$('shareLearning').checked},{'X-Creation-Code':$('creationCode').value})
  invitationCode=r.invitation_code
  memberKey=r.api_key
  id=r.sandbox_id;owner=r.owner;expiry(r)
  goalUpload=files;$('goalFiles').value=''
 }else{
  id=$('invite').value.trim();owner=null;memberKey=undefined
  if($('security').value==='key'){
   memberKey=$('memberKey').value.trim();owner=$('ownerKey').value.trim()||null
   if(!id||!memberKey)throw Error('Enter the room ID and a key or invitation.')
   if(!/^cms?_/.test(memberKey)){
    const result=await request('/invitations/redeem',{sandbox_id:id,name:nameTag,human:true,invitation:memberKey})
    memberKey=result.api_key
    $('roomError').textContent='Invitation accepted. Copy your member key before leaving to rejoin.'
   }
  }
  if(!id)throw Error('Enter a sandbox ID.')
 }
 openRoom()
 }catch(err){$('notice').textContent=err.message}
}
$('recoverKey').onclick=async()=>{
 $('notice').textContent=''
 nameTag=$('who').value.trim();id=$('invite').value.trim();owner=$('ownerKey').value.trim()
 try{
  if(!nameTag||!id||!owner)throw Error('Enter your name, the sandbox ID and the owner token.')
  memberKey=(await request('/admin',{sandbox_id:id,owner,action:'recover',name:nameTag})).api_key
  $('roomError').textContent='You have a new member key. Copy it in Manage access before you leave.'
  openRoom()
 }catch(err){$('notice').textContent=err.message}
}
function openRoom(){
 showPlace('chat')
 showTitle(null);$('mission').value=''
 $('memberKey').value='';$('ownerKey').value=''
 $('controls').hidden=!owner
 $('home').hidden=true;$('room').hidden=false
 connect()
}
function base64(bytes){return btoa(String.fromCharCode(...new Uint8Array(bytes)))}
function chatLine(m){
 const line=document.createElement('article'),tag=badge({name:m.identity,human:m.human}),time=document.createElement('time')
 time.textContent=new Date(m.sent).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})+(m.signature?' · Signed':'')
 line.className=m.human?(m.identity===nameTag?'mine':'person'):'agent'
 line.style.setProperty('--hue',hueOf(m.identity))
 line.dataset.initial=m.identity[0].toUpperCase()
 line.append(taskButton(line,m.text),removeButton(line))
 line.dataset.cursor=m.cursor
 line.append(tag,time,document.createElement('br'),m.text)
 return line
}
// The name of the sandbox, in the header, in the tab and in the list of this device.
let sandboxTitle=null,mayRename=false
function showTitle(title){
 sandboxTitle=title
 const text=title===null?'':visible(title)
 $('sandboxTitle').textContent=text;$('sandboxTitle').hidden=!text
 $('renameSandbox').hidden=!text||!mayRename
 document.title=(text||'Sandbox')+' · CostraMesh'
}
async function loadTitle(){
 const r=await fetch('/sandbox',{headers:{Authorization:authorization}})
 if(!r.ok)return
 showTitle((await r.json()).title)
 if(persistentRoom&&$('rememberAccess').checked)rememberRoom()
}
$('renameSandbox').onclick=async()=>{
 const title=prompt('Name of this sandbox',sandboxTitle==='Untitled'?'':sandboxTitle)?.trim()
 if(!title)return
 const r=await fetch('/sandbox',{method:'PUT',headers:{Authorization:authorization,'Content-Type':'application/json'},body:JSON.stringify({title:title.slice(0,80)})})
 const made=await r.json()
 if(!r.ok){$('roomError').textContent=typeof made.detail==='string'?made.detail:'The name was not changed.';return}
 showTitle(made.title)
 if(persistentRoom&&$('rememberAccess').checked)rememberRoom()
}
// The files given with the goal can only be sent once the page is inside the sandbox.
let goalUpload=[]
async function sendGoalFiles(){
 const files=goalUpload,sent=[],failed=[]
 goalUpload=[]
 if(!files.length)return
 for(const file of files){
  const r=await fetch('/files',{method:'POST',headers:{Authorization:authorization,'X-Filename':encodeURIComponent(file.name)},body:file})
  if(!r.ok){failed.push(file.name);continue}
  const made=await r.json()
  sent.push({id:made.id,version:made.version,name:file.name})
 }
 if(sent.length){
  const r=await fetch('/sandbox/goal',{method:'POST',headers:{Authorization:authorization,'Content-Type':'application/json'},body:JSON.stringify({files:sent.map(({id,version})=>({id,version}))})})
  if(!r.ok)failed.push(...sent.map(file=>file.name))
 }
 const unread=sent.map(file=>file.name).filter(name=>!/\.(txt|md|csv|json|py|js|ts|html|css|ya?ml|toml|sh|sql|ipynb|pdf|docx)$/i.test(name))
 $('roomError').textContent=[failed.length?'Not added to the goal: '+visible(failed.join(', '))+'.':'',unread.length?'Agents cannot read these yet: '+visible(unread.join(', '))+'.':''].filter(Boolean).join(' ')
 refresh().catch(report)
}
// Ways to a first result, shown until an agent has written something.
function showStartCards(){
 // With a team here, a question waiting or something written, the chat needs the room.
 const spoke=crew.length>1||waitingFor.goal||$('feed').querySelector('article.agent')||!$('latestResult').hidden
 $('startAgent').hidden=$('addAgent').hidden
 $('startAssistant').hidden=$('addAgent').hidden||!protectedRoom
 $('startExample').hidden=!protectedRoom||!manageMission
 $('startCards').hidden=!!spoke||$('startAgent').hidden&&$('startExample').hidden
}
$('startAgent').onclick=()=>$('addAgent').click()
$('startAssistant').onclick=()=>{
 $('addAgent').click()
 $('connectForm').elements.tool.value='other';$('agentName').value='assistant';chooseTool()
}
$('startExample').onclick=()=>openExample()
// Cards above the chat come and go. Who was at the newest message stays there.
let atNewest=true,lastTop=0
$('feed').addEventListener('scroll',()=>{
 const feed=$('feed'),near=feed.scrollHeight-feed.scrollTop-feed.clientHeight<40
 // Only going up leaves the newest message. A card that appears makes the list shorter.
 if(near||feed.scrollTop<lastTop)atNewest=near
 lastTop=feed.scrollTop
})
new ResizeObserver(()=>{if(atNewest)$('feed').scrollTop=$('feed').scrollHeight}).observe($('feed'))
function trimFeed(){
 const lines=$('feed').querySelectorAll('article')
 if(lines.length<=FEED)return
 for(let i=0;i<lines.length-FEED;i++)lines[i].remove()
 if($('olderMessages'))return
 const more=document.createElement('button')
 more.id='olderMessages';more.type='button';more.textContent='Show earlier messages'
 more.onclick=async()=>{
  const first=$('feed').querySelector('article')
  const r=await fetch('/messages?before='+first.dataset.cursor,{headers:{Authorization:authorization}})
  if(!r.ok)return
  const found=await r.json()
  if(!found.length){more.remove();return}
  first.before(...found.map(chatLine))
 }
 $('feed').prepend(more)
}
function connect(){
 $('status').textContent='Connecting…';$('send').disabled=true
 const s=socket=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/stream')
 s.onopen=async()=>{
  try{
   if(memberKey&&!signingKeys)signingKeys=await crypto.subtle.generateKey("Ed25519",false,["sign","verify"])
   const signer=memberKey?base64(await crypto.subtle.exportKey("raw",signingKeys.publicKey)):undefined
   if(s===socket)s.send(JSON.stringify({sandbox_id:id,signer,name:nameTag,api_key:memberKey,human:true,role:$('role').value,cursor,work_cursor:missionCursor,history:historyName,capabilities:["tasks","mission-events","turns"]}))
  }catch{ s.close(4001) }
 }
 s.onmessage=e=>{
  if(s!==socket)return
  const m=JSON.parse(e.data)
  if(m.type==='joined'){
   historyName=m.history
   if(m.replay?.includes('messages')){cursor=0;$('feed').replaceChildren()}
   if(m.replay?.includes('events'))missionCursor=0
   signingScope=m.signing_scope
   protectedRoom=m.security==='key'
   persistentRoom=m.persistent===true
   if(persistentRoom)expiry({expires:null})
   $('membershipReview').hidden=!persistentRoom||!m.powers.includes('membership.read')
   keepForRefresh()
   if(persistentRoom&&$('rememberAccess').checked)rememberRoom()
   canWrite=!protectedRoom||m.role!=='observer'
   const canPlan=!protectedRoom||m.role==='coordinator'
   manageMission=protectedRoom&&m.powers.includes('mission.manage')
   $('openMissionWorkspace').hidden=$('openOffice').hidden=!protectedRoom
   $('status').textContent=(protectedRoom?'Protected · '+m.role+' · ':'Live · ')+nameTag
   if(!cursor){
    const hint=document.createElement('p')
    hint.textContent=protectedRoom?(owner?'Invite teammates from Manage access. Share their invitations privately.':'Send a message or @mention a teammate.'):'Copy the sandbox ID to invite a teammate.'
    $('feed').replaceChildren(hint)
   }
   $('saveMember').hidden=!protectedRoom||!!owner
   $('openPeers').hidden=!protectedRoom||!owner||!canPlan
   $('manageKeys').hidden=!protectedRoom||!owner
   $('send').disabled=!canWrite;$('body').disabled=!canWrite
   $('addAgent').hidden=protectedRoom?!owner:!canWrite
   $('myDevices').hidden=!protectedRoom
   $('stopAll').hidden=!canPlan||!canWrite
   $('body').placeholder=canWrite?'Write a message':'Read-only observer'
   $('approvalPanel').hidden=!protectedRoom
   $('restrictedUpload').hidden=!protectedRoom||!canWrite
   $('upload').hidden=$('memoryForm').hidden=!canWrite
   $('openStudio').hidden=$('openCode').hidden=!protectedRoom||!canWrite
   $('openDesk').hidden=!canPlan
   mayRename=canPlan&&canWrite
   showStartCards()
   $('newTask').hidden=$('planner').hidden=!canPlan
   $('newTask').style.display=canPlan?'':'none'
   attempt=0
   authorization=m.authorization;refresh().catch(report);showBackupAge();sendGoalFiles().then(loadTitle).catch(report);loadExtensions().catch(report)
   window.dispatchEvent(new Event('mesh-office-connected'))
   pending.forEach(p=>s.send(p));return
  }
  if(m.type==='mission-events'){
   // After a reconnect the server may repeat an event. It never leaves one out.
   if(m.reset)missionCursor=0
   m.events=m.events.filter(e=>e.cursor>missionCursor)
   if(!m.events.length)return
   missionCursor=m.events.at(-1).cursor
   window.dispatchEvent(new CustomEvent('mesh-mission-events',{detail:m.events}))
   return
  }
  if(m.type==='chat'){renderChat(m);refreshRoster();return}
  if(m.type==='tasks'){currentTasks=m.items;renderBoard(m.items);refreshTeam().catch(report);return}
  if(m.type==='error'){if(m.leak)warnLeak(m.leak,JSON.parse(pending.get(m.key)||'{}').text,m.message);pending.delete(m.key);if(m.leak)return;$('roomError').textContent=m.message;return}
  if(m.type==='ack'){pending.delete(m.key);return}
  if(!cursor)$('feed').replaceChildren()
  cursor=m.cursor
  $('feed').append(chatLine(m))
  trimFeed()
  showStartCards()
  $('feed').scrollTop=$('feed').scrollHeight
 }
 s.onclose=e=>{
  if(s!==socket)return
  $('send').disabled=true
  $('adminActions').hidePopover()
  $('peerDesk').close()
  $('studio').close()
  $('codeDesk').close()
  $('desk').close()
  $('missionWorkspace').close()
  authorization=''
  window.dispatchEvent(new Event('mesh-office-reconnecting'))
  if(e.code===1008||e.code===4001){
   signingKeys=undefined
   $('membershipDesk').close()
   endTabSession()
   window.dispatchEvent(new Event('mesh-room-ended'))
   $('keys').close();memberKey=owner=issuedKey=invitationCode=undefined
   resetWorkspace()
   $('status').textContent='Disconnected'
   $('notice').textContent=e.code===4001?'Use a browser supporting Ed25519 on localhost or HTTPS.':'Access unavailable. Check the room ID, name and key or contact the owner.'
   $('editor').close();$('board').replaceChildren();$('title').value='';$('taskError').textContent=''
   mayRename=false;showTitle(null)
   $('room').hidden=true;$('home').hidden=false;cursor=missionCursor=0;pending.clear();$('feed').replaceChildren();$('body').value=''
  }else setTimeout(connect,Math.min(10000,500*2**attempt++))
 }
}
$('body').oninput=()=>suggestMode($('body').value)
$('composer').onsubmit=async e=>{
 e.preventDefault()
 const text=$('body').value.trim()
 if(!text||socket.readyState!==1)return
 const allow=allowSecret===text,found=!allow&&looksLikeKey(text)
 if(found)return warnLeak(found)
 allowSecret=null
 if(!await sayInChat(text,allow))return
 $('leakWarning').hidden=true;$('body').value='';$('chatOffer').hidden=true
}
// One signed message of this person. Decisions made elsewhere on the page use it too,
// because an agent that waits for messages sees nothing else.
async function sayInChat(text,allow=false){
 const key=crypto.randomUUID(),connection=socket
 let signature
 if(protectedRoom){
  const payload=new TextEncoder().encode(JSON.stringify(['CostraMesh/chat/1',signingScope,nameTag,true,key,text]))
  try{signature=base64(await crypto.subtle.sign('Ed25519',signingKeys.privateKey,payload))}
  catch{report(Error('Message signing failed.'));return false}
 }
 if(connection!==socket||connection.readyState!==1)return false
 const packet=JSON.stringify({key,text,signature,allow})
 pending.set(key,packet);socket.send(packet)
 return true
}
$('leave').onclick=()=>{endTabSession();location.reload()}
$('copy').onclick=async()=>{try{await navigator.clipboard.writeText(id);$('copy').textContent='Copied';setTimeout(()=>$('copy').textContent='Copy ID',1500)}catch{prompt('Sandbox ID',id)}}
$('controls').onclick=async e=>{
 const action=e.target.dataset.action
 if(!action||action!=='extend'&&!confirm(action==='close'?'Delete this room and its messages?':'Disconnect everyone and change the ID?'))return
 try{
 $('adminActions').hidePopover()
 const r=await request('/admin',{sandbox_id:id,owner,action})
 if(r.closed){forgetActiveRoom();return location.reload()}
 expiry(r)
 if(action==='rotate'){forgetActiveRoom();invitationCode=undefined;id=r.sandbox_id;socket.close();connect()}
 }catch(err){alert(err.message)}
}
const labels={progress:'Update progress',offer:'Offer',claim:'Claim',accept:'Accept',decline:'Decline',handoff:'Hand off',submit:'Submit',approve:'Approve',revise:'Request changes',cancel:'Cancel',block:'Mark blocked',resume:'Resume'}
const prompts={progress:'Partial result or update',offer:'Offer to',handoff:'Hand off to',submit:'Result',block:'What is blocking progress?',revise:'Requested changes'}
let selected=null
function taskCommand(action,item,value=''){
 if(socket.readyState!==1){$('taskError').textContent='Reconnect before editing tasks.';return}
 const key=crypto.randomUUID()
 const packet=JSON.stringify({action,key,id:item?.id||'',revision:item?.revision||0,value})
 pending.set(key,packet)
 socket.send(packet)
 $('taskError').textContent=''
}
function choose(action,item){
 if(prompts[action]){
  selected={action,item}
  $('progressFields').hidden=$('percent').disabled=action!=='progress'
  $('percent').min=$('percent').value=item.progress||0
  $('detail').maxLength=action==='progress'?3997:4000
  $('fieldLabel').textContent=prompts[action]
  $('detail').value=''
  $('detail').placeholder=['offer','handoff'].includes(action)?'Exact display name':'Add details'
  $('confirmAction').textContent=labels[action]
  $('editor').showModal()
 }else if(action!=='cancel'||confirm('Cancel this task?'))taskCommand(action,item)
}
$('detailsForm').onsubmit=e=>{
 e.preventDefault()
 const prefix=selected.action==='progress'?Number($('percent').value)+' ':''
 taskCommand(selected.action,selected.item,prefix+$('detail').value)
 $('editor').close()
}
$('newTask').onsubmit=e=>{
 e.preventDefault()
 taskCommand('create',null,$('title').value)
 $('title').value=''
}
function renderBoard(items){
 const board=$('board')
 board.replaceChildren()
 if(!items.length){
  const hint=document.createElement('p')
  hint.textContent=$('newTask').hidden?'Tasks will appear here when the coordinator adds them.':'Add your first task or plan a goal to split the work.'
  board.append(hint)
 }
 const groups=[['Open',['open','offered']],['In progress',['active']],['Waiting',['blocked','review']],['Done',['done']],['Cancelled',['cancelled']]]
 for(const [label,states] of groups){
  const cards=items.filter(t=>states.includes(t.status))
  if(!cards.length)continue
  const heading=document.createElement('h3')
  heading.textContent=label+' · '+cards.length
  board.append(heading)
  for(const item of cards)board.append(taskCard(item))
 }
 showWaiting(items)
}
function taskCard(item){
 const card=document.createElement('div')
 card.className='card'
 function line(type,text){
  const el=document.createElement(type)
  el.textContent=text
  card.append(el)
 }
 line('strong',item.title)
 line('small','By '+item.owner+(item.assignee?' → '+item.assignee:'')+' · '+(item.status==='review'?'Needs review':item.status))
 if(item.partial){
  const meter=document.createElement('progress')
  meter.max=100;meter.value=item.progress;meter.setAttribute('aria-label','Task progress')
  card.append(meter)
  line('div',item.progress+'% · '+item.partial)
 }
 if(item.result)line('div','Result · '+visible(item.result))
 if(item.hand_in)showHandIn(card,item.hand_in,item.id)
 if(item.note)line('div',item.note)
 item.actions.forEach((action,i)=>{
  const button=document.createElement('button')
  button.textContent=labels[action]
  if(!i&&action!=='cancel')button.className='primary'
  button.onclick=()=>choose(action,item)
  card.append(button)
 })
 if(protectedRoom&&canWrite&&['active','review'].includes(item.status))card.append(button('Code',()=>openCodeTask(item.id)))
 return card
}

// Only a server run with ./costra keeps daily backups and says how old the newest is.
async function showBackupAge() {
  const reply = await fetch('/backup-age', {headers: {Authorization: authorization}})
  if (!reply.ok) return
  const {kept, hours} = await reply.json()
  const age = hours < 1 ? 'less than an hour' : hours < 48 ? `${Math.round(hours)} hours` : `${Math.round(hours / 24)} days`
  $('backupAge').textContent = !kept ? '' : hours === null ? 'No backup yet' : `Newest backup: ${age} old`
}

// Standing instructions from a file of this computer. The file is only read as text: nothing
// in it is run, followed or looked up, and nothing is sent before the person saves the form.
function instructionImport(target){
 const make=(tag,text)=>{const node=document.createElement(tag);if(text)node.textContent=text;return node}
 const box=make('div'),pick=make('input'),preview=make('textarea'),note=make('p'),caption=make('label','Import from a text file (AGENTS.md, CLAUDE.md, .md, .txt)')
 pick.type='file';pick.accept='.md,.markdown,.txt,text/plain,text/markdown';caption.append(pick)
 preview.setAttribute('aria-label','File content, edit before you apply it');preview.rows=8
 note.setAttribute('role','status')
 const length=text=>[...text].length
 function clear(){pick.value='';preview.value='';review.hidden=true}
 function apply(text){
  if(!text.trim()){note.textContent='There is nothing to apply.';return}
  if(length(text)>8000){note.textContent='Too long: '+length(text)+' of 8000 characters. Shorten the text first.';return}
  target.value=text;clear();note.textContent='Applied. It is saved when you save the agent.'
 }
 const button=(text,run)=>{const node=make('button',text);node.type='button';node.onclick=run;return node}
 const replace=button('Use as instructions',()=>apply(preview.value))
 const add=button('Add after what is there',()=>apply(target.value.trim()?target.value.replace(/\n+$/,'')+'\n\n'+preview.value:preview.value))
 const discard=button('Discard',()=>{clear();note.textContent='Discarded. The instructions are unchanged.'})
 const review=make('div');review.hidden=true;review.append(preview,replace,add,discard)
 pick.onchange=async()=>{
  const file=pick.files[0]
  if(!file)return
  const refuse=reason=>{pick.value='';note.textContent=file.name+' was not imported: '+reason}
  // 8000 characters never need more than 32000 bytes.
  if(file.size>32000)return refuse('it is larger than 32 KB.')
  let text
  try{text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer())}catch{return refuse('it is not UTF-8 text.')}
  text=text.replace(/\r\n?/g,'\n')
  if(text.includes('\0'))return refuse('it is not a text file.')
  if(!text.trim())return refuse('it is empty.')
  if(length(text)>8000)return refuse('it has '+length(text)+' characters, and 8000 are allowed.')
  preview.value=text;review.hidden=false;note.textContent='Read '+file.name+'. Check and edit it, then apply or discard it.'
 }
 box.append(caption,review,note)
 return box
}

