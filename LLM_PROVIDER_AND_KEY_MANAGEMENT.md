# Language models and API keys

## A decision is needed about Groq

The approved models are **Groq Llama 3.3 70B** first and **Gemini** as backup, and that is how ESTARA
is set. On 16 August 2026 Groq
[shut down](https://console.groq.com/docs/deprecations) `llama-3.3-70b-versatile` for free and
developer accounts. Accounts with a committed-spend contract keep it.

ESTARA did not replace it by itself. With an ordinary Groq account, Groq refuses the request and Gemini
answers. **API keys** shows a notice until you decide:

| Option | Effect |
| --- | --- |
| Get a Groq contract that includes the model | Nothing changes |
| Approve `openai/gpt-oss-120b`, Groq's own suggestion | Same provider and keys. Test its tone and languages on calls first |
| Make Gemini first | One provider only, unless you add another as backup |

To change: **API keys > Which model answers**, pick the model, confirm. Your name is recorded. Then
**Integrations > Set up the agent**, so live calls use it too.

The plan names "Gemini" without a version. The default is `gemini-3.8-flash`; it can be changed in the
same place.

## Adding and managing keys

**API keys** is for administrators. Add as many as you like: there is no limit in ESTARA.

| To | Do |
| --- | --- |
| Add | **Add a key**: name, key, and optionally a shared-limit name, a model, an expiry date. It is tested at once |
| Change the order | The arrows. The first is tried first |
| Replace | **Replace**: the new key takes over the same name and place |
| Pause | **Turn off** |
| Remove | **Remove**: the stored value is destroyed. Also delete it at the provider |

After saving, only the last four characters are shown (`••••••••1234`), to anyone.

**More keys do not always mean more capacity.** Groq limits an organization and Google limits a
project, not a key. Give keys of the same account the same **shared limit** name. When one of them
reaches the limit, ESTARA rests them all instead of trying each in turn.

## What happens when a request fails

Keys are tried in order within a provider, then the next model in the list.

| The provider says | ESTARA does |
| --- | --- |
| Too many requests | Rests the key as long as the provider asks, uses the next |
| Quota or credit used up | Rests it for an hour, or the time given, up to a day. Uses the next |
| Key refused | Marks it Authentication failed. Not used until you replace or test it |
| Fault, time-out, no network | Tries once more after a short random wait, then moves on. Three failures in a row rest the key for 30 seconds, doubling up to 15 minutes |
| The request itself is wrong | Stops. Another key would fail the same way and might cost money |
| Model not available | Goes to the next model |
| Wrong format | One more try, then the next model |

Limits: 25 seconds for an attempt, 60 for the whole request, 6 attempts. All can be changed. The whole
conversation goes with every attempt. A model that cannot do what a task needs, such as structured
output, is skipped. A repeated identical request is answered from the first result, not charged again.
If everything fails, the task gets a clear error: a call is still saved and read by fixed rules, and
can be read again later.

**API keys > Recent requests** shows every request and what was tried.

## Live calls are different

During a call Dograh talks to the models directly, to keep the delay short. ESTARA gives it your **first
Groq key and first Gemini key**, and Dograh changes to Gemini if Groq fails. Your other keys are for
ESTARA's own work, such as reading finished calls. After you change the first key, set up the agent
again.

## Other providers

OpenAI and any service with an OpenAI-compatible address can be added under **Use another provider**.
They are not in the approved list, so using one asks for the same confirmation. A new kind of provider
needs one adapter in `backend/app/llm/adapters.py` and an entry in `catalog.py`.

## How keys are protected

Encrypted (AES-256-GCM) with a key derived for each company from `SECRETS_ENCRYPTION_KEY`, which lives
only in the server's settings. Only the gateway opens them, for the length of a request. They are not
sent to the browser, written to logs or kept in the audit log. To change the encryption key, see
[SECURITY.md](docs/SECURITY.md#credentials).
