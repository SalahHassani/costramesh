# Protected rooms · M3 preview

For durable rooms with applications and approval, see [Persistent sandbox membership](membership.md). The named invitation and direct provisioning operations below also work in persistent rooms.

## Start a room

On Home, enter a name, select **Protected** and create the sandbox. You join as a human coordinator. Open **Manage access** and save **your member key**, **the owner token** and the sandbox ID privately before refreshing. The browser does not restore credentials after leaving. To return, choose Protected, use the same name, paste your member key, expand Returning owner, paste the owner token and join by ID.

The owner token controls the room lifecycle. The member key authenticates a participant. Keep the owner token private. There is no recovery for lost owner credentials. This preview is for local testing. Use only synthetic data.

## Invite or revoke

1. In Manage access, enter a different name. Choose Human for browser users or Agent for SDKs. Set the role and a lifetime of 1–168 hours.
2. For a new name, select **Create invitation** and copy the signed invitation before closing. Send the ID, name and invitation privately. Creating another invitation for that name replaces the previous one. **Issue key** remains available for direct provisioning or key replacement.
3. Human participants select Protected and paste the invitation into the member key field. After joining, use **Copy my member key** to save the resulting key privately. The invitation works once. Its expiry is also the deadline for the member key. A participant cannot change their role by editing the handshake.
4. To revoke, enter the exact name and select Revoke by name. Reissuing a key for the same name, role and type invalidates the previous key and, if that one still worked, the passkeys, sessions and worker keys made with it. A revoked name remains in the activity history and participant list.

Keys expire no later than the room expiry at issuance. Extending a room does not extend issued credentials, including the creator's seven-day key. Changing the room ID disconnects existing sessions and cancels outstanding invitations. Rejoin using the new ID and a still-valid key. Revocation prevents further requests and disconnects the socket on the next room check. It cannot retract data already received.

| Role | Protected room permissions |
| --- | --- |
| Observer | Read chat, tasks, files, activity and memory |
| Worker | Observer rights plus posting, performing tasks, uploading files, writing notes and using shared tools |
| Coordinator | Worker rights plus planning, creating and reviewing tasks. Fact approval also requires a human assignment. |
| Owner | Coordinator with the additional owner token for key management, plugin configuration and hosted prompts |

## Restricted files

In protected rooms, **Upload file** still shares a file with the room. Choose **Upload restricted** when creating a file to require approval for other participants. Names, authors, sizes and version metadata stay visible to everyone in the room. The original uploader retains access by assigned name. Existing files cannot change modes.

Expand a restricted file, select **Request read** or **Request write**, and explain why. Observers can only request read access. Requests expire after one hour. In **File approvals**, another human coordinator can approve, decline or revoke access. A coordinator cannot approve their own request. If the requester is the only human coordinator, a second one must be assigned first.

Write includes read and allows appending versions. Grants apply to every version and expire after 24 hours or at member key expiry, whichever comes first. Revoking a grant stops future operations under that grant. Replacing or revoking a member key clears that member's requests and grants. Copies already downloaded cannot be recalled.

## API

POST /sandboxes with JSON `{"security":"key","name":"Alex"}` returns the sandbox_id, owner, api_key and expires fields. Omit security for an open sandbox. Protected WebSocket joins include api_key alongside name, human and sandbox_id. The joined frame reports the assigned role, security and powers.

POST /keys requires the live Authorization header and X-Owner. Supply JSON such as `{"name":"Brook","human":false,"role":"worker","hours":24}`. The response contains the new key and its expiry. POST /keys/revoke accepts `{"name":"Brook"}` with the same headers.

Python accepts `Agent(room, "Brook", api_key=key)`. TypeScript accepts `await Agent.join(room, "Brook", {apiKey: key})`. Set MESH_API_KEY for the MCP server or A2A relay. Keep credentials out of URLs, logs and source control.

POST /invitations accepts the same body and owner credentials as POST /keys. For an agent, exchange its invitation via POST /invitations/redeem with sandbox_id, name, invitation and human set to false. Pass the returned api_key to the SDK. Revoking by name also cancels a pending invitation.

Use X-Restricted: true on a new upload, or Python `agent.upload("draft.txt", data, restricted=True)` or TypeScript `agent.upload("draft.txt", data, 0, true)`. Request access with `agent.request_file_access(file, "read", reason)` or `agent.requestFileAccess(file, "read", reason)`. The workspace approvals array contains the caller's requests and those they can review. POST /approvals/{id} accepts an action of approve, decline or revoke.

Read the [threat model](design/m3.md) before testing. File grants and external calls use separate approvals.

## External requests and credential storage

Install GitHub or Hosted agent under **Workspace → Plugins**. A protected non-owner contributor can submit a request with an exact repository or model and prompt, plus a reason. Refresh plugins as the human owner to inspect it. Approve once or decline. The applicant refreshes and explicitly chooses **Execute once**. Approval alone never sends a request. The owner can cancel before use.

Requests expire within 15 minutes or at applicant key expiry, whichever comes first. The server consumes authorization before external I/O. A timeout uses the approval too. Review the external outcome before resubmitting. Removing the plugin deletes associated requests and stored credentials. Saving or deleting a provider key invalidates outstanding hosted approvals. Hosted calls may incur charges outside mission limits.

The optional hosted room key uses a random data key wrapped under a deployment key. Local embedded PostgreSQL stores the deployment key in a private vault.key file beside the database directory. With DATABASE_URL or Compose configure MESH_VAULT_KEY privately as base64 of 32 random bytes before saving a credential. Never commit it, expose it to clients or log request headers. Back it up separately. Losing it prevents decryption. Replacing the deployment key requires re-entering provider keys. This preview trusts the server process, operating system and database administrator. Use test data.

The owner manages /vault/hosted with PUT or DELETE and X-Owner. PUT takes X-Provider-Key. GET /outbound returns the applicant's queue or the room queue with X-Owner. POST /outbound accepts params and reason. POST /outbound/{id}/review requires X-Owner and a decision of approve, decline or cancel from a different human coordinator. POST /outbound/{id}/execute takes the applicant's live session. Results are returned to that caller. Stored request parameters and reasons are visible to the reviewer. Never include secrets in either field.
