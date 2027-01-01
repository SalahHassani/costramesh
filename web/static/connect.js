// "Add an agent": two choices, one line to copy, and the steps as they happen.
let connectTimer=0
$('addAgent').onclick=()=>{
 $('connectForm').hidden=false;$('connectLine').hidden=$('connectByAddress').hidden=true;$('connectError').textContent=''
 // Only a member key joins by address, and only a protected sandbox has them.
 $('otherTool').hidden=!protectedRoom
 $('connectForm').elements.tool.value='claude-code';chooseTool()
 for(const input of $('connectForm').elements.can)input.disabled=input.value!=='chat'&&!protectedRoom
 $('tasksNeed').hidden=protectedRoom
 $('connectForm').elements.can.value='chat'
 $('connectAgent').showModal()
}
$('exitConnect').onclick=()=>$('connectAgent').close()
$('connectAgent').onclose=()=>{clearInterval(connectTimer)
 for(const name of ['connectCommand','mcpKey','mcpClaude','mcpCursor','mcpJson'])$(name).textContent=''
}
function chooseTool(){
 const other=$('connectForm').elements.tool.value==='other'
 $('canChoice').hidden=$('aboutLabel').hidden=$('agentAbout').hidden=other
 $('workChoice').hidden=other||$('connectForm').elements.can.value==='chat'
 $('connectGo').textContent=other?'Get the address and key':'Get the command'
}
$('connectForm').onchange=e=>{
 if(e.target.name==='can')$('workChoice').hidden=e.target.value==='chat'
 if(e.target.name!=='tool')return
 $('agentName').value={codex:'codex',other:'assistant'}[e.target.value]||'claude'
 chooseTool()
}
// A worker key of 7 days, and the settings that the makers of assistants ask for.
async function byAddress(){
 const name=$('agentName').value
 const r=await fetch('/keys',{method:'POST',headers:{Authorization:authorization,'Content-Type':'application/json','X-Owner':owner||''},body:JSON.stringify({name,role:'worker',human:false,hours:168})})
 const made=await r.json()
 if(!r.ok){$('connectError').textContent=typeof made.detail==='string'?made.detail:'Check the name and try again.';return}
 const url=location.origin+'/mcp',headers={Authorization:'Bearer '+made.api_key}
 const json=entry=>JSON.stringify({mcpServers:{costramesh:entry}},null,2)
 $('mcpAddress').textContent=url;$('mcpKey').textContent=made.api_key
 $('mcpClaude').textContent='claude mcp add --transport http costramesh '+url+' --header "Authorization: Bearer '+made.api_key+'"'
 $('mcpCursor').textContent=json({url,headers})
 $('mcpJson').textContent=json({type:'http',url,headers})
 $('connectError').textContent='';$('connectForm').hidden=true;$('connectByAddress').hidden=false
 refreshRoster()
}
$('connectForm').onsubmit=async e=>{
 e.preventDefault()
 const form=$('connectForm').elements
 if(form.tool.value==='other')return byAddress()
 const r=await fetch('/connect',{method:'POST',headers:{Authorization:authorization,'Content-Type':'application/json','X-Owner':owner||''},
  body:JSON.stringify({name:$('agentName').value,tool:form.tool.value,can:form.can.value,about:$('agentAbout').value,work:$('agentWork').value})})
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
