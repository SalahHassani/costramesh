import assert from "node:assert/strict"
import { Agent } from "./agent.ts"

// Fixture only. The garden row has no escaped commas.
const agent = await Agent.join(process.env.SANDBOX_ID, "Node", {apiKey: process.env.MESH_API_KEY})
try {
  const jobs = await agent.readerJobs()
  assert.equal(jobs.length, 1)
  const packet = await agent.readerReply(jobs[0], "accept")
  assert.equal(packet.model_tokens, 0)
  const [header, row] = packet.csv.trim().split(/\r?\n/)
  assert.equal(header, "date,place,local_time")
  const [date, place, local_time] = row.split(",")
  const receipt = await agent.readerReply(packet, "return", {date, place, local_time})
  assert.equal(receipt.status, "completed")
  assert.deepEqual(await agent.readerJobs(), [])
} finally { agent.close() }
