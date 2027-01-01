# Attack surface

Made by `python -m examples.attack_surface`. Do not edit it by hand. A test fails when it differs from the server.

"Session" is the token that a connected participant holds while the page is open. "Action" is the permission that it needs, and [access control](protected-rooms.md) says which role has it. "Owner token" means both. A worker key opens only the runs of one agent.

| Method | Address | Opened by | Action |
| --- | --- | --- | --- |
| GET | `/` | **nothing** |  |
| POST | `/admin` | owner token in the body |  |
| GET | `/agent-contracts` | session | `read` |
| GET | `/agent-memory` | session | `read` |
| POST | `/agent-memory` | session | `mission.manage` |
| GET | `/agent-memory/export` | session | `read` |
| DELETE | `/agent-memory/{mid}` | session | `mission.manage` |
| PUT | `/agent-memory/{mid}` | session | `mission.manage` |
| POST | `/agent-memory/{mid}/decision` | session | `mission.manage` |
| GET | `/agent-memory/{mid}/history` | session | `read` |
| GET | `/agents` | session | `read` |
| POST | `/agents` | session | `studio.write` |
| GET | `/agents/{agent}/capabilities` | session | `read` |
| POST | `/agents/{agent}/capabilities/{name}/proofs` | session | `mission.manage` |
| GET | `/agents/{agent}/contract` | session | `read` |
| POST | `/agents/{agent}/grant` | session | `studio.write` |
| PUT | `/agents/{aid}` | session | `studio.write` |
| GET | `/agents/{aid}/check` | session | `read` |
| DELETE | `/agents/{aid}/credential` | session | `studio.write` |
| PUT | `/agents/{aid}/credential` | session | `studio.write` |
| POST | `/agents/{aid}/heartbeat` | session | `studio.write` |
| DELETE | `/agents/{aid}/worker` | session | `studio.write` |
| PUT | `/agents/{aid}/worker` | session | `studio.write` |
| GET | `/agreements` | session | `task.read` |
| POST | `/agreements` | session | `post` |
| POST | `/agreements/{number}` | session | `post` |
| GET | `/analytics` | session | `mission.observe` |
| POST | `/approvals/{rid}` | session | `grant.review` |
| GET | `/audit/events` | session | `read` |
| POST | `/audit/events/{cursor}/erase` | session and owner token | `mission.manage` |
| GET | `/audit/export` | session | `mission.manage` |
| GET | `/audit/files/{file}` | session | `read` |
| GET | `/audit/integrity` | session | `read` |
| GET | `/audit/projects/{project}` | session | `read` |
| GET | `/audit/report` | session | `read` |
| GET | `/audit/tasks/{task}` | session | `read` |
| GET | `/audit/timeline` | session | `read` |
| GET | `/backup-age` | session | `read` |
| GET | `/brief` | session | `read` |
| GET | `/capabilities` | session | `read` |
| GET | `/charts.js` | **nothing** |  |
| GET | `/chat` | session | `read` |
| GET | `/chat.js` | **nothing** |  |
| GET | `/chat/agents` | session | `read` |
| POST | `/chat/pass` | session | `post` |
| POST | `/chat/settings` | session | `post` |
| POST | `/chat/stop` | session | `post` |
| GET | `/chat/tasks` | session | `read` |
| POST | `/chat/tasks` | session | `mission.manage` |
| POST | `/chat/working` | session | `post` |
| GET | `/coding` | session | `code.read` |
| GET | `/coding.js` | **nothing** |  |
| POST | `/coding/apply` | session | `code.review` |
| GET | `/coding/changes/{cid}` | session | `code.read` |
| POST | `/coding/claim` | session | `code.write` |
| POST | `/coding/release` | session | `code.write` |
| POST | `/coding/stage` | session | `code.read` |
| POST | `/connect` | session and owner token | `read` |
| GET | `/connect.js` | **nothing** |  |
| POST | `/connect/progress` | one-time code that was used in the last hour |  |
| POST | `/connect/redeem` | one-time code |  |
| GET | `/connect/{cid}` | session | `read` |
| GET | `/conversations` | session | `read` |
| POST | `/conversations` | session | `studio.write` |
| GET | `/conversations/{cid}/messages` | session | `read` |
| POST | `/conversations/{cid}/messages` | session | `studio.write` |
| POST | `/conversations/{cid}/reply` | session | `studio.write` |
| GET | `/conversations/{cid}/runs` | session | `read` |
| GET | `/evaluation/compare` | session | `mission.observe` |
| GET | `/evaluation/runs` | session | `mission.observe` |
| GET | `/evaluation/runs/{rid}` | session | `mission.observe` |
| GET | `/events` | session |  |
| GET | `/example` | session | `read` |
| POST | `/example/start` | session | `mission.manage` |
| GET | `/export` | session | `mission.manage` |
| GET | `/export/package` | session | `mission.manage` |
| GET | `/extensions` | session | `plugin.list` |
| PUT | `/extensions` | session and owner token | `plugin.install` |
| GET | `/extensions.js` | **nothing** |  |
| POST | `/extensions/preview` | session and owner token | `plugin.install` |
| DELETE | `/extensions/{extension}` | session and owner token | `plugin.remove` |
| GET | `/federation` | session and owner token | `peer.read` |
| POST | `/federation/close` | session and owner token | `peer.manage` |
| POST | `/federation/open` | session and owner token | `peer.manage` |
| POST | `/federation/pair` | session and owner token | `peer.manage` |
| POST | `/federation/publish` | session and owner token | `peer.manage` |
| POST | `/federation/sync` | session and owner token | `peer.manage` |
| POST | `/federation/withdraw/{seq}` | session and owner token | `peer.manage` |
| GET | `/files` | session | `resource.list` |
| POST | `/files` | session |  |
| POST | `/files/{fid}/requests` | session | `grant.request` |
| GET | `/files/{fid}/{version}` | session | `resource.read` |
| GET | `/files/{fid}/{version}/text` | session |  |
| GET | `/gateway` | session | `mission.observe` |
| POST | `/gateway/agents/{agent}/credentials` | session | `mission.manage` |
| DELETE | `/gateway/agents/{agent}/credentials/{credential}` | session | `mission.manage` |
| PUT | `/gateway/agents/{agent}/pause` | session | `mission.manage` |
| DELETE | `/gateway/agents/{agent}/trust/{member}` | session | `mission.manage` |
| PUT | `/gateway/agents/{agent}/trust/{member}` | session | `mission.manage` |
| POST | `/gateway/worker/claim` | worker key |  |
| GET | `/gateway/worker/contract` | worker key |  |
| POST | `/gateway/worker/heartbeat` | worker key |  |
| GET | `/gateway/worker/pulls` | worker key |  |
| POST | `/gateway/worker/pulls/{rid}` | worker key |  |
| POST | `/gateway/worker/register` | worker key |  |
| PUT | `/gateway/worker/runs/{rid}/artifacts` | worker key |  |
| PUT | `/gateway/worker/runs/{rid}/changes` | worker key |  |
| POST | `/gateway/worker/runs/{rid}/finish` | worker key |  |
| GET | `/gateway/worker/runs/{rid}/inputs` | worker key |  |
| POST | `/gateway/worker/runs/{rid}/progress` | worker key |  |
| POST | `/gateway/worker/runs/{rid}/stop` | worker key |  |
| POST | `/gateway/worker/runs/{rid}/usage` | worker key |  |
| GET | `/gateway/worker/runs/{rid}/workspace` | worker key |  |
| PUT | `/gateway/worker/runs/{rid}/workspace` | worker key |  |
| POST | `/handins` | session | `task.submit` |
| POST | `/invitations` | session and owner token | `key.issue` |
| POST | `/invitations/redeem` | single-use invitation |  |
| POST | `/keys` | session and owner token | `key.issue` |
| POST | `/keys/revoke` | session and owner token | `key.revoke` |
| GET | `/knowledge` | session | `read` |
| POST | `/knowledge` | session | `studio.write` |
| POST | `/knowledge/similar` | session | `read` |
| GET | `/knowledge/summary` | session | `read` |
| PUT | `/knowledge/{eid}` | session | `studio.write` |
| GET | `/knowledge/{eid}/assessments` | session | `read` |
| POST | `/knowledge/{eid}/assessments` | session | `mission.manage` |
| PUT | `/knowledge/{eid}/vectors/{version}` | session | `studio.write` |
| GET | `/knowledge/{eid}/versions` | session | `read` |
| GET | `/live` | session | `read` |
| GET | `/live.js` | **nothing** |  |
| POST | `/mcp` | member key of an agent |  |
| GET | `/membership.js` | **nothing** |  |
| POST | `/membership/invitation` | session and owner token | `membership.review` |
| GET | `/membership/requests` | session | `membership.read` |
| POST | `/membership/requests` | invitation code |  |
| POST | `/membership/requests/{request_id}` | session | `membership.review` |
| POST | `/membership/requests/{request_id}/status` | token of the request |  |
| POST | `/memory` | session | `memory.write` |
| POST | `/memory/{mid}/approve` | session | `memory.approve` |
| GET | `/messages` | session | `read` |
| POST | `/messages/{number}/remove` | session and owner token | `post` |
| GET | `/metrics` | session |  |
| GET | `/mission_workspace.js` | **nothing** |  |
| GET | `/missions` | session | `mission.read` |
| POST | `/missions` | session | `mission.manage` |
| GET | `/missions.js` | **nothing** |  |
| GET | `/missions/capabilities` | session | `mission.read` |
| GET | `/missions/{mid}` | session | `mission.read` |
| POST | `/missions/{mid}` | session | `mission.manage` |
| POST | `/notes` | session | `post` |
| GET | `/now` | session | `task.read` |
| GET | `/office.css` | **nothing** |  |
| GET | `/office.js` | **nothing** |  |
| GET | `/office/agents/{agent}` | session | `read` |
| GET | `/office/approvals` | session | `read` |
| GET | `/office/decisions` | session | `read` |
| GET | `/office/missions` | session | `read` |
| GET | `/office/missions/{revision}` | session | `read` |
| GET | `/office/missions/{revision}/replay` | session | `read` |
| GET | `/office/monitor` | session | `mission.observe` |
| GET | `/office/overview` | session | `read` |
| GET | `/office_admin.js` | **nothing** |  |
| GET | `/office_control.js` | **nothing** |  |
| GET | `/office_memory.js` | **nothing** |  |
| GET | `/office_missions.js` | **nothing** |  |
| GET | `/office_tasks.js` | **nothing** |  |
| GET | `/office_trail.js` | **nothing** |  |
| GET | `/openapi.json` | **nothing** |  |
| POST | `/operations/accept` | session | `mission.manage` |
| GET | `/operations/state` | session | `mission.observe` |
| PUT | `/operations/stop` | session | `mission.manage` |
| GET | `/outbound` | session and owner token | `outbound.list` |
| POST | `/outbound` | session | `outbound.request` |
| POST | `/outbound/{rid}/execute` | session | `outbound.execute` |
| POST | `/outbound/{rid}/review` | session and owner token | `outbound.review` |
| GET | `/passkeys.js` | **nothing** |  |
| POST | `/passkeys/confirm/options` | session | `read` |
| POST | `/passkeys/confirm/verify` | session | `post` |
| GET | `/passkeys/devices` | session | `read` |
| POST | `/passkeys/login/options` | sandbox ID and a name that has a passkey |  |
| POST | `/passkeys/login/verify` | passkey |  |
| POST | `/passkeys/recover` | single-use recovery code |  |
| POST | `/passkeys/register/options` | session | `post` |
| POST | `/passkeys/register/verify` | session | `post` |
| DELETE | `/passkeys/sessions/{sid}` | session | `post` |
| DELETE | `/passkeys/{pid}` | session | `post` |
| POST | `/peer/v1/pull` | signature of a paired peer |  |
| GET | `/peers.js` | **nothing** |  |
| GET | `/places.js` | **nothing** |  |
| POST | `/plan` | session | `plan` |
| POST | `/plan/claim` | session | `studio.write` |
| GET | `/plan/events` | session | `read` |
| GET | `/plan/goal-check` | session | `read` |
| POST | `/plan/goal-check` | session | `studio.write` |
| POST | `/plan/goal-check/{revision}` | session | `mission.manage` |
| GET | `/plan/mission` | session | `read` |
| PUT | `/plan/mission` | session | `mission.manage` |
| GET | `/plan/proposals` | session | `read` |
| POST | `/plan/proposals` | session | `studio.write` |
| POST | `/plan/proposals/{proposal}` | session | `mission.manage` |
| GET | `/plan/questions` | session | `read` |
| POST | `/plan/questions/{question}` | session | `mission.manage` |
| GET | `/plan/roles` | session | `read` |
| PUT | `/plan/roles/{agent}` | session | `mission.manage` |
| GET | `/plan/tasks` | session | `read` |
| PUT | `/plan/tasks` | session | `mission.manage` |
| POST | `/plan/tasks/{key}/accept` | session | `mission.manage` |
| POST | `/plan/tasks/{key}/heartbeat` | session | `studio.write` |
| POST | `/plan/tasks/{key}/result` | session | `studio.write` |
| POST | `/plan/tasks/{task}/move` | session | `mission.manage` |
| POST | `/plan/tasks/{task}/question` | session | `studio.write` |
| POST | `/plan/tasks/{task}/wasm` | session | `mission.manage` |
| GET | `/plan/team` | session | `read` |
| POST | `/plan/work` | session | `mission.manage` |
| GET | `/plugins` | session | `plugin.list` |
| POST | `/plugins/github/lookup` | session and owner token | `github.lookup` |
| POST | `/plugins/hosted/run` | session and owner token | `hosted.run` |
| PUT | `/plugins/{plugin}` | session and owner token | `plugin.install` |
| GET | `/projects` | session | `read` |
| POST | `/projects` | session |  |
| GET | `/projects/runtimes` | session | `read` |
| GET | `/projects/workspaces` | session | `read` |
| GET | `/projects/workspaces/{wid}` | session | `read` |
| POST | `/projects/workspaces/{wid}/checks` | session | `mission.manage` |
| POST | `/projects/workspaces/{wid}/review` | session | `mission.manage` |
| GET | `/projects/workspaces/{wid}/revisions/{number}` | session | `read` |
| GET | `/projects/{pid}/export` | session | `read` |
| POST | `/projects/{pid}/workspaces` | session | `mission.manage` |
| GET | `/reader/jobs` | session | `mission.inbox` |
| POST | `/reader/jobs/{mid}` | session | `mission.work` |
| GET | `/ready` | **nothing** |  |
| GET | `/receipt/verify.py` | **nothing** |  |
| GET | `/receipt/{token}` | **nothing** |  |
| GET | `/receipt/{token}.json` | **nothing** |  |
| GET | `/receipts` | session | `mission.observe` |
| POST | `/receipts` | session | `mission.manage` |
| GET | `/receipts/preview` | session | `mission.observe` |
| POST | `/receipts/{rid}/revoke` | session | `mission.manage` |
| GET | `/release` | **nothing** |  |
| GET | `/release.js` | **nothing** |  |
| POST | `/repository/changes/{run}` | session | `mission.manage` |
| GET | `/result.js` | **nothing** |  |
| GET | `/results/{task}` | session | `task.read` |
| GET | `/room.js` | **nothing** |  |
| GET | `/roster.js` | **nothing** |  |
| GET | `/runtime/capabilities` | session | `read` |
| GET | `/runtime/checks` | session | `read` |
| POST | `/runtime/checks` | session | `mission.manage` |
| GET | `/runtime/delegations` | session | `read` |
| POST | `/runtime/delegations/{did}` | session | `mission.manage` |
| GET | `/runtime/execution-profiles` | session | `read` |
| GET | `/runtime/health` | session | `read` |
| GET | `/runtime/messages` | session | `read` |
| POST | `/runtime/messages` | session | `mission.manage` |
| POST | `/runtime/plans` | session | `mission.manage` |
| GET | `/runtime/plans/{key}` | session | `read` |
| GET | `/runtime/progress` | session | `read` |
| GET | `/runtime/records` | session | `mission.observe` |
| GET | `/runtime/reviews` | session | `read` |
| POST | `/runtime/reviews` | session | `mission.manage` |
| POST | `/runtime/reviews/{rid}/resolve` | session | `mission.manage` |
| GET | `/runtime/runs` | session | `read` |
| POST | `/runtime/runs` | session | `mission.manage` |
| GET | `/runtime/runs/{rid}` | session | `read` |
| POST | `/runtime/runs/{rid}/control` | session | `mission.manage` |
| POST | `/runtime/runs/{rid}/reassign` | session | `mission.manage` |
| GET | `/runtime/tasks/{task}/candidates` | session | `mission.observe` |
| POST | `/runtime/team` | session | `mission.manage` |
| GET | `/runtime/tools` | session | `read` |
| POST | `/runtime/worker/messages` | session | `studio.write` |
| POST | `/runtime/worker/messages/receive` | session | `studio.write` |
| GET | `/sandbox` | session | `task.read` |
| PUT | `/sandbox` | session | `mission.manage` |
| POST | `/sandbox/goal` | session | `mission.manage` |
| POST | `/sandboxes` | creation code, if the operator set one |  |
| POST | `/secrets/replace` | session and owner token | `post` |
| GET | `/secrets/scan` | session and owner token | `read` |
| GET | `/security/events` | session | `mission.observe` |
| GET | `/shared-memory` | session | `read` |
| POST | `/shared-memory` | session | `studio.write` |
| GET | `/shared-memory/export` | session | `read` |
| GET | `/shared-memory/policy` | session | `read` |
| PUT | `/shared-memory/policy` | session | `mission.manage` |
| GET | `/shared-memory/{reference}` | session | `read` |
| POST | `/shared-memory/{reference}/decisions` | session | `mission.manage` |
| POST | `/shared-memory/{reference}/erase` | session and owner token | `mission.manage` |
| POST | `/stop-all` | session | `post` |
| WebSocket | `/stream` | sandbox ID, name and member key |  |
| GET | `/studio.js` | **nothing** |  |
| GET | `/studio/circles` | session | `studio.read` |
| POST | `/studio/circles` | session | `studio.write` |
| DELETE | `/studio/circles/{cid}` | session | `studio.write` |
| GET | `/studio/circles/{cid}` | session | `studio.read` |
| POST | `/studio/circles/{cid}` | session | `studio.write` |
| POST | `/studio/evaluate` | session | `studio.write` |
| DELETE | `/studio/profiles` | session | `studio.write` |
| GET | `/studio/profiles` | session | `studio.read` |
| PUT | `/studio/profiles` | session | `studio.write` |
| GET | `/suggestions` | session | `task.read` |
| POST | `/suggestions` | session | `task.suggest` |
| POST | `/suggestions/{number}` | session | `task.create` |
| GET | `/tasks` | session | `task.read` |
| GET | `/templates` | session | `read` |
| POST | `/templates/draft` | session | `mission.manage` |
| DELETE | `/templates/{key}` | session | `mission.manage` |
| GET | `/templates/{key}` | session | `read` |
| PUT | `/templates/{key}` | session | `mission.manage` |
| POST | `/templates/{key}/preview` | session | `read` |
| POST | `/templates/{key}/start` | session | `mission.manage` |
| GET | `/theme.css` | **nothing** |  |
| POST | `/tools` | session | `tool.share` |
| GET | `/tools/executions` | session | `read` |
| POST | `/tools/executions/{xid}/checked` | session | `mission.manage` |
| GET | `/tools/registry` | session | `read` |
| PUT | `/tools/registry/{tool}` | session | `mission.manage` |
| PUT | `/tools/registry/{tool}/grants` | session | `mission.manage` |
| DELETE | `/tools/registry/{tool}/grants/{agent}` | session | `mission.manage` |
| POST | `/tools/servers/{server}/discover` | session | `mission.manage` |
| POST | `/tools/{name}` | session | `tool.invoke` |
| GET | `/usage` | session | `mission.observe` |
| GET | `/usage/attempts` | session | `mission.observe` |
| PUT | `/usage/budget` | session | `mission.manage` |
| PUT | `/usage/limits` | session | `mission.manage` |
| PUT | `/usage/policy` | session | `mission.manage` |
| POST | `/usage/runs/{rid}/reconcile` | session | `mission.manage` |
| GET | `/usage/spending` | session | `mission.observe` |
| POST | `/usage/statements` | session | `mission.manage` |
| DELETE | `/vault/hosted` | session and owner token | `vault.manage` |
| PUT | `/vault/hosted` | session and owner token | `vault.manage` |
| GET | `/wait/{kind}` | session | `task.read` |
| DELETE | `/wake` | session | `wake.manage` |
| POST | `/wake` | session | `wake.manage` |
| GET | `/worker-ready` | **nothing** |  |
| GET | `/workspace` | session | `workspace.read` |
| GET | `/workspace.css` | **nothing** |  |
| GET | `/workspace.js` | **nothing** |  |
