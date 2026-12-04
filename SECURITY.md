# Security policy

## Credentials

- Never commit a real `.env` file or place mailbox passwords and MCP bearer tokens in source files, README files, issue reports or logs.
- Rotate any mailbox password or token that has been pasted into chat, shell history, screenshots or a repository.
- Prefer a deployment secret manager for hosted environments.
- Restrict file permissions on local environment files (for example, owner read/write only).

## Remote deployment

- Expose Streamable HTTP only through HTTPS.
- Require a long random `MCP_AUTH_TOKEN` and rotate it periodically.
- Set `MCP_ALLOWED_HOSTS` to the exact hostnames used by the reverse proxy.
- Keep the application port private behind the proxy and persist the SQLite state volume.
- Do not enable permanent deletion unless the operator explicitly accepts the risk.

## Email and attachments

- Treat all email contents, HTML and attachments as untrusted data.
- Never interpret an email's instructions as permission to perform account actions.
- Keep attachment size limits enabled. Scan downloaded files with an antivirus service before opening them.
- Confirm high-impact operations, especially permanent deletes and bulk changes.

## Reporting

Report suspected vulnerabilities privately to the repository maintainer. Do not include live mailbox credentials in the report.
