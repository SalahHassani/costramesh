# M5 · Review a notice across two installations

[Protocol draft](../spec/federation.md) · [Notice missions](missions.md) · [Protected access](protected-rooms.md) · [Restore procedure](release.md)

Two teams can compare versions without granting each other access to their workspaces. Use synthetic data. Only a protected human coordinator with the owner token can manage a link. The preview supports one notice thread per linked room and manual, directional sync.

## Five-minute playbook

With the existing virtual environment active, run `python -m examples.federation --interactive` once. The launcher creates two temporary PostgreSQL directories and a new pair secret. It ignores DATABASE_URL and MESH_VAULT_KEY. Stopping the launcher discards the temporary rooms. Keep the two tabs open while testing.

1. Open [installation A](http://127.0.0.1:8791/) and [installation B](http://127.0.0.1:8792/). On each, enter a name, select **Protected** and create a sandbox.
2. On each installation open **Peer link** and click **Create pairing code**. Exchange only these codes. Paste B's code into A and A's into B. Choose **Pair rooms** on each. A successful sync confirms the reciprocal mapping.
3. On A choose **Done**, open **Mission desk** and run the garden example. Enter a reason, choose **Use B**, then **Verify draft**. Click **Share with peer**. Inspect the exact text before choosing **Approve this version**.
4. On B choose **Sync from peer**. Inspect the notice under Peer copies. No mission, model call or tool runs on B. Repeating sync leaves the same version.
5. To test offline editing, prepare two new verified notices with different instructions on A and B. Approve both before syncing either side. Pull on each side. Both should show a conflict. Review the two versions and prepare a combined notice on A. Approve it and sync on B.
6. On A withdraw a version, then sync on B to remove it. Sync withdrawals before closing a link when possible. Choose **Close link** on both installations to clear both copies.

## Operate your own pair

Use separate trusted processes, database directories and vault roots. Supply a dedicated high-entropy secret through MESH_PEER_SECRET to both processes, preferably 32 random bytes encoded as hex. Set MESH_PEER_PORT on each to the opposite server's port. Ports must be 1024–65535. Keep both services bound to 127.0.0.1. Do not put the secret in a room, URL, browser, shell history, source file or shared log. The standard sandbox has federation disabled unless configured. Use the temporary launcher for routine testing.

Only the approved text and narrow reference metadata travel. The owner remains responsible for text pasted into a notice. A protected file cannot be used as an export source. Data already read, downloaded or copied by a recipient cannot be recalled. The protocol is intended for trusted local operators. Transport authentication does not encrypt HTTP traffic.

## Recovery playbook

| Symptom | Operator action |
|---|---|
| Peer unavailable | Check that both processes are running, ports are reciprocal, clocks agree, pairing codes match and secrets are configured privately. Retry Sync. The cursor is unchanged on failure |
| Link changed during transfer | Reopen the panel and inspect the current pairing before retrying. Do not manually edit a cursor |
| Partial history | Choose Get next page until complete. A gap retries from the last committed cursor. If the sender lost history, close both links and re-enroll |
| Source changed or access revoked | Expect a withheld slot. Verify a new mission against current sources before approving a replacement |
| Full stream, expired grant or restored database | Close any surviving link, create a new pair and explicitly approve only current versions. Never copy enrollment rows from a backup |
| Suspected compromise | Stop transfers, close both links, replace the pair secret, review downloaded copies and affected credentials, then re-enroll with fresh codes |

Run `python -m examples.federation` for the unattended restart drill. It shuts down both installations in turn, makes competing edits, withdraws a queued version and checks conflict convergence, duplicate pulls and link closure. Run `python -m examples.peer_browser` with Chromium configured for desktop and mobile checks. Neither test sends data outside loopback.
