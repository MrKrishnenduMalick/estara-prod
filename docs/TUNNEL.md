# Public address (tunnel)

Dograh and message providers must reach ESTARA's API over https. On a demo computer a tunnel does
this without a server.

## For a demonstration: quick tunnel

```bash
docker compose --profile tunnel up -d
docker compose logs tunnel | grep trycloudflare.com      # copy the https address
python3 scripts/setup.py --public-url https://<name>.trycloudflare.com
docker compose up -d --force-recreate api worker
```

Without Docker: `cloudflared tunnel --url http://localhost:8080`, or `ngrok http 8080`.

Then: **Integrations > Public address > Test**, and **Set up the agent again**.

A quick tunnel gets a **new address every time it starts**. When that happens the Dograh card shows
Degraded with "did your tunnel address change?". Repeat the last three steps.

## For a pilot: a named tunnel

With a domain on Cloudflare the address stays the same:

```bash
cloudflared tunnel login
cloudflared tunnel create estara
cloudflared tunnel route dns estara api.client-domain.com
cloudflared tunnel run --url http://localhost:8080 estara
```

Set `PUBLIC_BASE_URL=https://api.client-domain.com` and `TRUST_PROXY_HEADERS=true`.

## Cloudflare protection

In the Cloudflare dashboard for that domain:

| Rule | Setting |
| --- | --- |
| WAF managed rules | On |
| Rate limit on `/api/auth/*` | 20 requests a minute for each address |
| Rate limit on `/api/public/*` | 60 requests a minute for each address |
| Bot challenges | **Skip** for `/api/dograh/*`, `/api/voice/*` and `/api/webhooks/*`. Dograh and the providers cannot solve them |
| Cache | Bypass for `/api/*` |

ESTARA has its own limits as well; these stop floods before they arrive.

Dograh needs its own public address for telephone audio, over https and wss. Its quick start opens one.
