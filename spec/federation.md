# RFC 0005 · Protected notice exchange

**Status** — Implemented local preview for review. The M4 chat and mission protocols are unchanged. This extension connects one pair of protected rooms for a shared notice thread. Each room retains its own authority. Public discovery and executable plugins are outside this protocol.

## Roles and direction

An installation operator pins the opposite loopback port and supplies a dedicated shared secret to the two processes. Neither clients nor peers choose an outbound URL. A local human coordinator presents a current protected session and the separate owner token. Opening a link generates a random 128-bit identifier bound to this local assignment. Each owner explicitly maps their identifier to the other's. A peer identifier has no local member powers. There is no remote impersonation of a participant.

Every pull authenticates the reciprocal pair, active enrollment, grant expiry and local policy. Identity, cursors and event primary keys are scoped to a room and its current link. Replacing the initiating member key or removing it drops that enrollment. Closing or expiring a link deletes local stream data. A fresh enrollment gets a fresh identifier. Backup recovery removes all peer links. Re-enrollment requires both owners.

## Owner API

Send Authorization from the current socket and X-Owner on every request. Operations require a protected human coordinator. GET uses peer.read and mutations use peer.manage.

| Method and path | Behavior |
|---|---|
| GET /federation | Inspect local and remote enrollment codes, expiry, published and received cursors, active versions and conflict flag. An unpaired installation reports whether configuration is available |
| POST /federation/open | Open one enrollment for up to 24 hours, capped by membership and room lifetime |
| POST /federation/pair | Bind remote to the other owner's 32-character lowercase hex identifier. Repeat there |
| POST /federation/publish | Approve the exact local mission ID, digest and remote identifier with previous equal to published and seen equal to received |
| POST /federation/sync | Pull at most 16 new slots. Repeat while more is true. Sync each direction separately |
| POST /federation/withdraw/{seq} | Clear one outgoing version. Preserve its sequence slot |
| POST /federation/close | Delete local enrollment, incoming copies, pending exports and replay records |

Publication only accepts an owned, accepted notice with the current source versions. A restricted source disqualifies the whole notice even if its owner can read it. The sender checks permission and source freshness again during transfer. An available version contains seq, seen, mission, revision, digest and text. It never contains source bytes, owner reasoning, applicant credentials, conversation history or tool instructions as separate fields. Notice text itself is user-controlled. Check it for sensitive content before approval.

## Peer transport v1

The receiver posts a JSON object to /peer/v1/pull on its single configured loopback destination. Fields are source (receiver link ID), target (sender link ID), after (receiver cursor), nonce (fresh 32-character random hex string) and at (Unix seconds). Extra fields are rejected. The request must arrive within 30 seconds. Nonces are retained for 90 seconds and duplicate requests fail. Retry with a new nonce and the last committed cursor.

For interoperability, serialize the typed request as compact JSON with sorted keys, ASCII escaping and no extra whitespace. X-Mesh-Tag is the lowercase hexadecimal HMAC-SHA256 of the UTF-8 bytes of the label, a newline and the serialized body, keyed with the configured secret. The request label is pull. The response label is the request nonce and the response tag covers its exact bytes. Redirects and environment HTTP proxies are disabled. The signature authenticates the pair. It provides no transport encryption. Bind only to a trusted loopback interface.

The response contains head, end, items and withdrawn. Head is the highest allocated sequence, end is min(head, after + 16), and items contains each consecutive slot from after + 1 through end. A null item represents a withheld slot. Withdrawn lists all withheld sequence numbers through end, including previously fetched versions. An empty page can therefore remove older copies. The stream is bounded at 100 local publications per enrollment. The client rejects responses over 128 KiB.

## Ordering and recovery

1. Read the local cursor under the room lock. Release the lock before HTTP I/O.
2. Request the range immediately following the cursor. The sender checks permission and reads a consistent page while holding its own room lock.
3. Reacquire local authorization and verify the link and cursor are unchanged. Validate the response tag, range, contiguous sequence, peer's observed cursor and UTF-8 text digest. Store the page, withdrawals and new cursor atomically. A gap or concurrent change prevents all writes. The next sync requests the missing range again.
4. Never dispatch jobs, post messages, change grants or write facts from imported data. Display it as untrusted text. Local withdrawal blocks future retrieval. A previously delivered copy remains until successful reconciliation or local deletion. An in-flight transfer may finish.
5. The latest visible versions conflict when their digests differ and neither author's seen cursor includes the other version. Show both. A new approved notice after review carries the observed cursor. Once transferred, it supersedes the older alternatives for conflict detection. Earlier versions remain visible unless withdrawn. This rule assumes one evolving notice per pair.

**Limits.** Offline consent cannot be recalled immediately. Do not federate confidential data. A policy denial can withhold an item permanently for that receiver. Republish explicitly after resolving it. An operator with the shared secret is trusted. No public endpoints, cross-organization identity claims, automatic background sync or general replication guarantees are offered.
