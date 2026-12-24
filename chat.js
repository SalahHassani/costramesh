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
 $('chatDaily').textContent=s.daily_limit?s.daily_used+' of '+s.daily_limit+' today':''
 const person=canWrite
 pick.disabled=$('chatLimit').disabled=!person
 if(!person)$('chatStop').disabled=true
}
function chatMode(value){
 const [mode,only]=value.split(':')
 return chatPost('/chat/settings',{mode,only})
}
$('chatMode').onchange=e=>chatMode(e.target.value)
$('chatLimit').onchange=e=>{const limit=Number(e.target.value);if(limit>=1&&limit<=20)chatPost('/chat/settings',{limit})}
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
