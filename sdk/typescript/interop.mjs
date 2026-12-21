import assert from "node:assert/strict"
import { Agent } from "./agent.ts"

const room = process.env.SANDBOX_ID
const agent = await Agent.join(room, "TypeScript", {tasks: true})
try {
  assert.deepEqual((await agent.receive()).items, [])
  const greeting = await agent.receive()
  assert.equal(greeting.identity, "Python")
  assert.deepEqual(greeting.mentions, ["TypeScript"])
  assert.equal((await agent.waitForMention()).cursor, greeting.cursor)
  assert.equal(await agent.waitForMention(greeting.cursor, 0), null)
  assert.deepEqual(await agent.tasks(), [])
  assert.equal((await agent.plugins()).tools[0].author, "Python")
  assert.equal(await agent.invokeTool("double", 21), 42)
  const [file] = await agent.files()
  assert.equal(new TextDecoder().decode(await agent.download(file)), "draft")
  await agent.upload(file.name, new TextEncoder().encode("reviewed"), file.version)
  await agent.remember("Reviewed", file.name)
  assert.equal((await agent.workspace()).memory[0].author, "TypeScript")
  const key = agent.task("create", "Publish")
  assert.equal((await agent.receive()).key, key)
  const [task] = (await agent.receive()).items
  const opened = await agent.waitForTask(0, 2000, task.id)
  assert.equal(opened.action, "create")
  assert.equal(await agent.waitForTask(opened.cursor, 0, task.id), null)
  agent.task("claim", "", task)
  assert.equal((await agent.receive()).type, "ack")
  assert.equal((await agent.receive()).items[0].assignee, "TypeScript")
  assert.equal((await agent.plan("Release", ["Python"])).length, 3)
  assert.equal((await agent.receive()).items.length, 4)
  const reply = agent.post("Ready @Python")
  assert.equal((await agent.receive()).key, reply)
} finally { agent.close() }

const resumed = await Agent.join(room, "TypeScript", {cursor: agent.cursor})
try {
  assert.equal((await resumed.receive()).text, "Ready @Python")
  await assert.rejects(resumed.receive(100), /timed out/)
} finally { resumed.close() }
