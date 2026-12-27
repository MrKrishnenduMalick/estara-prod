# Telephone setup

The number belongs to the client and is rented from a provider that works in their country. Dograh
answers it; ESTARA stores the same details to test them and to send SMS.

| Country | First choice | Second |
| --- | --- | --- |
| UAE | A licensed local provider over SIP, or Twilio/Telnyx where numbers are offered | the other |
| United States, United Kingdom, Australia | Twilio | Telnyx |
| India | Vobiz | a second Indian provider supported by Dograh |

Buying a number may need identity or company papers, and can take days. Check the rules of the country
before you order. ESTARA does not buy anything.

## Steps

1. **Dograh > Telephony**: add the provider and its credentials, then the number.
2. Set the number's **Inbound workflow** to `ESTARA <company>` and save. For Twilio, Dograh writes the
   webhook address to the number itself. For others, copy the address Dograh shows
   (`<Dograh's public address>/api/v1/telephony/inbound/run`) into the provider's console.
3. **ESTARA > Integrations > Telephone**: enter the same provider and number, and test.
4. **ESTARA > Company settings**: the number of your sales team, for transfers. Leave it empty to
   have the agent book callbacks instead. Then set up the agent again.
5. Ring it from another phone.

Dograh must be reachable from the internet for this. Its quick start opens a temporary tunnel by
itself; use a fixed address for anything beyond a demonstration.

## A second provider

Add it in Dograh too, with its own number and the same inbound workflow. If the first provider fails,
publish or forward to the second number. Switching is a manual decision: neither Dograh nor ESTARA
moves a published number between carriers.

## What this version does not do

It never places calls to customers. Do not turn on Dograh campaigns for an ESTARA agent: outbound
calling needs a separate legal review and is outside the locked plan.
