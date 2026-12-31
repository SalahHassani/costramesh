// Passkeys: sign in, "My devices", and a second look before risky actions.
const CONFIRM='Confirm with your passkey.'
const rawFetch=window.fetch.bind(window)
async function passApi(path,method,data){
 const r=await rawFetch(path,{method,headers:{'Content-Type':'application/json',...(authorization?{Authorization:authorization}:{})},body:data&&JSON.stringify(data)})
 const answer=await r.json()
 if(!r.ok)throw Error(typeof answer.detail==='string'?answer.detail:'That did not work.')
 return answer
}
async function signed(options){
 return (await navigator.credentials.get({publicKey:PublicKeyCredential.parseRequestOptionsFromJSON(options)})).toJSON()
}
async function confirmPasskey(){
 const options=await passApi('/passkeys/confirm/options','POST',{})
 await passApi('/passkeys/confirm/verify','POST',{credential:await signed(options)})
}
// A refused risky action asks for the passkey and is sent once more.
window.fetch=async(path,init)=>{
 const r=await rawFetch(path,init)
 if(r.status!==403||!authorization)return r
 const answer=await r.clone().json().catch(()=>({}))
 if(answer.detail!==CONFIRM)return r
 try{await confirmPasskey()}catch{return r}
 // Closing a sandbox is proven by the session, not only by the owner token.
 return rawFetch(path,{...init,headers:{...init.headers,Authorization:authorization}})
}
const passkeyReady=()=>window.PublicKeyCredential&&'parseRequestOptionsFromJSON' in PublicKeyCredential
function showSignIn(){
 const on=passkeyReady()&&$('security').value==='key'&&$('who').value.trim()&&$('invite').value.trim()
 $('passkeyJoin').hidden=$('recoveryPanel').hidden=!on
}
$('entry').addEventListener('input',showSignIn)
$('entry').addEventListener('change',showSignIn)
function enter(token){
 nameTag=$('who').value.trim();id=$('invite').value.trim();owner=null;memberKey=token
 openRoom()
}
const who=()=>({sandbox_id:$('invite').value.trim(),name:$('who').value.trim()})
$('passkeyJoin').onclick=async()=>{
 $('notice').textContent=''
 try{
  const options=await passApi('/passkeys/login/options','POST',who())
  const found=await passApi('/passkeys/login/verify','POST',{...who(),credential:await signed(options)})
  enter(found.api_key)
 }catch(err){$('notice').textContent=err.name==='NotAllowedError'?'The passkey was cancelled.':err.message}
}
$('recoveryJoin').onclick=async()=>{
 $('notice').textContent=''
 try{enter((await passApi('/passkeys/recover','POST',{...who(),code:$('recoveryCode').value})).api_key);$('recoveryCode').value=''}
 catch(err){$('notice').textContent=err.message}
}
function entryRow(text,label,action){
 const row=document.createElement('div'),name=document.createElement('span'),b=document.createElement('button')
 row.className='deviceRow';name.textContent=text;b.type='button';b.textContent=label
 b.onclick=async()=>{try{await action();await showDevices()}catch(err){$('devicesError').textContent=err.message}}
 row.append(name,b)
 return row
}
async function showDevices(){
 const found=await passApi('/passkeys/devices','GET')
 const when=t=>t?new Date(t).toLocaleString():'never used'
 $('passkeyList').replaceChildren(...found.passkeys.map(p=>entryRow(p.label+' · passkey · '+when(p.used),'Remove',async()=>{await confirmPasskey();await passApi('/passkeys/'+p.id,'DELETE')})))
 $('sessionList').replaceChildren(...found.sessions.map(s=>entryRow((s.this?'This browser · ':'')+s.browser.slice(0,60)+' · '+when(s.used),'Sign out',async()=>{
  await passApi('/passkeys/sessions/'+s.id,'DELETE')
  if(s.this){forgetActiveRoom();location.reload()}
 })))
 if(!found.sessions.length)$('sessionList').textContent='No passkey sign-ins.'
}
$('myDevices').onclick=()=>{
 $('devicesError').textContent='';$('recoveryShow').hidden=true
 const local=location.hostname!=='127.0.0.1'&&passkeyReady()
 $('addPasskey').disabled=!local
 $('devicesHint').textContent=local?'A passkey signs you in with your fingerprint, face or device PIN.':'Passkeys need the address localhost or HTTPS. Open this page on localhost.'
 $('devices').showModal()
 showDevices().catch(err=>{$('devicesError').textContent=err.message})
}
$('exitDevices').onclick=()=>$('devices').close()
$('devices').onclose=()=>{$('recoveryCodes').textContent=''}
$('addPasskey').onclick=async()=>{
 $('devicesError').textContent=''
 try{
  let options
  try{options=await passApi('/passkeys/register/options','POST',{})}
  catch(err){if(err.message!==CONFIRM)throw err;await confirmPasskey();options=await passApi('/passkeys/register/options','POST',{})}
  const made=await navigator.credentials.create({publicKey:PublicKeyCredential.parseCreationOptionsFromJSON(options)})
  const done=await passApi('/passkeys/register/verify','POST',{credential:made.toJSON(),label:$('passkeyLabel').value||'Passkey'})
  if(done.recovery_codes.length){$('recoveryCodes').textContent=done.recovery_codes.join('\n');$('recoveryShow').hidden=false}
  // From now on this browser keeps a short session and not the long key.
  const login={sandbox_id:id,name:nameTag}
  const again=await passApi('/passkeys/login/options','POST',login)
  memberKey=(await passApi('/passkeys/login/verify','POST',{...login,credential:await signed(again)})).api_key
  keepForRefresh()
  if($('rememberAccess').checked)rememberRoom()
  socket.close()
  await new Promise(ok=>window.addEventListener('mesh-office-connected',ok,{once:true}))
  await showDevices()
 }catch(err){$('devicesError').textContent=err.name==='NotAllowedError'?'The passkey was cancelled.':err.message}
}
