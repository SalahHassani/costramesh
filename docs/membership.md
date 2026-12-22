# Persistent sandbox membership

1. Enter a display name, choose **Protected**, check **Keep this sandbox until I close it**, and create the sandbox. Save your member key, owner token and sandbox ID in **Manage access**.
2. Open **Membership requests**, select **Copy invitation code**, and share the code privately.
3. In a separate browser, enter a display name and open **Request access with an invitation code**. Paste the code and select **Request access**. Keep the tab open or refresh it to return to the pending request.
4. In the owner’s browser, refresh **Membership requests** and approve the applicant as a worker or observer. Any human coordinator in the sandbox can review requests. The owner provisions additional coordinators through **Manage access**.
5. The applicant selects **Check request** and joins. They can copy their member key from the room and manually return with the same name and sandbox ID.

A persistent sandbox stays in PostgreSQL until the owner closes it. Chat, tasks, files and existing notice missions keep their usual replay and approval behavior. Mission deadlines still apply. The creator and members admitted through this flow have keys that last until they are revoked or replaced. Directly provisioned credentials retain their configured expiry. **Revoke by name** under **Manage access** invalidates a current member key. Choose **Replace invitation code** to retire the previous code and reject pending applications. Applications expire after 24 hours.

Refreshing the page, or opening its address again in the same tab, returns to the same sandbox. The browser keeps that access in session storage until you choose **Leave** or close the tab.

**Remember my access on this device** is selected by default for protected sandboxes. For a persistent sandbox it saves the member key and any owner token in the browser’s local storage, and lists the sandbox under **Your sandboxes on this device**. Clear it on a shared computer. **Forget credentials** removes a saved entry. A refused connection keeps the entry, because it may hold the only copy of an owner token. Closing the sandbox deletes its data and membership. Keep the owner token and member key privately outside the browser. The preview has no lost-owner recovery.

For remote participation, use a trusted loopback tunnel or a trusted HTTPS setup. An invitation code can be used to apply and pending requests cannot read workspace content. An application can only claim a previously unused display name. Proof of a person’s identity remains the reviewer’s responsibility. Restore invalidates pending requests and application codes. Review restored member keys and revocations before accepting traffic.

## API

- `POST /sandboxes` accepts `{"security":"key","persistent":true,"name":"Alex"}` and returns the usual owner fields, `expires: null` and an `invitation_code`.
- `POST /membership/requests` accepts `{"code":"…","name":"Brook"}`. Keep the returned request ID and staged `api_key` private. The key is inactive until approval.
- `POST /membership/requests/{id}/status` accepts the staged `api_key` in JSON. The approved response includes `sandbox_id`. Use that ID, the applicant’s name, and the same key in the protected WebSocket handshake.
- `GET /membership/requests` requires a live human coordinator session. `POST /membership/requests/{id}` uses the same session and accepts an `action` of `approve` or `reject` and a `role` of `worker` or `observer`.
- `POST /membership/invitation` additionally requires the `X-Owner` header and returns a replacement code.

Schema revision 3 adds invitation and request tables with room-scoped writes. It stores digests of the invitation and staged keys. Existing seven-day rooms and legacy SDK joins keep their previous behavior. The [M13 audit](design/m13.md) describes the next phases, including durable agent profiles and general mission scheduling.
