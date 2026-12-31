# A notice on your phone when something waits for you

CostraMesh can tell one phone that a decision is waiting: a task result to review, a request for a restricted file or an outside call, or a person asking to join. It is off unless the operator turns it on.

The notice says only "Something is waiting for your decision." It carries no name, title, sandbox ID or token. **Nothing can be approved from it.** You open CostraMesh, sign in as usual (a [passkey](passkeys.md) works well on a phone) and decide in **Review**.

## Set it up with ntfy

1. Install the [ntfy](https://ntfy.sh) app on the phone.
2. Choose a long random topic name, for example from `python -c "import secrets; print(secrets.token_urlsafe(24))"`, and subscribe to it in the app.
3. Start the server with the address, and optionally the address at which the phone reaches CostraMesh:

```sh
export MESH_NOTIFY_URL=https://ntfy.sh/THE-TOPIC
export MESH_PUBLIC_URL=https://mesh.example.org   # optional, opened when the notice is tapped
```

Any service that accepts a plain POST over HTTPS works. `http` is accepted only for a listener on the same computer.

## What to know

- Whoever knows the topic name can read the notices, so keep it secret. With the public ntfy.sh service, its operator sees when something waits, and nothing else. You can run ntfy yourself.
- The setting belongs to the server, not to one sandbox. The operator is told about every sandbox of that server.
- A phone cannot reach a server that listens only on `127.0.0.1`. Use a [deployment](deployment.md) with HTTPS or a private network.
- The server looks every 15 seconds and sends at most one notice in five minutes, because anyone with a sandbox can make something wait. After a restart, or with several server processes, one waiting item can be told again.
- A failed delivery is tried again. The log names the kind of failure, never the address.
