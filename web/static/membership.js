const recentKey='mesh-recent-rooms', activeKey='mesh-active-room', applicationKey='mesh-membership-request'
function stored(storage,key,fallback){
 try{return JSON.parse(storage.getItem(key))??fallback}catch{return fallback}
}
function saveLocal(key,value){
 try{localStorage.setItem(key,JSON.stringify(value));return true}
 catch{$('roomError').textContent='Browser storage is unavailable. Save your credentials privately.';return false}
}
function recentRooms(){return stored(localStorage,recentKey,[])}
function showRecent(){
 const rooms=recentRooms()
 $('recentAccess').hidden=!rooms.length
 $('recentSandbox').replaceChildren(...rooms.map(room=>new Option(
  (room.title?visible(room.title)+' · ':'')+room.name+' · '+(room.opened?'opened '+new Date(room.opened).toLocaleString()+' · ':'')+room.id,room.id)))
}
function rememberRoom(){
 const rooms=recentRooms().filter(room=>room.id!==id)
 const title=sandboxTitle??recentRooms().find(room=>room.id===id)?.title
 saveLocal(recentKey,[{id,title,name:nameTag,key:memberKey,owner,opened:Date.now()},...rooms].slice(0,20))
}
// A refresh returns to the same room. The browser drops this record when the tab closes.
function keepForRefresh(){
 try{sessionStorage.setItem(activeKey,JSON.stringify({id,name:nameTag,key:memberKey,owner,expires,role:$('role').value,remember:$('rememberAccess').checked}))}
 catch{$('roomError').textContent='Browser storage is unavailable. A refresh will leave this room.'}
}
function endTabSession(){sessionStorage.removeItem(activeKey)}
function forgetRoom(roomId){
 if(!roomId)return
 if(recentRooms().some(room=>room.id===roomId)){
  saveLocal(recentKey,recentRooms().filter(room=>room.id!==roomId))
 }
 if(stored(sessionStorage,activeKey,null)?.id===roomId)endTabSession()
 showRecent()
}
function forgetActiveRoom(){forgetRoom(id)}
function resumeRoom(room){
 if(!room?.id)return
 id=room.id;nameTag=room.name;memberKey=room.key;owner=room.owner
 $('security').value=memberKey?'key':'open';$('security').onchange()
 $('role').value=room.role||'coordinator'
 $('who').value=nameTag;$('invite').value=id;$('rememberAccess').checked=room.remember!==false
 if(room.expires)expiry(room)
 openRoom()
}
$('resumeSandbox').onclick=()=>resumeRoom(recentRooms().find(room=>room.id===$('recentSandbox').value))
$('forgetSandbox').onclick=()=>forgetRoom($('recentSandbox').value)

function showApplication(message){
 $('pendingAccess').hidden=!pendingApplication
 $('requestAccess').disabled=!!pendingApplication
 $('pendingState').textContent=message
 if(pendingApplication)$('requestAccessPanel').open=true
}
function clearApplication(){
 pendingApplication=undefined
 sessionStorage.removeItem(applicationKey)
 showApplication('')
}
$('requestAccess').onclick=async()=>{
 if(!$('who').reportValidity())return
 const code=$('enrollmentCode').value.trim()
 if(!code){$('notice').textContent='Enter the invitation code.';return}
 $('requestAccess').disabled=true
 const name=$('who').value
 try{
  const result=await request('/membership/requests',{code,name})
  pendingApplication={id:result.id,key:result.api_key,name}
  sessionStorage.setItem(applicationKey,JSON.stringify(pendingApplication))
  $('enrollmentCode').value='';$('notice').textContent=''
  showApplication('Waiting for a coordinator to review your request.')
 }catch(err){
  $('requestAccess').disabled=false
  $('notice').textContent=err.message
 }
}
$('enrollmentCode').onkeydown=event=>{
 if(event.key==='Enter'&&!event.isComposing){event.preventDefault();$('requestAccess').click()}
}
$('forgetRequest').onclick=clearApplication
$('checkAccess').onclick=async()=>{
 const application=pendingApplication
 if(!application)return
 $('checkAccess').disabled=true
 try{
  const result=await request('/membership/requests/'+application.id+'/status',{api_key:application.key})
  if(pendingApplication!==application)return
  if(result.state==='approved'){
   id=result.sandbox_id;nameTag=application.name;memberKey=application.key;owner=null
   clearApplication()
   openRoom()
   return
  }
  showApplication(result.state==='requested'?'Waiting for a coordinator to review your request.':'Request '+result.state+'.')
 }catch(err){
  if(pendingApplication===application)$('pendingState').textContent=err.message
 }finally{$('checkAccess').disabled=false}
}

async function membershipRequests(){
 const list=$('membershipList')
 const requests=await (await api('/membership/requests')).json()
 list.replaceChildren()
 if(!requests.length)list.textContent='No pending requests.'
 for(const item of requests){
  const row=element('div')
  row.className='row'
  const role=element('select')
  role.setAttribute('aria-label','Role for '+item.name)
  role.append(new Option('Worker','worker'),new Option('Observer','observer'))
  const approve=element('button','Approve'),reject=element('button','Reject')
  async function decide(action){
   approve.disabled=reject.disabled=true
   try{
    await membershipPost('/membership/requests/'+item.id,{action,role:role.value})
    await membershipRequests()
   }catch(err){
    $('membershipError').textContent=err.message
    approve.disabled=reject.disabled=false
   }
  }
  approve.onclick=()=>decide('approve')
  reject.onclick=()=>decide('reject')
  row.append(element('strong',item.name),role,approve,reject)
  list.append(row)
 }
}
async function membershipPost(path,body,headers={}){
 return (await api(path,{method:'POST',headers:{'Content-Type':'application/json',...headers},body:JSON.stringify(body)})).json()
}
function refreshMembership(){
 $('membershipError').textContent=''
 membershipRequests().catch(err=>$('membershipError').textContent=err.message)
}
$('membershipReview').onclick=()=>{
 $('membershipInvite').hidden=!owner
 $('copyMembershipCode').hidden=!invitationCode
 $('membershipDesk').showModal()
 refreshMembership()
}
$('reloadMembership').onclick=refreshMembership
$('exitMembership').onclick=()=>$('membershipDesk').close()
$('copyMembershipCode').onclick=async()=>{
 try{
  await navigator.clipboard.writeText(invitationCode)
  $('membershipError').textContent='Invitation code copied.'
 }catch{$('membershipError').textContent='Allow clipboard access and retry.'}
}
$('rotateMembershipCode').onclick=async()=>{
 if(!confirm('Replace the invitation code and reject pending requests?'))return
 try{
  const result=await membershipPost('/membership/invitation',{}, {'X-Owner':owner})
  invitationCode=result.invitation_code
  $('copyMembershipCode').hidden=false
  refreshMembership()
 }catch(err){$('membershipError').textContent=err.message}
}

window.addEventListener('DOMContentLoaded',()=>{
 showRecent()
 pendingApplication=stored(sessionStorage,applicationKey,null)
 showApplication('Check the current status of your request.')
 const active=stored(sessionStorage,activeKey,null)
 if(active)resumeRoom(active)
})
