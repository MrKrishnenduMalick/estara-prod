# Data processing agreement (template)

> Template, not legal advice. A lawyer must adapt it to each law that applies: UK GDPR, UAE Federal
> Decree-Law 45/2021, India's DPDP Act 2023, the Australian Privacy Act 1988, or US state laws.

**Controller:** [client]. **Processor:** BILEKSA [legal entity]. Part of the agreement dated [date].

**1. Instructions.** BILEKSA processes personal data only on the Client's documented instructions,
including the settings the Client chooses in ESTARA, and says so if it believes an instruction breaks
the law.

**2. Confidentiality.** Only people who need access have it, and they are bound to secrecy.

**3. Security.** The measures in Annex 2.

**4. Sub-processors.** The Client approves those in Annex 3. BILEKSA gives [30] days' notice of a change;
the Client may object. The same duties apply to them.

**5. People's rights.** BILEKSA helps the Client answer requests to see, correct, delete or move data,
and passes on any request it receives within [2] working days.

**6. Breach.** BILEKSA tells the Client without undue delay, and within [24/48] hours of becoming aware,
with what is known: what happened, whose data, likely effects, and what is being done.

**7. Assessments and audits.** BILEKSA helps with impact assessments and gives the information needed to
show compliance. Audits: [once a year, with notice].

**8. Transfers abroad.** Only with the safeguards the law requires: [clauses, regions].

**9. End.** BILEKSA returns or deletes the data within [30] days, as the Client chooses, and confirms it
in writing. Backups are deleted within [number] days.

## Annex 1: the processing

| | |
| --- | --- |
| Purpose | Answering property enquiries, matching inventory, arranging visits, sales follow-up |
| People | Callers and prospective buyers; the Client's staff |
| Data | Name, phone, email, language, call transcript, requirements, budget and financing if mentioned, concerns, visits, messages, permissions; recording if enabled; staff names, emails and activity |
| Special categories | Not requested. A caller may mention them; staff should remove what is not needed |
| Kept for | Recordings up to 90 days; transcripts 12 months; audit log 24 months; customer records until the Client deletes them |

## Annex 2: security measures

Separation of each company by database rules; restricted database account; two-step sign-in for
administrators and managers; roles; encryption of saved credentials; encrypted connections; private
storage of recordings with access logged; audit log; automatic deletion; backups [schedule] and restore
tests [schedule]. [Confirm that each is in place in this installation.]

## Annex 3: sub-processors

Complete for the actual installation. Accounts in the Client's own name may be the Client's direct
processors instead.

| Company | For | Data | Region |
| --- | --- | --- | --- |
| [Supabase] | Database, sign-in, storage | All | [ ] |
| [Telephone provider] | Calls, SMS | Number, audio | [ ] |
| [Deepgram] | Speech to text | Audio | [ ] |
| [Groq], [Google] | Language models | Conversation text | [ ] |
| [Rumik] | Speech | Words the agent speaks | [ ] |
| [Host of the voice server and ESTARA] | Hosting | All | [ ] |
| [Cloudflare] | Network protection | Traffic | [ ] |
| [Mail service], [Meta] | Follow-up messages | Contact, message | [ ] |

Signed: ____________________ (Client)   ____________________ (BILEKSA)
