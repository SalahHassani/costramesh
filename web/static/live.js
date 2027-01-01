// The panel beside the chat: the plan with its state, and what is recorded about each
// agent. It is read again from the server, so a reload or a restart shows the same.
const liveBox=$('liveBox')
liveBox.open=matchMedia('(min-width:761px)').matches
const LIVE_STATES={waiting:'Waiting',running:'Running',quiet:'No sign of life',working:'Working',paused:'Paused',blocked:'Blocked',completed:'Finished',accepted:'Accepted',failed:'Failed',cancelled:'Cancelled'}
const clock=at=>new Date(at).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})
let shownLive=''
async function refreshLive(){
 const r=await fetch('/live',{headers:{Authorization:authorization}})
 if(!r.ok)return
 const text=await r.text()
 if(text===shownLive)return
 shownLive=text
 const {plan,agents}=JSON.parse(text)
 const line=(tag,words,className)=>{const node=document.createElement(tag);node.textContent=visible(words);if(className)node.className=className;return node}
 const steps=document.createElement('ol')
 for(const step of plan){
  const item=line('li',(step.role?step.role+': ':'')+step.title+' · '+LIVE_STATES[step.accepted?'accepted':step.state]+(step.who?' · '+step.who:''))
  if(step.result)item.append(line('small',step.result))
  steps.append(item)
 }
 const cards=agents.map(agent=>{
  const card=line('div','','card')
  card.append(line('strong',agent.name+(agent.role?' · '+agent.role:'')))
  card.append(line('div',LIVE_STATES[agent.state]+(agent.step?': '+agent.step:'')))
  if(agent.note){
   card.append(line('small','Reported by the agent at '+clock(agent.note.at)),line('div',agent.note.text))
  }
  if(agent.files.length)card.append(line('small','Files: '+agent.files.join(', ')))
  if(agent.tools.length)card.append(line('small','Tools: '+agent.tools.join(', ')))
  if(agent.checks.length)card.append(line('small','Checks: '+agent.checks.map(c=>c.name+' '+c.result).join(', ')))
  if(agent.tokens)card.append(line('small','Tokens: '+agent.tokens.toLocaleString()))
  return card
 })
 $('liveBody').replaceChildren(...plan.length?[line('h3','Plan'),steps]:[],...cards)
 $('live').hidden=!plan.length&&!agents.length
}
setInterval(()=>{if(authorization&&!document.hidden&&!$('room').hidden)refreshLive().catch(()=>{})},4000)
