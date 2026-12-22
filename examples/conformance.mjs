// Independent wire client. No CostraMesh SDK or third-party packages.
import assert from "node:assert/strict"
import {readFileSync} from "node:fs"
import {once} from "node:events"
import {createHash} from "node:crypto"

const f = JSON.parse(readFileSync(new URL("../spec/fixtures-v0.1.json", import.meta.url)))
const base = "http://127.0.0.1:8787"
const rooms = [], sockets = []
async function request(path, data, auth, status=200) {
  const res = await fetch(base+path, {
    method: data ? "POST" : "GET",
    headers: {"Content-Type":"application/json", ...(auth ? {Authorization:auth} : {})},
    body: JSON.stringify(data), signal: AbortSignal.timeout(8000), redirect:"error"
  })
  assert.equal(res.status, status, path)
  return res.json()
}
async function join(room,cursor=0) {
  const socket = new WebSocket(base.replace("http","ws")+"/stream")
  sockets.push(socket)
  const queue=[]
  let notify
  socket.onmessage = event => {queue.push(JSON.parse(event.data)); notify?.()}
  await once(socket,"open",{signal:AbortSignal.timeout(8000)})
  const send = value => socket.send(JSON.stringify(value))
  async function next(type) {
    if (!queue.length) await new Promise((resolve,reject) => {
      const timer=setTimeout(()=>reject(Error("Timed out waiting for "+type)),8000)
      notify=()=>{clearTimeout(timer); resolve()}
    })
    const value=queue.shift()
    assert.equal(value.type,type)
    return value
  }
  send({...f.join, sandbox_id:room.sandbox_id,cursor})
  const hello=await next("joined")
  assert.equal(hello.version,f.version)
  assert(hello.capabilities.includes("basic"))
  return {send,next,auth:hello.authorization,close:()=>socket.close()}
}

try {
  assert(Number.isInteger((await request("/ready")).schema))
  for(let i=0;i<2;i++) rooms.push(await request("/sandboxes",{}))
  const a=await join(rooms[0])
  a.send(f.post)
  assert.equal((await a.next("ack")).key,f.post.key)
  const msg=await a.next("message")
  assert.deepEqual(msg.mentions,f.mentions)
  assert.equal(msg.text,f.post.text)
  assert(msg.cursor>0)
  a.send({...f.post,text:"ignored duplicate"})
  await a.next("ack")
  assert.deepEqual(await request("/messages",undefined,a.auth),[msg])
  a.close()
  const b=await join(rooms[0],msg.cursor)
  b.send({key:"probe-2",text:"after reconnect"})
  await b.next("ack")
  assert((await b.next("message")).cursor>msg.cursor)
  const isolated=await join(rooms[1])
  assert.deepEqual(await request("/messages",undefined,isolated.auth),[])
  const start=await request("/missions",f.mission,b.auth)
  assert.equal(start.status,"waiting")
  const path="/missions/"+start.id
  await request(path,undefined,isolated.auth,404)
  const choose={...f.decision,revision:start.revision}
  const draft=await request(path,choose,b.auth)
  await request(path,choose,b.auth,409)
  const receipt=await request(path,{action:"verify",revision:draft.revision},b.auth)
  assert.equal(receipt.status,"accepted")
  assert.equal(receipt.draft,f.expected)
  assert.equal(receipt.digest,createHash("sha256").update(f.expected).digest("hex"))
  assert.equal(receipt.usage.calls,0)
  console.log("Wire 0.1 and mission v1 passed")
} finally {
  for(const s of sockets) s.close()
  for(const r of rooms) await request("/admin",{...r,action:"close"})
}
