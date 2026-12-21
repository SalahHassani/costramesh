// The dialog holds only the current authenticated room's in-memory drafts.
const openCodeTask=(()=>{
 const desk=$('codeDesk'),body=$('codeBody'),error=$('codeError')
 let selected='',epoch=0
 const drafts=new Map()
 const read=async path=>(await api('/coding'+path)).json()
 const write=async(path,data)=>(await api('/coding/'+path,{
  method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)
 })).json()
 const warn=text=>{
  const el=element('div',text)
  el.className='warn'
  return el
 }
 function select(parent,label,options,value){
  const field=element('select','')
  field.setAttribute('aria-label',label)
  for(const [id,title] of options)field.add(new Option(title,id))
  if(options.some(([id])=>id===value))field.value=value
  parent.append(element('h3',label),field)
  return field
 }
 function action(parent,label,run,primary=false){
  const el=button(label,async()=>{
   const ticket=epoch
   el.disabled=true
   try{await run()}catch(e){
    if(ticket===epoch){error.textContent=e.message;desk.scrollTop=0}
   }finally{el.disabled=false}
  })
  if(primary)el.className='primary'
  parent.append(el)
  return el
 }
 function warnings(state,scope,skip){
  const covers=(s,p)=>s===p||(s.endsWith('/')&&p.startsWith(s))
  const notes=[]
  for(const c of state.claims){
   if(c.task===skip)continue
   if(covers(scope,c.scope)||covers(c.scope,scope)){
    notes.push(warn('Overlaps '+c.actor+' · '+c.scope))
    continue
   }
   for(const {caller,source,symbol} of state.dependencies){
    if((covers(scope,caller)&&covers(c.scope,source))||(covers(scope,source)&&covers(c.scope,caller)))
     notes.push(warn('Shared import with '+c.actor+' · '+caller+' uses '+source+' · '+symbol))
   }
  }
  for(const h of state.history)if(h.recent&&covers(scope,h.path))notes.push(warn('Recently edited by '+h.actor+' · '+h.path))
  return notes
 }
 function links(parent,deps){
  for(const d of deps){
   const text=d.caller+' → '+d.source+' · '+d.symbol
   parent.append(d.missing?warn('Missing definition · '+text):element('small',text))
  }
 }
 function download(change){
  const a=document.createElement('a')
  a.href=URL.createObjectURL(new Blob([change.diff],{type:'text/plain'}))
  a.download='notice-'+change.id.slice(0,8)+'.patch'
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),1000)
 }
 async function show(task='',history=''){
  if(!desk.open)desk.showModal()
  const ticket=++epoch
  error.textContent=''
  body.inert=true
  try{
   const state=await read('')
   if(ticket!==epoch)return
   const tasks=currentTasks.filter(t=>['active','review'].includes(t.status))
   const item=tasks.find(t=>t.id===task)||tasks[0]
   selected=item?.id||''
   const claim=state.claims.find(c=>c.task===selected)
   const cid=history||claim?.candidate
   const change=cid?await read('/changes/'+cid):null
   if(ticket!==epoch)return
   if(change&&change.current_head!==state.head)throw Error('Revision changed. Refresh code.')
   $('codeHead').textContent='Notice library · Revision '+state.head+' · Room fixture only · Submitted code never runs'
   const main=element('section',''),side=element('section','')
   body.replaceChildren(main,side)
   desk.scrollTop=0
   if(history)main.append(button('Back to tasks',()=>show(selected)))
   else if(!item)main.append(element('p','Create a task on the board and claim it to start editing.'))
   else{
    const picker=select(main,'Task',tasks.map(t=>[t.id,t.title+' · '+t.assignee]),selected)
    picker.onchange=()=>show(picker.value)
    const mine=item.assignee===nameTag&&item.status==='active'
    if(!claim&&mine){
     const scope=select(main,'File or module',state.scopes.map(s=>[s,s]),'notice/format.py')
     const hints=element('div','')
     main.append(hints)
     scope.onchange=()=>hints.replaceChildren(...warnings(state,scope.value))
     scope.onchange()
     action(main,'Claim scope',async()=>{
      await write('claim',{task:item.id,revision:item.revision,scope:scope.value})
      await show(item.id)
     },true)
    }else if(!claim)main.append(element('p','Waiting for an active assignee to claim a file.'))
    if(claim)main.append(...warnings(state,claim.scope,item.id))
    if(claim&&mine){
     const token={task:item.id,lease:claim.lease}
     const paths=Object.keys(state.files).filter(p=>p===claim.scope||p.startsWith(claim.scope))
     const file=select(main,'Edit file',paths.map(p=>[p,p]),change?.path)
     const form=element('div','')
     main.append(form)
     file.onchange=()=>{
      form.replaceChildren()
      const path=file.value,key=claim.lease+path
      const editor=element('textarea',''),check=document.createElement('input')
      const draft=drafts.get(key)
      editor.setAttribute('aria-label','Python source')
      editor.rows=7
      editor.spellcheck=false
      editor.value=draft?.text??(change?.path===path?change.text:state.files[path])
      editor.oninput=()=>drafts.set(key,{text:editor.value,base:state.files[path],previous:claim.candidate})
      check.type='checkbox'
      if(claim.changed.includes(path)||(draft&&(draft.base!==state.files[path]||draft.previous!==claim.candidate))){
       form.append(warn('Work changed. Compare the current file and your draft.'),element('pre',state.files[path]))
       const label=element('label',' I reconciled my draft with the latest changes')
       label.prepend(check)
       form.append(label)
      }
      form.append(editor)
      action(form,change?'Replace proposal':'Stage diff',async()=>{
       if(check.isConnected&&!check.checked)throw Error('Confirm reconciliation first.')
       await write('stage',{...token,path,text:editor.value,head:state.head,previous:claim.candidate,reconcile:check.checked})
       drafts.delete(key)
       await show(item.id)
      },true)
      action(form,'Release scope',async()=>{await write('release',token);await show(item.id)})
     }
     file.onchange()
    }
   }
   if(change){
    main.append(element('h3',change.path+' · '+change.actor),element('small',change.branch+' · Base '+change.base.slice(0,10)+' · r'+change.head))
    const diff=element('pre','')
    for(const line of change.diff.split('\n')){
     const span=element('span',line+'\n')
     span.className=line.startsWith('+')?'add':line.startsWith('-')?'del':''
     diff.append(span)
    }
    main.append(diff)
    if(change.applied)main.append(element('strong','Applied by '+change.reviewer+' · r'+change.applied))
    else if(change.conflict)main.append(warn('File changed since staging. The assignee must reconcile.'))
    if(!history){
     links(main,change.checks)
     if(item.owner===nameTag&&!$('planner').hidden){
      action(main,'Apply to fixture',async()=>{
       await write('apply',{task:item.id,lease:claim.lease,candidate:cid,digest:change.digest,head:state.head})
       await show(item.id)
      },true).disabled=change.conflict||change.checks.some(d=>d.missing)
     }
    }
    action(main,'Download patch',()=>download(change))
   }
   side.append(element('h3','Active claims · '+state.claims.length))
   for(const c of state.claims){
    side.append(element('strong',c.actor+' · '+c.scope),element('small','Until '+new Date(c.expires).toLocaleTimeString()))
    if(c.overlaps.length)side.append(warn('Overlaps '+c.overlaps.join(', ')))
    if(c.candidate)side.append(button('View proposal',()=>show(c.task)))
   }
   side.append(element('h3','Local imports'))
   links(side,state.dependencies)
   side.append(element('h3','Patch history'))
   if(!state.history.length)side.append(element('small','Staged diffs will appear here.'))
   for(const h of state.history)side.append(button(h.actor+' · '+h.path+' · '+(h.applied?'r'+h.applied:state.claims.some(c=>c.candidate===h.id)?'pending':'archived'),()=>show(selected,h.id)))
  }catch(e){if(ticket===epoch)error.textContent=e.message}
  finally{if(ticket===epoch)body.inert=false}
 }
 $('openCode').onclick=()=>show()
 $('exitCode').onclick=()=>desk.close()
 $('reloadCode').onclick=()=>show(selected)
 desk.onclose=()=>{epoch++;body.replaceChildren();drafts.clear();$('codeHead').textContent=''}
 return show
})()
