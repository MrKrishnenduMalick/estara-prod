# Known limitations

## Not tested, because it needs your accounts

| What | What was done instead |
| --- | --- |
| A phone call; sound, delay, interruption (limit 250 ms), 15 minutes without a drop | Nothing can replace this. Use [the checklist](docs/LIVE_CALL_CHECKLIST.md) |
| Real Deepgram, Groq, Gemini, OpenAI, Rumik, Twilio, Telnyx, Vobiz, WhatsApp and email accounts | Local stand-ins written from each provider's documentation |
| A live Supabase project | PostgreSQL 16 with the same rules, and simulated sign-in tokens |
| Docker images | Files checked for syntax only: Docker Hub could not be reached. CI builds them on your first push |
| A public tunnel, Cloudflare rules, a server | Instructions only |
| How well a real model reads a call | The code around it was tested with prepared answers. Review the first 50 real calls by hand |

Dograh itself **was** run (1.55.0): its own code accepted the set-up, made all eight lookups and
delivered the call report, without audio.

## Decisions and limits you should know

1. **Groq shut down the approved model** for ordinary accounts. Until you choose, Gemini answers. See
   [the key guide](LLM_PROVIDER_AND_KEY_MANAGEMENT.md).
2. **Dograh has no built-in Rumik.** ESTARA translates between them, so speech passes through the ESTARA
   server. If that server stops, the agent cannot speak.
3. **Live calls use one key for each provider.** Changing among ten keys works for ESTARA's own tasks,
   not in the middle of a call.
4. **The fact check of live speech happens after the call.** During a call, the instructions and the
   lookups are the protection. This is the plan's own three-layer design; it lowers the risk, and cannot
   make a wrong sentence impossible.
5. **Dograh records unless told not to.** Set `ENABLE_CALL_RECORDING_UPLOAD=false` when recording is
   off, and a deletion rule on its storage when on. ESTARA cannot do this for you.
6. **Dograh does not sign its webhooks.** A secret token over https is the proof instead.
7. **Changing telephone provider in an emergency is manual.**
8. **Missed calls that never reach Dograh** are not in ESTARA's figures.

## Not included

- Automatic outbound calls, marketing attribution, invoicing, mobile apps: outside the plan.
- A button to export or delete one person's data; an operator does it.
- Reading email replies; a person records an opt-out received by email.
- Buying numbers, creating accounts or submitting WhatsApp templates.
- A message to the customer when staff confirm a visit.
- Provider bills or remaining credit.

## Needs people

- A lawyer for each country: greeting, consent, messages, agreements. The templates are not legal
  advice.
- An independent security test before large-scale use.
- Native speakers to judge the voice and answers in each language.
- A trademark check of the public name.
