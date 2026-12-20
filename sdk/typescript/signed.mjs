import assert from "node:assert/strict"
import { Agent } from "./agent.ts"

const peer = await Agent.join(process.env.SANDBOX_ID, "Node", {apiKey: process.env.MESH_API_KEY})
try {
  assert.equal((await peer.receive()).text, "Hello @Node · café")
  const key = peer.post("Received @Python ✓")
  const ack = await peer.receive()
  assert.equal(ack.type, "ack")
  assert.equal(ack.key, key)
} finally { peer.close() }
