// Three places: Chat, Work and Review. Everything else waits under Advanced.
const PLACES=['chat','work','review']
const waitingFor={}
function showPlace(name){
 for(const place of PLACES){
  const tab=$('tab'+place),on=place===name
  tab.setAttribute('aria-selected',on);tab.tabIndex=on?0:-1
 }
 $('work').dataset.place=name
}
for(const place of PLACES)$('tab'+place).onclick=()=>showPlace(place)
// Arrow keys move between the places, as in any row of tabs.
$('places').onkeydown=e=>{
 const at=PLACES.indexOf(e.target.dataset.place)
 const to={ArrowRight:at+1,ArrowLeft:at-1+PLACES.length,Home:0,End:PLACES.length-1}[e.key]
 if(at<0||to===undefined)return
 e.preventDefault()
 const place=PLACES[to%PLACES.length]
 showPlace(place);$('tab'+place).focus()
}
// The number on the Review tab: results and file requests that this person may decide on.
function countWaiting(kind,count){
 waitingFor[kind]=count
 const total=Object.values(waitingFor).reduce((a,b)=>a+b,0)
 $('reviewCount').textContent=total;$('reviewCount').hidden=!total
}
function showWaiting(items){
 const ready=items.filter(item=>item.status==='review'&&item.actions.includes('approve'))
 $('waiting').replaceChildren(...ready.map(taskCard))
 if(!ready.length){
  const none=document.createElement('p')
  none.textContent='Nothing is waiting for your review of a task.'
  $('waiting').append(none)
 }
 countWaiting('tasks',ready.length)
}

// Agreements above the chat, and tasks that agents suggest, in Review. All of it is text
// that agents wrote, so hidden characters are written out.
async function refreshTeam(){
 const read=async path=>{const r=await fetch(path,{headers:{Authorization:authorization}});return r.ok?r.json():[]}
 const [agreed,suggested]=await Promise.all([read('/agreements'),read('/suggestions')])
 const make=(tag,text,className)=>{const node=document.createElement(tag);node.textContent=text;if(className)node.className=className;return node}
 $('agreements').replaceChildren(...agreed.map(a=>{
  const box=document.createElement('details')
  box.append(make('summary','Agreement: '+visible(a.topic)+' · revision '+a.revision+' · agreed by '+a.agreed.join(', ')),make('pre',visible(a.text)))
  return box
 }))
 $('agreements').hidden=!agreed.length
 // What was agreed is also what a result is read against.
 $('reviewAgreements').replaceChildren(...$('agreements').cloneNode(true).children)
 $('suggestions').replaceChildren(...suggested.map(entry=>{
  const card=make('div','','card'),boxes=[]
  card.append(make('strong',entry.actor+' suggests '+entry.items.length+(entry.items.length===1?' task':' tasks')))
  for(const item of entry.items){
   const label=make('label','','suggested'),box=document.createElement('input')
   box.type='checkbox';box.checked=true;boxes.push(box)
   label.append(box,' '+(item.role?visible(item.role)+': ':'')+visible(item.title)+(item.doer?' → '+visible(item.doer):''))
   card.append(label)
  }
  if(mayRename){
   const decide=async accept=>{
    const r=await fetch('/suggestions/'+entry.id,{method:'POST',headers:{Authorization:authorization,'Content-Type':'application/json'},body:JSON.stringify({accept})})
    if(!r.ok)$('roomError').textContent='That was not saved.'
    else sayInChat('@'+entry.actor+' '+(accept.length?'I added '+accept.length+' of your '+entry.items.length+' suggested tasks. See tasks().':'I added none of the tasks you suggested.'))
    refreshTeam().catch(report)
   }
   const add=make('button','Add the ticked tasks','primary'),none=make('button','Add none')
   add.onclick=()=>decide(boxes.flatMap((box,i)=>box.checked?[i]:[]))
   none.onclick=()=>decide([])
   card.append(add,none)
  }
  return card
 }))
 countWaiting('suggestions',mayRename?suggested.length:0)
 await refreshGoalCheck()
 await refreshPlan()
 showLatestResult();showNow().catch(report)
}

// Questions that a planner has about an unclear goal, above the chat and in Review. An
// open question is drawn once, so that what someone types stays.
let shownGoalCheck=''
async function refreshGoalCheck(){
 const r=await fetch('/plan/goal-check',{headers:{Authorization:authorization}})
 const [latest]=r.ok?await r.json():[]
 const key=latest?sandboxTitle+':'+latest.mission_revision+':'+latest.state+':'+mayRename:''
 if(key===shownGoalCheck)return
 shownGoalCheck=key
 for(const id of ['goalCheck','reviewGoalCheck'])$(id).replaceChildren(...latest?[goalCard(latest,id)]:[])
 $('goalCheck').hidden=!latest
 countWaiting('goal',latest&&latest.state==='waiting'&&mayRename?1:0)
 showStartCards()
}
function goalCard(check,where){
 const make=(tag,text,className)=>{const node=document.createElement(tag);node.textContent=text;if(className)node.className=className;return node}
 const open=check.state==='waiting'
 const card=make(open?'div':'details','','card')
 card.append(make(open?'strong':'summary',visible(check.author)+(open?' asks about the goal':check.state==='answered'?' · what you answered about the goal':' · what was assumed about the goal')))
 const fields=check.questions.map((question,i)=>{
  if(!open)return card.append(make('p',visible(question)+' — '+visible(check.answers?.[i]||'not answered'))),null
  const label=make('label',visible(question)),input=document.createElement('input')
  input.maxLength=2000;input.id=where+'answer'+i;label.htmlFor=input.id
  card.append(label,input)
  return input
 })
 if(check.assumptions.length){
  card.append(make('p',open?'If you go on without answering, it assumes:':'Assumed:'))
  const list=document.createElement('ul')
  list.append(...check.assumptions.map(text=>make('li',visible(text))))
  card.append(list)
 }
 if(open&&mayRename){
  const send=async body=>{
   const r=await fetch('/plan/goal-check/'+check.mission_revision,{method:'POST',headers:{Authorization:authorization,'Content-Type':'application/json'},body:JSON.stringify(body)})
   if(!r.ok)$('roomError').textContent='That was not saved.'
   else sayInChat(('@'+check.author+' About the goal: '+(body.assume?'go on with your assumptions.':check.questions.map((q,i)=>q+' Answer: '+(body.answers[i]?.trim()||'none')).join(' '))).slice(0,4000))
   shownGoalCheck='';refreshGoalCheck().catch(report)
  }
  const answer=make('button','Send answers','primary'),go=make('button','Go on with these assumptions')
  answer.onclick=()=>send({answers:fields.map(field=>field.value)})
  go.onclick=()=>send({assume:true})
  card.append(answer,go)
 }
 return card
}
// A planner's question changes no task, so the page asks for it now and then.
setInterval(()=>{if(authorization&&!document.hidden&&!$('room').hidden)refreshGoalCheck().then(refreshPlan).catch(()=>{})},5000)

// Plan the work: one button after the goal, the plan to accept, and who has which task.
const say=(tag,text,className)=>{const node=document.createElement(tag);node.textContent=text;if(className)node.className=className;return node}
const call=async(path,body)=>{
 const r=await fetch(path,{method:body?'POST':'GET',headers:{Authorization:authorization,'Content-Type':'application/json'},body:body&&JSON.stringify(body)})
 const made=await r.json()
 if(!r.ok)throw Error(typeof made.detail==='string'?made.detail:'That was not saved.')
 return made
}
let shownPlan=''
async function refreshPlan(){
 const read=path=>call(path).catch(()=>null)
 const [mission,proposals,team]=await Promise.all([read('/plan/mission'),read('/plan/proposals'),read('/plan/team')])
 if(!mission||!team)return
 const pending=(proposals||[]).filter(p=>p.state==='pending')
 const key=JSON.stringify([mission.revision,pending.map(p=>p.id),team,mayRename,currentTasks.length,waitingFor.goal])
 if(key===shownPlan)return
 shownPlan=key
 const ask=mayRename&&mission.objective&&!currentTasks.length&&!pending.length&&!waitingFor.goal
 $('planWork').replaceChildren(...ask?[planCard()]:[])
 $('planWork').hidden=!ask
 $('reviewPlans').replaceChildren(...pending.map(proposalCard))
 countWaiting('plans',mayRename?pending.length:0)
 $('teamPlan').replaceChildren(...teamList(team))
 $('teamPlan').hidden=!team.tasks.length
}
function planCard(){
 const card=say('div','','card'),said=say('small','')
 said.setAttribute('role','status')
 card.append(say('strong','Have the team plan this goal'))
 const choice=[['ask','Ask me before starting'],['self','Start by itself']].map(([value,text],i)=>{
  const label=say('label',''),input=document.createElement('input')
  input.type='radio';input.name='planStart';input.value=value;input.checked=!i
  label.append(input,' '+text);card.append(label)
  return input
 })
 card.append(say('small','By itself, agents start on the plan within your limits. You still accept the result.'))
 const button=say('button','Plan the work','primary')
 button.onclick=async()=>{
  button.disabled=true
  try{
   const found=await call('/plan/work',{start:choice.find(c=>c.checked).value})
   if(found.message){
    $('body').value=found.message;$('composer').requestSubmit()
    said.textContent='Asked '+visible(found.planner)+' for a plan. '+(found.note||'')
   }else if(confirm('This sends the goal to the model service of '+found.planner+'. Continue?')){
    await call('/runtime/plans',{planner:found.native,key:crypto.randomUUID(),allow_provider:true,auto_accept:found.mode==='automatic'})
    said.textContent='Asked '+visible(found.planner)+' for a plan.'
   }
  }catch(e){said.textContent=e.message}
  button.disabled=false
 }
 card.append(button,said)
 return card
}
function proposalCard(proposal){
 const card=say('div','','card')
 card.append(say('strong',visible(proposal.author)+' proposes a plan'),say('p',visible(proposal.rationale)))
 const list=document.createElement('ol')
 list.append(...proposal.tasks.map(task=>say('li',(task.role?visible(task.role)+': ':'')+visible(task.title))))
 card.append(list)
 if(mayRename)for(const [action,text] of [['accept','Accept the plan'],['reject','Reject']]){
  const button=say('button',text,action==='accept'?'primary':'')
  button.onclick=()=>call('/plan/proposals/'+proposal.id,{action}).then(refreshPlan).catch(report)
  card.append(button)
 }
 return card
}
function teamList(team){
 if(!team.tasks.length)return []
 const parts=[say('h3','Who does what'),...team.notes.map(note=>say('p',visible(note),'notice'))]
 const names=new Map(team.tasks.filter(t=>t.agent).map(t=>[t.agent,t.name]))
 for(const task of team.tasks){
  const row=say('div','','row')
  row.append(say('span',visible(task.role)+': '+visible(task.title)+' · '+visible(task.name||'nobody yet')))
  if(mayRename&&['waiting','blocked'].includes(task.status)&&names.size){
   const pick=document.createElement('select')
   pick.setAttribute('aria-label','Move '+visible(task.title))
   pick.append(new Option('Move to…',''),...[...names].map(([id,name])=>new Option(visible(name),id)),new Option('Me','me'))
   pick.onchange=()=>call('/plan/tasks/'+task.key+'/move',pick.value==='me'?{person:nameTag}:{agent:pick.value}).then(refreshPlan).catch(report)
   row.append(pick)
  }
  parts.push(row)
 }
 return parts
}
