# Passkeys and devices

In a protected sandbox, **My devices → Add a passkey** adds a fingerprint, face or device PIN. From then on that browser keeps a short session and not your long key. A session ends after 12 hours without use, or at once with **Sign out**. Sign in on the start page with your name, the sandbox ID and **Sign in with a passkey**.

**Recovery codes** are shown once with your first passkey. Each signs in once. Codes of only 10 characters come from an older version, and a stolen backup could give them away. **Get a new member key** and add a passkey again to get longer ones. A member who has a passkey is asked for it again before new keys (also invitations, approvals and worker keys), a new agent, more rights for an agent, removing a member and closing the sandbox.

**Limits of this protection.** Your long member key still signs in and can read and write; it cannot do the actions above without the passkey. The owner token stays the last way back: **Get a new member key** removes your passkeys. Passkeys need HTTPS or `localhost`, so open `http://localhost:8787` and not `127.0.0.1`. Passkeys belong to the address they were made on.
