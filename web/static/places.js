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
