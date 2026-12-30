// "Add an agent": two choices, one line to copy, and the steps as they happen.
let connectTimer=0
$('addAgent').onclick=()=>{
 $('connectForm').hidden=false;$('connectLine').hidden=true;$('connectError').textContent=''
 for(const input of $('connectForm').elements.can)input.disabled=input.value!=='chat'&&!protectedRoom
 $('tasksNeed').hidden=protectedRoom
 $('connectForm').elements.can.value='chat'
 $('connectAgent').showModal()
}
$('exitConnect').onclick=()=>$('connectAgent').close()
$('connectAgent').onclose=()=>{clearInterval(connectTimer);$('connectCommand').textContent=''}
$('connectForm').onchange=e=>{if(e.target.name==='tool')$('agentName').value=e.target.value==='codex'?'codex':'claude'}
$('connectForm').onsubmit=async e=>{
 e.preventDefault()
 const form=$('connectForm').elements
 const r=await fetch('/connect',{method:'POST',headers:{Authorization:authorization,'Content-Type':'application/json','X-Owner':owner||''},
  body:JSON.stringify({name:$('agentName').value,tool:form.tool.value,can:form.can.value,about:$('agentAbout').value})})
 const made=await r.json()
 if(!r.ok){$('connectError').textContent=typeof made.detail==='string'?made.detail:'Check the name and try again.';return}
 $('connectError').textContent='';$('connectForm').hidden=true;$('connectLine').hidden=false
 $('connectCommand').textContent=made.command;$('connectAgain').textContent=made.again;$('connectPackaged').textContent=made.packaged
 $('copyConnect').textContent='Copy'
 clearInterval(connectTimer)
 const show=async()=>{
  const answer=await fetch('/connect/'+made.id,{headers:{Authorization:authorization}})
  if(!answer.ok)return
  const s=await answer.json(),at=s.steps.indexOf(s.step)
  $('connectSteps').replaceChildren(...['Code used','Tool found','Signed in','Connected'].map((label,i)=>{
   const item=document.createElement('li')
   item.textContent=label
   item.className=i<at?'done':i===at?(s.problem?'bad':'now'):''
   return item
  }))
  $('connectError').textContent=s.problem||(s.expired?'The code expired. Close this and get a new one.':'')
  if(at===4||s.expired)clearInterval(connectTimer)
 }
 show();connectTimer=setInterval(show,1500)
}
$('copyConnect').onclick=async()=>{
 try{await navigator.clipboard.writeText($('connectCommand').textContent);$('copyConnect').textContent='Copied'}
 catch{getSelection().selectAllChildren($('connectCommand'))}
}
