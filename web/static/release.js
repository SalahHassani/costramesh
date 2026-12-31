const statusLink=document.getElementById('ready')
fetch('/ready',{cache:'no-store',signal:AbortSignal.timeout(6000)}).then(async response=>{
 if(!response.ok)throw Error()
 const state=await response.json()
 if(!state.ready)throw Error()
 statusLink.textContent='●  Storage ready · Schema '+state.schema
 statusLink.className='ok'
}).catch(()=>{statusLink.textContent='Readiness unavailable';statusLink.className='bad'})
