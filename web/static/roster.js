// Agent cards, "why no answer", and tasks made from a message.
let crew=[],rosterBusy=false,draftFrom=0
const STATES={ready:'Ready',busy:'Busy',offline:'Offline'}
async function chatGet(path){
 const r=await fetch(path,{headers:{Authorization:authorization}})
 return r.ok?r.json():null
}
async function refreshRoster(){
 if(rosterBusy||!authorization)return
 rosterBusy=true
 try{
  const found=await chatGet('/chat/agents')
  if(found){crew=found.agents;renderRoster();showStartCards();renderWhy(found.why)}
  const tasks=protectedRoom&&await chatGet('/chat/tasks')
  if(tasks)renderChips(tasks)
 }finally{rosterBusy=false}
}
function renderRoster(){
 $('roster').replaceChildren(...crew.map(a=>{
  const card=document.createElement('div'),member=members.find(m=>m.name===a.name),state=document.createElement('span')
  const name=member?badge(member):document.createElement('b')
  card.className='agentCard'
  card.style.setProperty('--hue',hueOf(a.name))
  name.textContent=a.name
  state.className='state '+a.state
  state.textContent=STATES[a.state]
  card.append(name,state)
  for(const can of [a.chat&&'Chat',a.tasks&&'Tasks'].filter(Boolean)){
   const tag=document.createElement('small')
   tag.textContent=can
   card.append(tag)
  }
  if(a.tasks&&a.contained===false){const p=document.createElement('p');p.textContent='Tasks run as you, without a container.';card.append(p)}
  if(a.tasks&&!$('addAgent').hidden)card.append(rightPicker(a))
  if(a.problem){const p=document.createElement('p');p.textContent=a.problem;card.append(p)}
  return card
 }))
 hideTwins()
}
// An agent with a card is not listed a second time below it.
function hideTwins(){
 for(const row of $('people').children)row.hidden=crew.some(a=>a.name===row.dataset.name)
}
function renderWhy(why,offer){
 const line=$('whyNot')
 line.hidden=!why
 if(!why)return
 $('whyText').textContent=why.reason
 const fix=$('whyFix')
 const fixes={everyone:['Let agents answer',()=>chatMode('everyone')],write:['Write a message',()=>$('body').focus()],
  add:['Add an agent',()=>$('addAgent').click()],connect:['Show how to connect',()=>showConnect(why.agent)],
  limit:['Change the limit',()=>$('chatDailyLimit').focus()],
  task:['Give it a task',()=>openDraft(0,$('body').value,why.agent)]}
 const [label,act]=fixes[why.fix]
 fix.textContent=label
 fix.hidden=why.fix==='add'&&$('addAgent').hidden
 fix.onclick=act
}
function showConnect(name){
 $('addAgent').click()
 if(name)$('agentName').value=name
}
// Writing to an agent that only takes tasks says so at once, before the message is sent.
function checkTaskOnly(text){
 const only=crew.find(a=>a.tasks&&!a.chat&&new RegExp('(?<![\\w-])@?'+a.name+'(?![\\w-])','i').test(text))
 if(only)renderWhy({reason:only.name+' takes tasks and does not chat.',fix:'task',agent:only.name})
}
$('body').addEventListener('input',()=>checkTaskOnly($('body').value))
function taskButton(line,text){
 const b=document.createElement('button')
 b.type='button';b.className='taskLine';b.textContent='Make this a task'
 b.onclick=()=>openDraft(Number(line.dataset.cursor),text)
 return b
}
function openDraft(message,text,name){
 const workers=crew.filter(a=>a.tasks)
 if(!workers.length){renderWhy({reason:'No agent takes tasks yet. Add one with Tasks or Both.',fix:'add'});return}
 draftFrom=message
 $('draftName').value=text.split('\n')[0].slice(0,200)
 $('draftText').value=text
 $('draftAgent').replaceChildren(...workers.map(a=>new Option(a.name+' ('+STATES[a.state]+')',a.tasks)))
 const wanted=workers.find(a=>a.name===name)
 if(wanted)$('draftAgent').value=wanted.tasks
 $('draftError').textContent=''
 $('taskDraft').showModal()
}
async function taskSend(path,method,data){
 const r=await fetch(path,{method,headers:{Authorization:authorization,'Content-Type':'application/json'},body:data&&JSON.stringify(data)})
 const answer=await r.json()
 if(!r.ok)throw Error(typeof answer.detail==='string'?answer.detail:'The task was not started.')
 return answer
}
$('draftForm').onsubmit=async e=>{
 e.preventDefault()
 const key='chat-'+crypto.randomUUID().slice(0,8),agent=$('draftAgent').value
 const name=$('draftAgent').selectedOptions[0].text.split(' (')[0]
 try{
  if(!await chatGet('/plan/mission'))await taskSend('/plan/mission','PUT',{revision:0,objective:$('draftName').value})
  await taskSend('/plan/tasks','PUT',{key,title:$('draftName').value,instructions:$('draftText').value,
   criteria:'A person accepts the result.',assignee:agent})
  await taskSend('/runtime/runs','POST',{key,task:key,allow_provider:true,allow_unknown_cost:true})
  if(draftFrom)await taskSend('/chat/tasks','POST',{task:key,message:draftFrom,agent:name})
  $('taskDraft').close()
  refreshRoster()
 }catch(err){$('draftError').textContent=err.message}
}
function renderChips(tasks){
 const words={waiting:'waiting',ready:'waiting',running:'being worked on',completed:'result ready',failed:'failed',cancelled:'cancelled',blocked:'blocked'}
 for(const chip of $('feed').querySelectorAll('.taskChip'))chip.remove()
 for(const t of tasks){
  const line=$('feed').querySelector('article[data-cursor="'+t.message+'"]')
  if(!line)continue
  const chip=document.createElement('button')
  chip.type='button';chip.className='taskChip '+t.status
  chip.textContent='Task for '+t.agent+': '+(words[t.status]||t.status)
  chip.onclick=()=>$('openOffice').click()
  line.append(chip)
 }
}
window.addEventListener('mesh-office-connected',()=>setTimeout(refreshRoster,300))
setInterval(()=>{if(!document.hidden&&!$('room').hidden)refreshRoster()},5000)
// More rights only for an hour, and only when a person picks them.
function rightPicker(a){
 const pick=document.createElement('select')
 pick.className='rights'
 pick.setAttribute('aria-label','Give '+a.name+' one more right for an hour')
 pick.replaceChildren(new Option('+ Right for 1 hour',''),...[['task.plan','Plan tasks'],['task.delegate','Hand on tasks'],['task.review','Review'],['agent.message','Message agents'],['knowledge.publish','Publish findings']].map(([v,l])=>new Option(l,v)))
 pick.onchange=async()=>{
  if(!pick.value)return
  try{await taskSend('/agents/'+a.agent+'/grant','POST',{permission:pick.value,minutes:60});pick.options[0].text='Given for 1 hour'}
  catch(err){pick.options[0].text=err.message}
  pick.value=''
 }
 return pick
}
$('stopAll').onclick=async()=>{
 if(!confirm('Stop every agent now? Chat is set to Quiet, agents are paused and the mission is stopped.'))return
 try{await taskSend('/stop-all','POST');refreshRoster()}catch(err){report(err)}
}
