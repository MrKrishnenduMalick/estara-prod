# Privacy, recording and retention

The client is the **data controller**. BILEKSA is the **data processor**. Templates for the agreement
and the privacy notice are in [collateral/](../collateral/). They are starting points for a lawyer,
not legal advice.

## What a caller is told

The greeting always says that the caller is speaking to an AI and that the call is transcribed. The
wording can be changed under **Company settings**, but not to remove either fact. It cannot be
interrupted, so it is always heard. If recording is on, it also asks "May we also record it?".

## Recording

**Off by default.** To turn it on, an administrator confirms in **Company settings** that it is lawful
and that callers are asked.

| Situation | What ESTARA keeps |
| --- | --- |
| Recording off | Nothing. The audio is not even fetched |
| On, the caller says yes | The recording, linked to the call and to the consent |
| On, the caller says no, or nothing clear | Nothing |
| Dograh sends no file | "Not received". ESTARA never shows a recording that does not exist |

The database refuses a stored recording without a consent record, and a deletion date more than 90
days away.

**Dograh keeps its own copies.** See [DOGRAH_SETUP.md](DOGRAH_SETUP.md#1-start-dograh): switch its
recording off when you do not record, and set a deletion rule on its storage when you do. The same
applies to Dograh's own transcripts.

## How long things are kept

| Data | Time | After that |
| --- | --- | --- |
| Recordings | 90 days at most; you can choose less | File and link deleted |
| Transcripts, and quotes taken from them | 12 months | Deleted. The lead, requirements and visits stay |
| Audit log | 24 months | Deleted |
| Language-model trace | Content 2 days, statistics 90 days | Deleted |
| Lead and customer records | Until you delete them | |

The background worker applies this. If it is not running, nothing is deleted.

## Permissions for messages

Each channel (email, WhatsApp, SMS) needs its own agreement, stored with what the person said and
when. A reply of STOP withdraws it at once and cancels scheduled messages. ESTARA checks again at the
moment of sending.

## Where data goes

| Receiver | Gets |
| --- | --- |
| Telephone provider, Dograh | The call |
| Deepgram | Call audio |
| Groq or Gemini | The conversation during the call; afterwards the transcript with phone numbers and email addresses removed, unless you switch this off in Company settings |
| Rumik | The words the agent speaks |
| Email, WhatsApp, Twilio | Follow-up messages |
| Supabase | Everything ESTARA stores |

List these as sub-processors in the agreement, with their regions.

## A person asks for their data, or to be deleted

There is no button for this yet. Everything about a person is on their customer page and can be copied
from there. To delete, an operator uses the owner connection: delete the lead's recordings from the
dashboard first, then the calls, the lead and the contact. Do this with the client's written
instruction and note it.

## Needs a lawyer before go-live

| Country | Points to review |
| --- | --- |
| UAE | Federal Decree-Law 45/2021 on personal data; TDRA and Do Not Call rules; free-zone laws (DIFC, ADGM) |
| United States | State recording laws (some need everyone's consent), TCPA for messages and AI voices, state privacy laws, AI disclosure laws |
| United Kingdom | UK GDPR, Data Protection Act 2018, PECR for messages |
| Australia | Privacy Act 1988, state listening-device laws, Spam Act 2003 |
| India | Digital Personal Data Protection Act 2023 and its rules, TRAI rules for commercial communication |

Have the greeting, the recording question and the message wording approved for each country. Calls
*to* customers stay off until a separate review.
