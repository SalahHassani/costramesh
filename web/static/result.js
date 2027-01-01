// One card for a handed-in result: what was asked, the exact files, what changed, who says
// what was checked and who did what. Files of others are only shown as text or pictures.
function resultNode(tag,text,className){
 const node=document.createElement(tag)
 if(text!==undefined)node.textContent=text
 if(className)node.className=className
 return node
}
async function authorized(path){
 const r=await fetch(path,{headers:{Authorization:authorization}})
 if(!r.ok)throw Error('The result could not be read.')
 return r
}
function showHandIn(card,handed,task){
 for(const file of handed.files)card.append(button(visible(file.name)+' · version '+file.version,()=>download(file).catch(report)))
 for(const check of handed.checks)card.append(resultNode('div','Said by '+handed.actor+' · '+visible(check.name)+': '+check.result))
 if(!handed.checks.length)card.append(resultNode('div','No check was reported.'))
 const box=resultNode('details'),body=resultNode('div')
 box.append(resultNode('summary','Look at the result'),body)
 box.ontoggle=()=>{if(box.open&&!body.childElementCount)fillResult(body,task).catch(report)}
 card.append(box)
}
async function fillResult(body,task){
 const found=await (await authorized('/results/'+task)).json()
 const heading=text=>body.append(resultNode('h4',text))
 heading('Asked');body.append(resultNode('p',visible(found.asked||found.task)))
 for(const file of found.files){
  heading(visible(file.name)+' · version '+file.version)
  if(file.image){
   const image=resultNode('img')
   image.alt=visible(file.name)
   // Only these picture types. An SVG can hold script, so it is never one of them.
   const blob=await (await authorized('/files/'+file.id+'/'+file.version)).blob()
   image.src=URL.createObjectURL(blob);image.onload=()=>URL.revokeObjectURL(image.src)
   body.append(image)
  }else if(file.text!==undefined){
   if(file.diff){
    body.append(resultNode('small','Changed from version '+(file.version-1)+(file.diff_cut?' · shortened, download the file to see all':'')),resultNode('pre',visible(file.diff)))
   }
   body.append(resultNode('pre',visible(file.text)+(file.cut?'\n… shortened, download the file to see all':'')))
  }else body.append(resultNode('p','No preview. Download the file.'))
 }
 heading('Who did what')
 const did=resultNode('ul')
 did.append(...found.who.map(step=>resultNode('li',step.name+' · '+step.did+' · '+new Date(step.at).toLocaleTimeString())))
 body.append(did)
 if(found.files.length>1)body.append(button('Download all',async()=>{for(const file of found.files)await download(file).catch(report)}))
}
// The newest result is also in the chat, where the goal was asked.
let shownResult=''
function showLatestResult(){
 const item=(currentTasks||[]).find(task=>task.hand_in&&['review','done'].includes(task.status))
 const box=$('latestResult'),key=item?item.id+':'+item.revision:''
 if(key===shownResult)return
 shownResult=key;box.hidden=!item
 showStartCards()
 if(!item)return box.replaceChildren()
 const card=resultNode('div',undefined,'card')
 card.append(resultNode('strong',(item.status==='done'?'Accepted result: ':'Result to review: ')+visible(item.title)),resultNode('div',visible(item.result)))
 showHandIn(card,item.hand_in,item.id)
 if(item.actions.includes('approve'))card.append(button('Accept',()=>choose('approve',item)),button('Ask for a change',()=>choose('revise',item)))
 box.replaceChildren(card)
}
async function showNow(){
 const working=await (await authorized('/now')).json()
 const parts=working.map(item=>item.name+': '+visible(item.task)+' since '+new Date(item.since).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})+(item.silent?' (no sign for 2 minutes)':''))
 const yours=Object.values(waitingFor).reduce((a,b)=>a+b,0)
 if(yours)parts.push(yours+(yours===1?' thing waits':' things wait')+' for you in Review')
 $('nowLine').textContent=parts.length?'Now · '+parts.join(' · '):''
 $('nowLine').hidden=!parts.length
}
// Silence is also news, so the line is looked at again without one.
setInterval(()=>{if(authorization&&!document.hidden&&!$('room').hidden)showNow().catch(()=>{})},30000)
