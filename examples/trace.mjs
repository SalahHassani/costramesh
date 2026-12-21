import assert from "node:assert/strict"
import {Agent} from "../sdk/typescript/agent.ts"
const agent=await Agent.join(process.env.SANDBOX_ID,"Node",{tasks:true,apiKey:process.env.MESH_API_KEY})
try{
  for(const [op,value] of [["accept",""],["handoff","Cy"]]){
    const key=agent.task(op,value,(await agent.tasks())[0])
    let event
    do {event=await agent.receive()} while(event.key!==key)
    assert.equal(event.type,"ack")
  }
} finally {agent.close()}
