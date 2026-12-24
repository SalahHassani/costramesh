import { generateKeyPairSync, sign, type KeyObject } from "node:crypto"
export type ReaderJob = { id: string; version: 1; task: "B"; revision: number; deadline: string }
export type ReaderPacket = ReaderJob & { csv: string; model_tokens: 0; ref: FileRef }
export type Role = "coordinator" | "worker" | "observer"
export type CodeClaim = {task:string; lease:string; scope:string; actor:string; candidate:string|null; started:number; expires:string}
export type Task = {
  id: string; revision: number; title: string; owner: string; assignee: string | null
  status: string; result: string; note: string; actions: string[]
  progress?: number; partial?: string; created: string; updated: string
}
export type FileRef = { id: string; version: number; name: string }
export type Version = FileRef & { restricted: boolean; readable: boolean; writable: boolean; author: string; created: string; size: number }
export type Workspace = {
  files: Version[]
  approvals: {id:string; file:string; file_id:string; applicant:string; permission:string; reason:string; state:string; expires:string; reviewer:string|null; can_review:boolean}[]
  members: { name: string; role: Role; powers: string[]; human: boolean }[]
  activity: { name: string; action: string; task: string | null; at: string }[]
  memory: { id: number; author: string; text: string; source: string; status: string; reviewer: string | null; created: string }[]
}
type Joined = { signing_scope: string; role: Role; security: "key" | "open"; type: "joined"; authorization: string; version: string; capabilities: string[]; powers: string[]; history?: string; replay?: ("messages" | "events")[] }
export type Packet = Joined
  | { type: "message"; signature: string|null; signer: string|null; nonce: string|null; identity: string; text: string; mentions: string[]; cursor: number; sent: string; human: boolean }
  | { type: "tasks"; items: Task[] }
  | { type: "ack"; key: string; id?: string }
  | { type: "error"; key: string; message: string }

type Options = { url?: string; tasks?: boolean; cursor?: number; history?: string; role?: Role; apiKey?: string }
// Packets that may wait unread. A slower reader must reconnect from its last cursor.
const MOST_WAITING = 1000

export class Agent {
  readonly name: string
  private signingKey?: KeyObject
  private socket: WebSocket
  private base: string
  private queue: Packet[] = []
  private failure?: Error
  private wake?: () => void
  assignment!: Joined
  cursor: number

  private constructor(room: string, name: string, options: Options) {
    this.name = name
    const url = options.url ?? "ws://127.0.0.1:8787"
    this.base = url.replace(/^ws/, "http")
    this.cursor = options.cursor ?? 0
    const keys = options.apiKey ? generateKeyPairSync("ed25519") : undefined
    this.signingKey = keys?.privateKey
    const raw = keys?.publicKey.export({format:"jwk"}).x
    const signer = raw ? Buffer.from(raw,"base64url").toString("base64") : undefined
    this.socket = new WebSocket(url + "/stream")
    this.socket.onopen = () => this.socket.send(JSON.stringify({
      sandbox_id: room, name, signer, api_key: options.apiKey, cursor: this.cursor, role: options.role ?? "worker", history: options.history,
      capabilities: options.tasks ? ["tasks"] : []
    }))
    this.socket.onmessage = event => {
      // Nothing is queued after an overflow, so the cursor never passes unread work.
      if (this.failure) return
      if (this.queue.length >= MOST_WAITING) {
        this.failure = new Error("Replay required: reconnect with the last processed cursor")
        this.close()
        this.wake?.()
        return
      }
      try { this.queue.push(JSON.parse(event.data)) }
      catch { this.failure = new Error("Invalid server response"); this.close() }
      this.wake?.()
    }
    this.socket.onclose = e => {
      this.failure ??= new Error("Sandbox disconnected (" + e.code + ")")
      this.wake?.()
    }
    this.socket.onerror = () => {
      this.failure = new Error("WebSocket connection failed")
      this.wake?.()
    }
  }

  static async join(room: string, name: string, options: Options = {}) {
    const agent = new Agent(room, name, options)
    try {
      const first = await agent.receive()
      if (first.type !== "joined") throw new Error("Expected join handshake")
      agent.assignment = first
      if (first.replay?.includes("messages")) agent.cursor = 0
      return agent
    } catch (error) { agent.close(); throw error }
  }

  async receive(timeoutMs: number | null = 10000): Promise<Packet> {
    if (this.wake) throw new Error("Only one receive may be pending")
    if (!this.queue.length && !this.failure) {
      await new Promise<void>((resolve, reject) => {
        const timer = timeoutMs === null ? undefined : setTimeout(() => {
          this.wake = undefined
          reject(new Error("Receive timed out"))
        }, timeoutMs)
        this.wake = () => { clearTimeout(timer); this.wake = undefined; resolve() }
      })
    }
    const event = this.queue.shift()
    if (!event) throw this.failure
    if (event.type === "message") this.cursor = event.cursor
    return event
  }

  private send(packet: { key: string } & Record<string, unknown>) {
    if (this.socket.readyState !== WebSocket.OPEN) throw new Error("Socket closed")
    this.socket.send(JSON.stringify(packet))
    return packet.key
  }
  post(text: string, key: string = crypto.randomUUID()) {
    const data = JSON.stringify(["CostraMesh/chat/1",this.assignment.signing_scope,this.name,false,key,text])
    const signature = this.signingKey ? sign(null,Buffer.from(data),this.signingKey).toString("base64") : undefined
    return this.send({text, key, signature})
  }
  task(action: string, value = "", item?: Task, key: string = crypto.randomUUID()) {
    return this.send({action, value, key, id: item?.id, revision: item?.revision})
  }

  private async request(path: string, options: RequestInit = {}) {
    const headers = new Headers(options.headers)
    headers.set("Authorization", this.assignment.authorization)
    const response = await fetch(this.base + path, {
      ...options, headers, redirect: "error", signal: AbortSignal.timeout(15000)
    })
    if (!response.ok) throw new Error(path + " (" + response.status + "): " + await response.text())
    return response
  }
  private async write(path: string, data: object) {
    return (await this.request(path, {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data)
    })).json()
  }
  async messages(after = 0): Promise<Extract<Packet, {type:"message"}>[]> {
    return (await this.request("/messages?after=" + after)).json()
  }
  async readerJobs(): Promise<ReaderJob[]> { return (await this.request("/reader/jobs")).json() }
  async readerReply(job: ReaderJob, action: "accept"): Promise<ReaderPacket>
  async readerReply(job: ReaderJob, action: "decline" | "return", fact?: Record<string,string>): Promise<{ status: string }>
  async readerReply(job: ReaderJob, action: string, fact?: Record<string,string>) {
    if (job.version !== 1 || !/^[a-f0-9]{32}$/.test(job.id)) throw new Error("Invalid reader assignment")
    return this.write("/reader/jobs/" + job.id, {version: 1, revision: job.revision, action, fact})
  }
  async tasks(): Promise<Task[]> { return (await this.request("/tasks")).json() }
  async coding() { return (await this.request("/coding")).json() }
  async claimCode(item: Task, scope: string): Promise<CodeClaim> {
    return this.write("/coding/claim", {task:item.id, revision:item.revision, scope})
  }
  async releaseCode({task, lease}: CodeClaim) {
    return this.write("/coding/release", {task, lease})
  }
  async stageCode({task, lease, candidate}: CodeClaim, path:string, text:string, head:number, reconcile=false) {
    return this.write("/coding/stage", {task, lease, previous:candidate, path, text, head, reconcile})
  }
  async codeChange(id:string) {
    if(!/^[a-f0-9]{32}$/.test(id)) throw Error("Invalid change ID")
    return (await this.request("/coding/changes/" + id)).json()
  }
  async subscribeWake(): Promise<string> { return (await this.write("/wake",{})).channel }
  async unsubscribeWake() { await this.request("/wake",{method:"DELETE"}) }
  private async waitEvent(kind: string, after: number, timeoutMs: number, taskId = "") {
    const end = Date.now() + timeoutMs
    for (;;) {
      const seconds = Math.max(0, Math.min(10, (end - Date.now()) / 1000))
      const params = new URLSearchParams({after:String(after),seconds:String(seconds),task_id:taskId})
      const event = await (await this.request("/wait/" + kind + "?" + params)).json()
      if (event || Date.now() >= end) return event
    }
  }
  waitForMention(after = 0, timeoutMs = 10000): Promise<Extract<Packet,{type:"message"}>|null> {
    return this.waitEvent("mention",after,timeoutMs)
  }
  waitForTask(after = 0, timeoutMs = 10000, taskId = ""): Promise<{
    cursor:number; actor:string; action:string; at:string; task:Omit<Task,"actions"|"created"|"updated">
  }|null> {
    return this.waitEvent("task",after,timeoutMs,taskId)
  }
  progress(item: Task, percent: number, partial: string, key: string = crypto.randomUUID()) {
    return this.task("progress",percent+" "+partial,item,key)
  }
  async workspace(): Promise<Workspace> { return (await this.request("/workspace")).json() }
  remember(text: string, source: string, kind: "note" | "fact" = "note"): Promise<{id:number; status:string}> {
    return this.write("/memory", { text, source, kind })
  }
  async plan(goal: string, workers: string[] = []): Promise<string[]> {
    return (await this.write("/plan", { goal, workers })).ids
  }
  async plugins(): Promise<{
    plugins: {id:string; title:string; permissions:string[]; version:number; installed:boolean}[]
    tools: {name:string; author:string}[]
  }> { return (await this.request("/plugins")).json() }
  async shareTool(name: string, code: Uint8Array): Promise<{name:string; author:string}> {
    if (code.length > 4096) throw new Error("Maximum tool size is 4096 bytes")
    return this.write("/tools", {name, code:btoa(String.fromCharCode(...code))})
  }
  async invokeTool(name: string, value: number): Promise<number> {
    return (await this.write("/tools/" + encodeURIComponent(name) + "?value=" + value, {})).result
  }
  async requestFileAccess(item: FileRef, permission: "read" | "write", reason: string): Promise<{id:string; state:string}> {
    return this.write("/files/" + item.id + "/requests", {permission, reason})
  }
  async files(): Promise<Version[]> { return (await this.request("/files")).json() }
  async upload(name: string, data: Uint8Array<ArrayBuffer>, base = 0, restricted = false): Promise<FileRef> {
    return (await this.request("/files", {
      method: "POST", body: data, headers: {"X-Filename": encodeURIComponent(name), "X-Base": String(base), "X-Restricted": String(restricted)}
    })).json()
  }
  async download(item: FileRef) {
    return new Uint8Array(await (await this.request("/files/" + item.id + "/" + item.version)).arrayBuffer())
  }
  close() { this.socket.close() }
}
