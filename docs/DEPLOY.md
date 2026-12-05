# Deploy on a VPS and connect ChatGPT

This guide uses Docker, nginx and certbot on Ubuntu. The example name is
`mail-mcp.example.com`. Use your own name everywhere.

ChatGPT needs an **https address with a real name**. A bare IP address will not work for OAuth.

## 1. Point a name at the server

**No domain? Use sslip.io.** It is a free service that turns an IP address into a name.
For the IP `167.17.74.222` the name is `167-17-74-222.sslip.io`. No DNS setup is needed, and
certbot can issue a certificate for it. Use that name as `mail-mcp.example.com` in the steps below.

If you have your own domain instead:

In your DNS panel, add an **A record**:

| Name | Type | Value |
| --- | --- | --- |
| `mail-mcp` | A | your server IP |

Check it from your laptop: `dig +short mail-mcp.example.com`

## 2. Get the code on the server

```bash
git clone https://github.com/SK108045/RoundCube_MCP.git
cd RoundCube_MCP
cp .env.example .env
chmod 600 .env
```

## 3. Fill in `.env`

Change the mailbox password in your hosting panel first, then use the new one.

```env
MAIL_USERNAME=the-exact-mailbox-login
MAIL_PASSWORD=the-new-mailbox-password
MAIL_FROM_NAME=Oraforge Partnerships

MCP_AUTH_MODE=oauth
MCP_PUBLIC_URL=https://mail-mcp.example.com
OAUTH_OWNER_PASSWORD=<run: openssl rand -base64 24>
MCP_ALLOWED_HOSTS=mail-mcp.example.com
```

Keep `MAIL_ALLOW_SEND=false` for draft-only mode. The AI can then save drafts, and you send them yourself.

When you explicitly want ChatGPT to send mail, set `MAIL_ALLOW_SEND=true` in this same
`.env` file, then recreate the service:

```bash
docker compose up -d --force-recreate
```

Reconnect or refresh the custom MCP app in ChatGPT so it discovers the send/reply/forward tools.
Keep this switch off when you only want draft creation. The `confirmed=true` tool argument is
not a separate human approval step, so only enable sending when you are comfortable granting
the connected assistant permission to send from this mailbox.

Write the `OAUTH_OWNER_PASSWORD` down. You type it each time you connect a new app.

## 4. Start it

```bash
docker compose up -d --build
docker compose logs -f roundcube-mcp
```

Test on the server: `curl http://127.0.0.1:8000/health`. You should see `{"status":"ok",...}`.

The port is open to this machine only (`127.0.0.1`). The next step makes it public through nginx.

## 5. nginx and https

Create `/etc/nginx/sites-available/mail-mcp`:

```nginx
server {
    listen 80;
    server_name mail-mcp.example.com;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;          # needed for streaming
        proxy_read_timeout 3600s;
    }
}
```

Turn it on and get a certificate:

```bash
sudo ln -s /etc/nginx/sites-available/mail-mcp /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d mail-mcp.example.com
```

This server block is separate from any other site on the machine, so it does not change them.

Check from your laptop:

```bash
curl https://mail-mcp.example.com/health
curl https://mail-mcp.example.com/.well-known/oauth-authorization-server
```

Open the firewall for ports 80 and 443 only (`sudo ufw allow 'Nginx Full'`).

## 6. Connect ChatGPT

In ChatGPT, open the settings for connectors / apps and add a custom MCP server
(you may need developer mode on). The menu names change from time to time.

- **URL:** `https://mail-mcp.example.com/mcp`
- **Authentication:** `OAuth`

ChatGPT opens your approval page. Check the app name, type the owner passphrase, and approve.

Try: "List my mail folders" and "Save a draft to me@example.com saying hello".

## If something goes wrong

| Symptom | Likely cause |
| --- | --- |
| ChatGPT says it cannot register or connect | Run `docker compose logs roundcube-mcp`. If you see `invalid_redirect_uri`, the log or error names the host. Add it to `OAUTH_ALLOWED_REDIRECT_HOSTS` only if you trust it, then restart. |
| `421` or "Invalid Host header" | `MCP_ALLOWED_HOSTS` does not contain your exact name. |
| Login page says too many wrong attempts | Wait 15 minutes, or restart the container. |
| Certificate step fails | DNS has not reached the server yet. Wait and retry. |
| Everything was working, then asks to log in again | The refresh token lasted 30 days. Connect again. |

## Updating

```bash
git pull
docker compose up -d --build
```

Your data (`data/`) lives in a Docker volume and stays.
