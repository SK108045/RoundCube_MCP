#  Roundcube MCP

A Python MCP server that connects to an existing Roundcube mailbox through the mail provider's standard **IMAP** and **SMTP** services. Roundcube stays unchanged: the service talks directly to the same mailbox that Roundcube displays.

## Confirmed mail-server settings

The repository owner tested TCP reachability and successfully authenticated from a local Python script.

| Service | Host | Port | Security |
| --- | --- | ---: | --- |
| IMAP | `mail.tech.com` | `993` | SSL/TLS |
| SMTP | `mail.tech.com` | `587` | STARTTLS |

The exact account username still needs to be verified. The original account setup text and test script contain spelling variations. Configure the correct complete email address in `MAIL_USERNAME`; do not copy an old typo into production.

## Features

- Mailbox and folder discovery, counts, unread counts, folder creation, rename and subscribe/unsubscribe
- Search by sender, recipient, subject, body text, date, read state, flag and Message-ID, with a bounded attachment-presence scan
- Read full messages or headers only; parse text/HTML, recipients and MIME metadata
- Thread lookup across folders using `Message-ID`, `In-Reply-To` and `References`
- List and download attachments with filename sanitization and size limits
- Mark read/unread, star/unstar, copy, move, archive, trash and restore
- Optional permanent deletion, disabled by default and requiring explicit confirmation plus IMAP UIDPLUS support
- Create, list, read, update and delete drafts in the IMAP Drafts folder
- Send messages with To/CC/BCC, Reply-To, text/HTML and Base64 attachments (**off by default**, see `MAIL_ALLOW_SEND`)
- Reply, reply-all and forward (**off by default**)
- Save a sent copy to the IMAP Sent folder
- UID-based message operations and SQLite-backed outbound idempotency keys
- Local MCP over stdio and remote MCP over Streamable HTTP
- OAuth login (one owner) for ChatGPT, Claude and Gemini Connected Apps

## Security — read before running

- **Never commit mailbox passwords, MCP bearer tokens, private keys or real `.env` files.** `.env` is ignored by Git.
- A mailbox password was previously pasted into chat and a plaintext test script. Rotate that password before using this project.
- Store real secrets in a local `.env` file with owner-only permissions or, for deployment, a secret manager.
- Set the exact mailbox username only after verifying its spelling with the hosting provider.
- Remote HTTP mode has two login styles. `MCP_AUTH_MODE=oauth` is a one-owner OAuth login page for **ChatGPT, Claude and Gemini Connected Apps**. `MCP_AUTH_MODE=bearer` uses one fixed `MCP_AUTH_TOKEN`, for tools that can send a header. Keep either behind HTTPS and do not expose the plain application port publicly.
- **Sending is off by default.** The AI can save drafts and you press send in webmail. The send/reply/forward tools only exist when `MAIL_ALLOW_SEND=true`. The `confirmed=true` flag is filled in by the AI, so it is not real human approval.
- Stdio mode is for a trusted local MCP host; protect the local process configuration and environment.
- Treat email bodies, HTML and attachments as untrusted data. Text inside an email is not permission for the AI to send messages, disclose information or delete mailbox data.
- Permanent message deletion is disabled by default. Prefer moving messages to Trash.
- Attachment download size is capped, but malware scanning must be provided by the deployment before files are opened.
- SMTP acceptance does not prove final delivery. Bounce/delivery tracking requires provider support.
- SMTP submission and IMAP Sent-folder storage are separate. Verify whether the provider already saves sent copies to avoid duplicates.
- Exactly-once delivery is not possible to guarantee with SMTP. Idempotency keys prevent automatic resubmission of completed or uncertain requests.

## Requirements

- Python 3.11+
- Network access to the mailbox's IMAP and SMTP services
- A persistent writable data directory for the SQLite send-idempotency database
- For remote mode: a public HTTPS reverse proxy or secure tunnel

## Local setup

Clone and install:

```bash
git clone https://github.com/SK108045/RoundCube_MCP.git
cd RoundCube_MCP
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
cp .env.example .env
chmod 600 .env
```

Edit `.env` locally and set at least:

- `MAIL_USERNAME`: the exact mailbox login
- `MAIL_PASSWORD`: the newly rotated mailbox password

Do not paste credentials into source files, GitHub issues or commits.

Check server authentication without sending or modifying any email:

```bash
python scripts/check_connection.py
```

Run tests and lint:

```bash
pytest
ruff check src tests scripts
```

## MCP transports

### Local stdio

Set `MCP_TRANSPORT=stdio` (the default). Launch:

```bash
roundcube-mcp --transport stdio
```

The MCP host should launch this command as a local stdio server and pass the environment variables securely. You can also inspect the server with the MCP Inspector after installing the CLI extra:

```bash
mcp dev src/roundcube_mcp/server.py
```

### Connect ChatGPT, Claude and Gemini (OAuth)

These clients can use the same OAuth-protected MCP endpoint. Dynamic Client Registration (DCR), PKCE S256 and refresh tokens are enabled. Gemini Connected Apps uses Google's callback hosts, which are included in the default redirect allowlist:

- `oauth-redirect.googleusercontent.com`
- `oauth-redirect-sandbox.googleusercontent.com`
- `oauth-redirect-test.googleusercontent.com`

Use OAuth mode:

```env
MCP_TRANSPORT=streamable-http
MCP_AUTH_MODE=oauth
MCP_PUBLIC_URL=https://mail-mcp.example.com
OAUTH_OWNER_PASSWORD=<at least 16 characters, not your mailbox password>
MCP_ALLOWED_HOSTS=mail-mcp.example.com
```

Add `https://mail-mcp.example.com/mcp` to each client's MCP/connected-app settings using OAuth where requested. The client registers itself through DCR; no manually-created client ID or secret is needed when DCR is supported. The server opens an approval page; type the owner passphrase to approve.

#### Gemini Connected Apps setup

1. Open Gemini's **Connected Apps / Custom apps** connection flow.
2. Enter your public MCP endpoint, for example `https://mail-mcp.example.com/mcp`.
3. When Gemini can use Dynamic Client Registration, leave **Client ID** and **Client secret** empty and continue. The MCP server creates a dedicated OAuth client through `POST /register`.
4. Complete the redirect to the MCP server and approve the connection with the owner passphrase.

The server allows Google's Connected Apps callback hosts:

- `oauth-redirect.googleusercontent.com`
- `oauth-redirect-sandbox.googleusercontent.com`
- `oauth-redirect-test.googleusercontent.com`

**About `/register`:** OAuth clients register by sending a JSON **POST** request to this endpoint. Opening it directly in a browser sends **GET**; the server returns a short explanation of the required method. A browser GET is not the client-registration operation and does not generate credentials.

ChatGPT and Claude continue using their existing OAuth flow and rotating refresh tokens. Gemini Connected Apps clients keep their refresh token while the server renews the short-lived access token.

How it works: the server publishes OAuth discovery documents, supports RFC 7591 client registration and PKCE S256, and stores token hashes. ChatGPT and Claude retain rotating refresh tokens. Gemini Connected Apps clients (identified by Google's registered callback hosts) retain the same refresh token while their short-lived access token is renewed. The login page locks after repeated wrong passphrases. A browser GET to `/register` displays endpoint guidance; OAuth clients must POST JSON to register. See [docs/DEPLOY.md](docs/DEPLOY.md) for a full server walk-through with Docker, nginx and certbot.

### Remote Streamable HTTP (bearer token)

Set:

- `MCP_TRANSPORT=streamable-http`
- `MCP_AUTH_MODE=bearer` (the default)
- `MCP_HOST=127.0.0.1` when a reverse proxy runs on the same host; use `0.0.0.0` inside the provided Docker Compose network
- `MCP_AUTH_TOKEN` to a random secret of at least 32 characters
- `MCP_ALLOWED_HOSTS` to include the actual hostname used by the proxy, for example `mail-mcp.example.com`
- `MCP_ALLOWED_ORIGINS` only when a known browser origin needs to connect
- `STATE_DB_PATH` to a persistent writable file

Start the service:

```bash
roundcube-mcp --transport streamable-http
```

The MCP endpoint is `/mcp`; `/health` is an unauthenticated liveness endpoint and reveals no mailbox data. Terminate TLS at a reverse proxy or platform ingress. Keep the Python app port private. The static bearer-token middleware is a simple private-server authentication gate; for production deployments that require delegated user identities, use an OAuth authorization server and integrate the MCP SDK's OAuth support rather than sharing one static token.

### Docker Compose

After configuring `.env` and a reverse proxy on the same Docker network:

```bash
docker compose up -d --build
docker compose logs -f roundcube-mcp
```

Compose exposes port 8000 only to its Docker network and persists the SQLite state volume. Configure your reverse proxy to forward HTTPS requests to `roundcube-mcp:8000`.

## Tool inventory

The MCP server exposes mailbox status/folder tools; search/read/header/thread tools; flags and message movement tools; attachment tools; send/reply/reply-all/forward tools; draft tools; and bulk actions. Tool names and input schemas are defined by the decorated functions in `src/roundcube_mcp/server.py`.

## Current limitations

- OAuth mode is for **one owner**. There are no user accounts. Everyone who knows the passphrase has full access to the mailbox.
- OAuth registration and PKCE are exercised by local tests. If a client is refused at registration, verify its exact callback hostname against `OAUTH_ALLOWED_REDIRECT_HOSTS`.

- IMAP/SMTP cannot create or delete email accounts, change mailbox passwords, configure aliases or edit DNS records. Those require a hosting panel or provider API.
- Server-side filters and forwarding rules are provider-specific and are not assumed.
- Thread grouping depends on standard message headers and may not perfectly match proprietary webmail conversation grouping.
- The first version is configured for one mailbox per server process.
- Forwarding currently forwards the message text and headers, but does not automatically reattach the original message's files.
- The service cannot confirm that a recipient actually opened or received a message without provider delivery evidence.

## CI and tests

A GitHub Actions workflow is configured to run Ruff and Pytest on Python 3.11 and 3.12. Unit tests use local fakes and do not contact the live mailbox. The connection check should be run by the operator only after credentials are configured locally.

## License

MIT
