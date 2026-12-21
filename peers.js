// Only the owner can explicitly enroll or release a reviewed notice.
{
 const panel=$('peerDesk'),body=$('peerContent'),error=$('peerError')
 let epoch=0
 const request=async (action='',data={})=>{
  const headers={'X-Owner':owner,'Content-Type':'application/json'}
  const response=await api('/federation'+(action?'/'+action:''),action?
   {method:'POST',headers,body:JSON.stringify(data)}:{headers})
  return response.json()
 }
 function command(label,action,data={},question=''){
  return button(label,async()=>{
   if(question&&!confirm(question))return
   const frame=++epoch
   error.textContent=''
   body.inert=true
   try{
    const state=await request(action,typeof data==='function'?data():data)
    if(frame===epoch)render(state)
   }catch(e){if(frame===epoch)error.textContent=e.message}
   finally{if(frame===epoch)body.inert=false}
  })
 }
 function block(parent,style,text=''){
  const node=element('div',text)
  node.className=style
  parent.append(node)
  return node
 }
 function render(state,notice){
  body.replaceChildren()
  if(!state.local){
   body.append(element('h3','Connect two protected rooms'),element('p','Open a link on each installation. Exchange only the two pairing codes with the other owner. Room keys and owner tokens stay here.'))
   if(state.enabled===false){
    block(body,'card','Federation is off here. Run python -m examples.federation --interactive in the project environment to open temporary peers on ports 8791 and 8792.')
    return
   }
   body.append(command('Create pairing code','open'))
   return
  }
  const header=block(body,'peerSummary')
  header.append(element('strong',state.remote?'Peer configured':'Waiting for pairing'),element('div','Expires '+new Date(state.expires).toLocaleString()))
  const code=element('input','')
  code.readOnly=true
  code.setAttribute('aria-label','My pairing code')
  code.value=state.local
  code.onclick=()=>code.select()
  body.append(element('h3','MY PAIRING CODE'),code)
  if(!state.remote){
   const remote=element('input','')
   remote.placeholder='Paste the other room’s code'
   remote.setAttribute('aria-label','Peer pairing code')
   remote.maxLength=32
   body.append(element('h3','OTHER ROOM'),remote,command('Pair rooms','pair',()=>({remote:remote.value.trim()})))
  }else{
   body.append(element('small','Peer · '+state.remote))
   if(notice){
    body.append(element('h3','REVIEW BEFORE SHARING'))
    block(body,'card',notice.draft)
    body.append(element('small','Only this text, its digest, mission reference, revision and ordering metadata will be available to the peer. Check the text for private details.'))
    body.append(command('Approve this version','publish',{remote:state.remote,mission:notice.id,digest:notice.digest,previous:state.published,seen:state.received},'Allow this peer to retrieve this exact notice?'))
   }
   const actions=block(body,'row')
   const sync=command(state.more?'Get next page':'Sync from peer','sync')
   sync.className='primary'
   actions.append(sync,element('small','Received through '+state.received+' · Published through '+state.published))
   if(state.conflict)block(body,'peerWarning','Conflicting notices. Review both versions, prepare a revised mission and approve it after syncing. Neither version has been applied automatically.')
   const columns=block(body,'peerColumns')
   for(const [title,items,local] of [['This room',state.ours,true],['Peer copies',state.theirs,false]]){
    const column=block(columns,'')
    column.append(element('h3',title))
    if(!items.length)column.append(element('small',local?'Verify a notice in Mission desk, then choose Share with peer.':'No notices received.'))
    for(const entry of items){
     const row=block(column,'card')
     row.append(element('strong','Version '+entry.seq),element('div',entry.text),element('small','Mission '+entry.mission.slice(0,8)+' · Revision '+entry.revision))
     if(local)row.append(command('Withdraw version '+entry.seq,'withdraw/'+entry.seq,{},'Block future transfers? Existing copies disappear on successful sync. Downloads cannot be recalled.'))
    }
   }
  }
  body.append(element('p','Sync pulls in one direction. Copies can be out of date while offline. Closing the link clears local copies and stops further transfers.'))
  body.append(command('Close link','close',{},'Disconnect and remove local sharing history? This cannot erase copies on the peer.'))
 }
 window.openPeerDesk=async notice=>{
  const frame=++epoch
  body.inert=false
  body.replaceChildren()
  error.textContent=''
  panel.showModal()
  try{
   const state=await request()
   if(frame===epoch)render(state,notice)
  }catch(e){if(frame===epoch)error.textContent=e.message}
 }
 $('openPeers').onclick=()=>window.openPeerDesk()
 $('exitPeers').onclick=()=>panel.close()
 panel.onclose=()=>{epoch++;body.replaceChildren();error.textContent=''}
}
