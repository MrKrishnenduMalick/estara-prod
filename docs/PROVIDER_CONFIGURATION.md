# Provider configuration

Everything here is entered under **Integrations** by an administrator. Saving always runs a test. The
test asks the provider one harmless question and shows one of eight states:

| State | Meaning | Do |
| --- | --- | --- |
| Not configured | Nothing saved | Choose Connect |
| Configuration required | Something is missing or not accepted | Read the line under the name |
| Connected | Accepted, but not proved in use | Continue; a real call proves it |
| Healthy | The provider answered correctly just now | Nothing |
| Degraded | Works with a problem, for example a changed address or a rate limit | Read the line under the name |
| Authentication failed | The key or password was refused | Make a new one and replace it |
| Quota exhausted | No credit or quota left | Add credit, or another key |
| Temporarily unavailable | No answer, or the provider has a fault | Try again later |

A saved key is never shown again; leave its box empty to keep it. If you change the address of a
service, you must enter its key again, so a key can never be sent to a new address by accident.

| Service | You need | The test | Notes |
| --- | --- | --- | --- |
| Dograh | Address, API key | Signs in, then compares the agent with what ESTARA expects | [Guide](DOGRAH_SETUP.md) |
| Deepgram | API key | Lists projects | Model Nova-3. Language `multi` understands several languages in one call |
| Rumik Silk Mulberry | API key, voice | Speaks "Hello.", which may cost a little | Rumik has no free way to check a key |
| Groq, Gemini, OpenAI, others | API keys | Lists models (free) | On the **API keys** page. [Guide](../LLM_PROVIDER_AND_KEY_MANAGEMENT.md) |
| Twilio | Account SID, auth token, number | Reads the account and finds the number | Also sends SMS in the US and Australia |
| Telnyx | API key, number | Lists numbers | |
| Vobiz | Auth ID, token, number | Reads the account | Shown for India |
| Another carrier | Name, number | None: ESTARA cannot test it | Prove it with a real call |
| Email | Mail server, sign-in, sender | Signs in; sends nothing | Many services need an "app password" |
| WhatsApp Business | Phone number ID, access token, app secret | Reads the number | Use a permanent system-user token |
| Supabase | Set on the server | Database role, row security, sign-up setting, bucket privacy | [Guide](SUPABASE_SETUP.md) |
| Public address | Set on the server | Opens it from outside | [Guide](TUNNEL.md) |

## Follow-up messages

1. Connect email, WhatsApp or (US and Australia) Twilio with an SMS sender number.
2. **Follow-up messages > Message wording**: edit and approve. Nothing is sent before that. For
   WhatsApp, the name, language and wording must match a template Meta has approved.
3. Give the providers these addresses, so replies and STOP are understood:

| Provider | Where | Address |
| --- | --- | --- |
| WhatsApp | Meta app > WhatsApp > Configuration | `<PUBLIC_BASE_URL>/api/webhooks/whatsapp/<company short name>` |
| Twilio | The number's "A message comes in", and the messaging status callback | `<PUBLIC_BASE_URL>/api/webhooks/twilio/<company short name>` |

Meta also asks for a verify token. Print it on the server:

```bash
python -c "from app.routers.webhooks import verify_token; import getpass; print(verify_token(getpass.getpass('App secret: ')))"
```

Every incoming message is checked against the provider's signature. ESTARA sends only to people who
agreed, at most two messages for an enquiry in 30 days, tries each at most three times, and gives a
person a task when nobody answers within three days. Email replies go to your own mailbox: ESTARA does
not read it, so record an opt-out you receive there on the customer's page.

## Usage

**API keys > Recent requests** shows what each model was asked, which keys were tried and how long it
took. Rate-limit figures appear where a provider reports them. ESTARA does not know your bill or
remaining credit at any provider.
