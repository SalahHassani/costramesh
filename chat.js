// The bar above the message box: who has the turn, how many are left, and the switch.
let chatState=null
async function chatPost(path,data){
 const r=await fetch(path,{method:'POST',headers:{Authorization:authorization,'Content-Type':'application/json'},body:JSON.stringify(data||{})})
 if(!r.ok)return report(Error('The chat setting was not changed.'))
 renderChat(await r.json())
}
function chatStatus(s){
 if(s.stopped)return 'Stopped. Write to start again.'
 if(s.holder)return s.holder+' is answering'
 if(s.mode==='quiet')return 'Quiet. Write @name to ask one agent.'
 if(s.note==='daily')return 'The chat limit of today is reached.'
 if(s.note==='nobody')return 'Nobody is there to answer.'
 if(s.used>=s.turn_limit)return 'Turn limit reached. Your turn.'
 return 'Your turn'
}
function renderChat(s){
 if(!s||!s.agents)return
 chatState=s
 const bar=$('chatBar')
 bar.hidden=!s.agents.length&&!s.only_agent
 $('turnText').textContent=chatStatus(s)
 $('turnBar').dataset.busy=s.holder?'yes':'no'
 $('turnDots').replaceChildren(...Array.from({length:s.turn_limit},(_,i)=>{
  const dot=document.createElement('i')
  if(i<s.used)dot.className='used'
  return dot
 }))
 $('turnDots').title=Math.max(0,s.turn_limit-s.used)+' of '+s.turn_limit+' agent turns left'
 $('turnDots').setAttribute('aria-label',$('turnDots').title)
 const only=s.only_agent&&!s.agents.includes(s.only_agent)?[...s.agents,s.only_agent]:s.agents
 const choices=[['everyone','Everyone'],...only.map(name=>['only:'+name,'Only '+name]),['quiet','Quiet']]
 const pick=$('chatMode'),want=s.mode==='only'?'only:'+s.only_agent:s.mode
 if(pick.dataset.choices!==JSON.stringify(choices)){
  pick.dataset.choices=JSON.stringify(choices)
  pick.replaceChildren(...choices.map(([value,label])=>new Option(label,value)))
 }
 if(document.activeElement!==pick)pick.value=want
 if(document.activeElement!==$('chatLimit'))$('chatLimit').value=s.turn_limit
 $('chatStop').disabled=!s.holder
 const meter=$('chatMeter')
 meter.max=Math.max(s.daily_limit,1);meter.high=meter.max*.8;meter.optimum=0;meter.value=s.day_used
 $('chatDaily').textContent=s.day_used+' of '+s.daily_limit+' replies today'
 meter.title=$('chatDaily').textContent+'. Token use of chat tools is unknown.'
 meter.setAttribute('aria-label',meter.title)
 if(document.activeElement!==$('chatDailyLimit'))$('chatDailyLimit').value=s.daily_limit
 const person=canWrite
 pick.disabled=$('chatLimit').disabled=$('chatDailyLimit').disabled=!person
 if(!person)$('chatStop').disabled=true
}
function chatMode(value){
 const [mode,only]=value.split(':')
 return chatPost('/chat/settings',{mode,only})
}
$('chatMode').onchange=e=>chatMode(e.target.value)
$('chatLimit').onchange=e=>{const limit=Number(e.target.value);if(limit>=1&&limit<=20)chatPost('/chat/settings',{limit})}
$('chatDailyLimit').onchange=e=>{const daily=Number(e.target.value);if(e.target.value&&daily>=0&&daily<=10000)chatPost('/chat/settings',{daily})}
$('chatStop').onclick=()=>chatPost('/chat/stop')
// "only Claude, please" offers the switch. The person confirms it with one click.
function suggestMode(text){
 const offer=$('chatOffer')
 offer.hidden=true
 if(!chatState)return
 const name=chatState.agents.find(a=>new RegExp('\\bonly\\s+@?'+a+'(?![\\w-])','i').test(text))
 if(!name)return
 offer.textContent='Switch to Only '+name
 offer.hidden=false
 offer.onclick=()=>{offer.hidden=true;chatMode('only:'+name)}
}

// Keys: warn before sending, remove afterwards. The server checks again in any case.
let allowSecret=null
function looksLikeKey(text){
 if(/(?<![A-Za-z0-9])(cm|cmw|cmi|cmc|cms)_[A-Za-z0-9_-]{20,}/.test(text))return 'own'
 return /-----BEGIN [A-Z ]*PRIVATE KEY|\b(sk|rk|pk)[-_](ant-|proj-|live_|test_)?[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{30,}|\bAKIA[A-Z0-9]{16}\b|\bxox[abprs]-[A-Za-z0-9-]{10,}/.test(text)?'other':null
}
function warnLeak(kind,text,message){
 if(text&&!$('body').value)$('body').value=text
 $('leakText').textContent=message||(kind==='own'?'This looks like a CostraMesh key. It was not sent.':'This looks like a password or key. It was not sent.')
 $('leakSend').hidden=kind==='own'
 $('leakWarning').hidden=false
}
$('leakKeep').onclick=()=>{$('leakWarning').hidden=true;$('body').focus()}
$('leakSend').onclick=()=>{allowSecret=$('body').value.trim();$('leakWarning').hidden=true;$('composer').requestSubmit()}
async function removeMessage(number){
 if(!confirm('Remove this message for everyone? Its text is deleted.'))return
 const r=await fetch('/messages/'+number+'/remove',{method:'POST',headers:{Authorization:authorization,'X-Owner':owner||''}})
 if(!r.ok)return report(Error('Only a coordinator can remove a message.'))
 const gone=await r.json(),line=$('feed').querySelector('article[data-cursor="'+number+'"]')
 if(!line)return
 line.textContent=gone.text
 line.className='removed'
}
function removeButton(line){
 const b=document.createElement('button')
 b.type='button';b.className='removeLine';b.textContent='Remove'
 b.setAttribute('aria-label','Remove this message')
 b.onclick=()=>removeMessage(line.dataset.cursor)
 return b
}
$('scanKeys').onclick=async()=>{
 const r=await fetch('/secrets/scan',{headers:{Authorization:authorization,'X-Owner':owner||''}})
 if(!r.ok){$('scanFound').textContent='Only a coordinator can look for leaked keys.';return}
 const found=await r.json()
 $('scanFound').replaceChildren(document.createTextNode(found.length?found.length+' message(s) seem to hold a key. Replace each key, then remove the message.':'No stored message seems to hold a key.'))
 for(const item of found){
  const b=document.createElement('button')
  b.type='button';b.textContent='Remove message from '+item.name
  b.onclick=async()=>{await removeMessage(item.cursor);$('scanKeys').click()}
  $('scanFound').append(b)
 }
}
