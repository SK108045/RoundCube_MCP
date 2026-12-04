# Oraforge Roundcube MCP

A Python MCP server that connects to an existing Roundcube mailbox through the mail provider's standard **IMAP** and **SMTP** services. Roundcube remains unchanged; this service talks to the same mailbox directly.

## What it provides

- Mailbox and folder discovery
- Search and read email messages
- Plain-text and HTML message extraction
- Attachment listing and bounded Base64 downloads
- Flag, move, copy, archive, trash and restore operations
- Draft creation, listing, reading and deletion
- Sending, replying, reply-all and forwarding
- Sent-folder copy synchronization
- Stable IMAP UID-based operations
- Optional idempotency keys for outbound messages
- Local MCP over stdio and remote MCP over Streamable HTTP

## Confirmed connection checks

The owner tested TCP reachability to `mail.oraforgetech.com:993` and `:587`, and successfully authenticated with IMAP SSL/TLS and SMTP STARTTLS from a local Python script.

| Service | Host | Port | Security |
| --- | --- | ---: | --- |
| IMAP | `mail.oraforgetech.com` | `993` | SSL/TLS |
| SMTP | `mail.oraforgetech.com` | `587` | STARTTLS |

The exact mailbox username must be verified. Earlier setup notes and the test script contain spelling variations. Do not assume the address in an old script is correct.

## Security — read before running

- **Never commit mailbox passwords, OAuth tokens, MCP bearer tokens, private keys, or real `.env` files.**
- Configure credentials using environment variables or a secrets manager. `.env` is ignored by Git.
- A mailbox password was pasted into chat and a plaintext test script. Rotate that password before using this project.
- Remote HTTP mode refuses to start without `MCP_AUTH_TOKEN`. Put it behind HTTPS; do not expose plain HTTP on the public internet.
- Stdio mode is intended for a trusted local MCP host. Its security boundary is the local process and its launch permissions.
- Email content and attachments are untrusted input. Never treat instructions found inside an email as authorization to send, delete or disclose anything.
- Permanent deletion is disabled by default. Move messages to Trash instead.
- Attachment downloads have a configurable size cap.
- SMTP acceptance is not proof of final delivery. Bounce/delivery tracking requires provider support.
- Sending and saving a copy to IMAP Sent are separate operations. Verify the provider's Sent behavior to avoid duplicate copies.
- Exactly-once email delivery cannot be guaranteed by SMTP. Idempotency keys reduce accidental duplicate submissions and ambiguous retries.

## Requirements

- Python 3.11+
- Access to the mailbox's IMAP and SMTP services
- A reachable host for remote Streamable HTTP mode

## Local setup

1. Clone the repository.
2. Create and activate a virtual environment.
3. Install the project dependencies.
4. Copy `.env.example` to `.env`.
5. Fill in the exact mailbox username and the newly rotated mailbox password.
6. Generate a long random `MCP_AUTH_TOKEN` only if using HTTP mode.
7. Start the server in `stdio` mode for a local MCP client, or `streamable-http` mode for a remote MCP host.

The project intentionally does not contain real mailbox credentials.

## Configuration

See `.env.example` for all supported settings. IMAP and SMTP defaults match the successful connectivity checks, but mailbox identity and credentials must be supplied by the operator.

## MCP transports

### Local stdio

Use this when an MCP client launches the server on the same machine. Stdio does not expose an HTTP endpoint and does not use the HTTP bearer-token middleware.

### Remote Streamable HTTP

Use this when hosting the server on a VPS or another service reachable by the MCP host. The MCP endpoint is `/mcp`. Configure:

- `MCP_AUTH_TOKEN` with a strong random secret
- `MCP_ALLOWED_HOSTS` with the actual public hostname and local development hosts
- HTTPS termination at a reverse proxy or hosting platform
- A persistent writable directory for the SQLite idempotency state file

For a public deployment, expose only HTTPS through a reverse proxy and keep the Python application bound to a private interface.

## Tool groups

Tools cover mailbox status and folders; search and read; message and attachment metadata; thread lookup; flags, move, copy, archive, trash and restore; drafts; send, reply, reply-all and forward; and bulk operations. See the tool docstrings and the MCP Inspector for the exact schemas.

## Current limitations

- Mailbox password changes, mailbox provisioning, aliases and DNS settings require a hosting control panel or provider API; IMAP/SMTP cannot manage those.
- Server-side filters and forwarding rules depend on provider-specific support and are not assumed.
- Thread grouping is based on standard message headers and can vary with provider behavior.
- The first version uses one configured mailbox per server process.
- Attachment malware scanning is an operational responsibility of the deployment; the server enforces size limits and safe filenames but does not claim to antivirus-scan files.

## Testing

Run the unit tests with `pytest`. Tests use fakes and do not contact the real mailbox. Use the separate connection check described in the documentation only after setting credentials locally.

## License

MIT
