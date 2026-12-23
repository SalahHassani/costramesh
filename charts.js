// Small accessible charts for the office. Labels are untrusted, so they are only set as text.
const officeCharts=(()=>{
 const make=(tag,style='',text)=>{
  const node=element(tag,text??'')
  if(style)node.className=style
  return node
 }
 const amount=value=>new Intl.NumberFormat(undefined,value>=10000?{notation:'compact',maximumFractionDigits:1}:{maximumFractionDigits:2}).format(value)
 const span=seconds=>seconds<60?Math.round(seconds)+' s':seconds<3600?amount(Math.round(seconds/6)/10)+' min':amount(Math.round(seconds/360)/10)+' h'
 const tip=make('div','chartTip')
 tip.hidden=true
 // Marks show the same details on hover and on keyboard focus.
 function mark(node,title,rows){
  const show=(x,y)=>{
   tip.replaceChildren(make('span','',title),...rows.map(([name,value,color])=>{
    const line=make('div'),key=make('i','chartKey')
    if(color)key.style.background=color
    else key.hidden=true
    line.append(key,make('strong','',value),make('span','',name));return line
   }))
   const host=node.closest('dialog')||document.body
   if(tip.parentElement!==host)host.append(tip)
   tip.hidden=false
   const box=tip.getBoundingClientRect(),frame=host===document.body?{left:0,top:0,right:innerWidth}:host.getBoundingClientRect()
   tip.style.left=Math.max(8,Math.min(x+12,frame.right-box.width-12))-frame.left+'px'
   tip.style.top=(y+box.height+20<innerHeight?y+14:y-box.height-10)-frame.top+'px'
  }
  node.tabIndex=0;node.setAttribute('role','img')
  node.setAttribute('aria-label',title+': '+rows.map(([name,value])=>name+' '+value).join(', '))
  node.onpointermove=event=>show(event.clientX,event.clientY)
  node.onpointerleave=node.onblur=()=>{tip.hidden=true}
  node.onfocus=()=>{const box=node.getBoundingClientRect();show(box.left+box.width/2,box.bottom)}
  return node
 }
 function legend(series){
  const node=make('div','chartLegend')
  for(const item of series){
   const entry=make('span'),swatch=make('i')
   swatch.style.background=item.color
   entry.append(swatch,item.name);node.append(entry)
  }
  return node
 }
 function table(heads,rows){
  const details=make('details','chartTable'),scroll=make('div'),grid=make('table'),head=make('tr')
  for(const text of heads)head.append(make('th','',text))
  grid.append(head)
  for(const row of rows){
   const line=make('tr')
   for(const text of row)line.append(make('td','',text))
   grid.append(line)
  }
  scroll.append(grid);details.append(make('summary','','Table'),scroll)
  return details
 }
 // One whole split into parts.
 function split(series){
  const total=series.reduce((sum,item)=>sum+item.value,0),node=make('div','chartSplit')
  for(const item of series.filter(item=>item.value)){
   const part=mark(make('span','',item.value/total>.08?item.value:''),item.name,[['of '+total,amount(item.value),item.color]])
   part.style.background=item.color;part.style.color=item.ink||'#fff';part.style.flexGrow=100*item.value/total
   node.append(part)
  }
  const frame=make('div');frame.append(legend(series.filter(item=>item.value)),node,table(['Part','Count'],series.map(item=>[item.name,item.value])))
  return frame
 }
 // One bar for each row. Several series are stacked on the same baseline.
 function bars(rows,series,format=amount){
  const most=Math.max(...rows.map(row=>series.reduce((sum,item)=>sum+row[item.key],0)),0)||1
  const frame=make('div'),grid=make('div','chartBars')
  if(series.length>1)frame.append(legend(series))
  for(const row of rows){
   const total=series.reduce((sum,item)=>sum+row[item.key],0),track=make('div','chartTrack'),bar=make('div','chartBar')
   for(const item of series.filter(item=>row[item.key])){
    const part=make('i');part.style.background=item.color;part.style.flexGrow=100*row[item.key]/total;bar.append(part)
   }
   bar.style.width=total/most*84+'%'
   track.append(bar,make('span','',format(total)))
   mark(track,row.name,series.map(item=>[item.name,format(row[item.key]),item.color]))
   const name=make('span','chartName',row.name);name.title=row.name
   grid.append(name,track)
  }
  frame.append(grid,table(['',...series.map(item=>item.name)],rows.map(row=>[row.name,...series.map(item=>format(row[item.key]))])))
  return frame
 }
 function ceiling(value){
  const scale=10**Math.floor(Math.log10(value||1))
  return [1,2,5,10].map(step=>step*scale).find(step=>step>=value)
 }
 // One column for each period.
 function columns(rows,series,format=amount){
  const sums=rows.map(row=>series.reduce((sum,item)=>sum+(row[item.key]||0),0)),top=ceiling(Math.max(...sums))
  const frame=make('div'),plot=make('div','chartColumns'),axis=make('div','chartAxis'),area=make('div','chartArea'),labels=make('div','chartPeriods')
  if(series.length>1)frame.append(legend(series))
  for(const step of [1,.5,0])axis.append(make('span','',format(top*step)))
  rows.forEach((row,index)=>{
   const slot=mark(make('div'),row.name,series.map(item=>[item.name,format(row[item.key]||0),item.color])),bar=make('div')
   bar.style.height=sums[index]/top*100+'%'
   for(const item of series.toReversed().filter(item=>row[item.key])){
    const part=make('i');part.style.background=item.color;part.style.flexGrow=100*row[item.key]/sums[index];bar.append(part)
   }
   slot.append(bar);area.append(slot)
  })
  labels.append(make('span','',rows[0].name),make('span','',rows.at(-1).name))
  plot.append(axis,area,labels)
  frame.append(plot,table(['Period',...series.map(item=>item.name)],rows.map(row=>[row.name,...series.map(item=>format(row[item.key]||0))])))
  return frame
 }
 // When each lane was busy.
 function timeline(items,kinds,moment){
  const start=Math.min(...items.map(item=>item.start)),end=Math.max(...items.map(item=>item.end),start+1000)
  const frame=make('div'),grid=make('div','chartLanes'),lanes=new Map()
  frame.append(legend(kinds.filter(kind=>items.some(item=>item.kind===kind))))
  for(const item of items){
   if(!lanes.has(item.lane)){
    const lane=make('div','chartLane'),name=make('span','chartName',item.lane)
    name.title=item.lane
    lanes.set(item.lane,lane);grid.append(name,lane)
   }
   const block=mark(make('i'),item.name,[[item.kind.name,span((item.end-item.start)/1000),item.kind.color],['started',moment(item.start)]])
   block.style.left=(item.start-start)/(end-start)*100+'%'
   block.style.width=(item.end-item.start)/(end-start)*100+'%'
   block.style.background=item.kind.color
   lanes.get(item.lane).append(block)
  }
  const labels=make('div','chartPeriods');labels.append(make('span','',moment(start)),make('span','',moment(end)))
  grid.append(labels)
  frame.append(grid,table(['Agent','Task','State','Started','Duration'],items.map(item=>[item.lane,item.name,item.kind.name,moment(item.start),span((item.end-item.start)/1000)])))
  return frame
 }
 return {split,bars,columns,timeline,span,amount}
})()
