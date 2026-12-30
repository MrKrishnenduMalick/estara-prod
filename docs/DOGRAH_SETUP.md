# Dograh setup

Dograh runs the live conversation. ESTARA builds the agent inside it for you.

> Checked against Dograh 1.55.0 (source commit c2555ac, December 2026): ESTARA's set-up was run on a
> real Dograh server, and Dograh's own code then made the lookups and sent the call report. No live
> audio or phone call was made. After updating Dograh, run the check at the end of this page.

## 1. Start Dograh

Follow Dograh's quick start (<https://docs.dograh.com/deployment/docker>). In short:

```bash
curl -o docker-compose.yaml https://raw.githubusercontent.com/dograh-hq/dograh/main/docker-compose.yaml
curl -o start_docker.sh https://raw.githubusercontent.com/dograh-hq/dograh/main/scripts/start_docker.sh
chmod +x start_docker.sh && ./start_docker.sh
```

Open <http://localhost:3010>, create the account, then put `ENABLE_SIGNUP=false` in Dograh's `.env`.

**Set recording to match your decision.** Dograh saves call audio to its own storage unless told not
to, whatever ESTARA does. If you do not record calls, put this in Dograh's `.env` as well:

```
ENABLE_CALL_RECORDING_UPLOAD=false
```

Then run `./start_docker.sh` again (a plain restart does not apply `.env` changes).

If you do record, leave it on. ESTARA fetches audio only for callers who agreed, but Dograh keeps
its own copy of every call, so set a deletion rule on Dograh's storage of 90 days or less, and
delete the recordings of callers who said no.

## 2. Make both reachable

| Direction | Address |
| --- | --- |
| ESTARA to Dograh | Same computer: `http://localhost:8000`, or `http://host.docker.internal:8000` when ESTARA runs in Docker |
| Dograh to ESTARA | `PUBLIC_BASE_URL` in `backend/.env`: your tunnel or domain ([TUNNEL.md](TUNNEL.md)) |

On Linux with both in Docker, Dograh's file storage listens only on the host itself, so ESTARA's
container cannot fetch transcripts. Run ESTARA without Docker, or publish port 9000 of Dograh's
`minio` service to the Docker network.

## 3. Connect

In Dograh: **Settings > API Keys**, create a key. In ESTARA:

1. **Integrations > Dograh > Connect**: address and key. It should say Connected.
2. **Integrations > Deepgram** and **Rumik Silk Mulberry**: their keys.
3. **API keys**: two enabled Groq keys—one primary and one fallback.
4. **Integrations > Set up the agent**.

This creates or updates, in Dograh:

| Object | Name |
| --- | --- |
| Credential | `ESTARA` (a token that works only for this company) |
| Tools | the eight lookups, `end_call`, and `transfer_to_sales` if a transfer number is set |
| Model connections and setup | `ESTARA Deepgram`, `Groq primary`, `Groq fallback`, `Rumik voice`, `voice stack` |
| Agent | `ESTARA <company>`: instructions, greeting, look-up before the call, report after it, 16-minute limit |

Dograh checks each provider key when it is saved, so a wrong key is reported here.

**Run it again** after changing: the greeting, names, notes, recording or transfer number; a key or
model; or the public address. Every run also replaces the access token.

## 4. Test, then add the number

- In Dograh, open the agent and use its test call in the browser. In ESTARA the call should appear
  under **Calls**, with a transcript a few seconds after it ends.
- Add the telephone number: [TELEPHONY_SETUP.md](TELEPHONY_SETUP.md).
- Then work through [LIVE_CALL_CHECKLIST.md](LIVE_CALL_CHECKLIST.md).

**Browser calls on the public page (backup demo path).** In Dograh: **Settings > Add to Website >
Headless voice widget**. Copy the address after `js.src` and paste it in ESTARA under
**Integrations > Dograh > Edit > Advanced > Browser call address**.

## Doing it by hand

If you would rather not give ESTARA a Dograh key: **Integrations > Lookups, tokens and manual
setup > Download the setup file** contains every tool, the instructions and the agent, without
secrets. **New lookup token** and **New voice token** show each token once.

## After a Dograh update

```bash
cd backend
python scripts/check_dograh_contract.py --write bundle.json
<Dograh's python> scripts/check_dograh_contract.py --read bundle.json --dograh <dir> --pipecat <dir>
```

This puts everything ESTARA sends through that version's own validation. Against a test server you
can also run `LIVE_DOGRAH_URL=… LIVE_DOGRAH_KEY=… pytest tests/test_live_dograh.py`, and
`scripts/replay_with_dograh.py`, which makes Dograh's code play a whole call without audio.
