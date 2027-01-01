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
 showLatestResult();showNow().catch(report)
}
