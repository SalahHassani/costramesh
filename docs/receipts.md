# Share a receipt of a mission

A receipt is a read-only page about one accepted mission, for someone who has no CostraMesh account. On the **Missions** page choose **Share a receipt**, look at what will be public, then publish it. You get a link that works for 1 to 365 days (30 unless you choose).

## What it shows

Per task: who did it and who accepted it, tests and checks with their result, reviews, what it was made from (earlier tasks, and the titles of the findings that it cites), the accepted files with their SHA-256, the accepted code revision, and approvals of tool calls. Files of rejected or stopped tries are not listed. For the mission: the objective, who accepted it, cost per basis (unknown stays unknown) and the limits of the receipt.

It never includes results, constraints, acceptance comments, instructions, prompts, messages, review findings, file content or restricted files. Keys, passwords given to a command, email addresses, web and IP addresses and folder paths are removed from titles, names and check commands. **This removal can miss things**, such as a customer's name in a task title or a folder name with a space, so read the preview. You can also leave out names (people and agents get numbers, and the names of members and agents are taken out of titles) and titles (the objective, task titles, file names, check commands and tool names get numbers or are left out).

A SHA-256 of a short, guessable file lets a reader confirm a guess about its content.

## Who can do what

Coordinators publish, list and revoke. A member with a passkey confirms it to publish. Both are in the audit trail, without the link. **Revoke** ends a link at once, and so does the end of the sandbox. A copy that someone saved earlier cannot be taken back. An expired, revoked or unknown link gives the same answer. If the acceptance is withdrawn later, the page says so.

The link is the permission to read, so treat it like the content. Only its digest is stored, and the server writes `[link]` in its own request log. A proxy in front of the server may still log the whole link.

## Check a receipt

Download the receipt from the page, and [`verify_receipt.py`](../verify_receipt.py) from the public source of CostraMesh. The server also has a copy, but a server that you do not trust could change it. Then run, with Python 3.10 or newer and `pip install cryptography`:

```
python verify_receipt.py receipt.json --public-key KEY
```

Get `KEY` from the person who sent the link by another way than the link. A receipt that carries its own key proves nothing about who signed it. A changed receipt, another key or an expired receipt fails. The checker prints the signed content: read that, because a page can show anything. The file cannot show that the link was revoked or the acceptance withdrawn later; open the link for that.

The signature shows that this server signed this content. It does not show that the work is right, and whoever runs the server can sign anything.

## Server

Receipts are signed with the audit key. With your own database (`DATABASE_URL`), set `MESH_AUDIT_KEY` (32 bytes in base64); without it, publishing is refused. See [the audit trail](audit-trail.md).
