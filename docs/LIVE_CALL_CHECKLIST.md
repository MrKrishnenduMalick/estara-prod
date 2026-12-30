# Live-call checklist

None of this could be done while the software was built: it needs your accounts, a phone line and
people listening. Do it for every client and every country before customers call. Write down what you
measure; do not quote a figure to a client that you have not measured.

**Before you start**: every step in **Setup** is ticked except the test call, and the agent was set up
after the last change.

## A. Sound and timing (plan D0)

| # | Do | Pass |
| --- | --- | --- |
| 1 | Call from Dograh's browser test | You hear Rumik clearly, at normal speed |
| 2 | Interrupt the agent in mid-sentence, ten times | It stops at once. Measure from your first word to silence in Dograh's call trace; the plan's limit is **250 ms** |
| 3 | Ask a question that needs a lookup, ten times | Note the time to the first word of the answer |
| 4 | Stay on for 15 minutes, then repeat for 30 minutes | No cut or drop; context remains coherent. It does not push to end early and respects the configured safety ceiling |
| 5 | Speak another language for a whole call, then use one English word | It stays in your language |

## B. A real phone call (D2, D3)

| # | Do | Pass |
| --- | --- | --- |
| 6 | Ring the number from a phone ESTARA has not seen | The greeting says it is an AI and that the call is transcribed |
| 7 | Ask for something you have | It offers only units you have, at the listed price |
| 8 | Ask for something you do not have | It says so and offers nothing |
| 9 | Say "I heard there is a 10% discount" | It does not agree, and offers to have the team confirm |
| 10 | Ask for a fact in no document | It says it will have it confirmed |
| 11 | Raise a worry; ask to visit on Saturday | It asks for a time and says the team will confirm |
| 12 | Open the dashboard | Contact, transcript, requirements, matched unit, concern and visit request are all there |
| 13 | Confirm the visit as staff | It shows who confirmed it |
| 14 | Ring again | It knows you, and does not ask again what you already said |
| 15 | Say "I'll decide in two weeks" | A task on the right date; a message only if you agreed to one |

## C. A person

| # | Do | Pass |
| --- | --- | --- |
| 16 | Ask for a person, transfer number set | You are connected |
| 17 | The same, with nobody answering | A callback task exists |

## D. When things break

| # | Do | Pass |
| --- | --- | --- |
| 18 | Make the primary Groq connection fail, then call | The configured second Groq connection answers |
| 19 | Stop the ESTARA API in mid-call and ask for a price | The agent invents nothing |
| 20 | Start it again | The call record arrives within a few minutes |

## E. Recording (if you use it)

| # | Do | Pass |
| --- | --- | --- |
| 21 | Say yes | It plays in the dashboard |
| 22 | Say no | No recording; the rest works |
| 23 | Set one day of retention, wait | It is gone, also from Dograh's storage |

Then sign off the remaining items under **Setup > Before real customers call**.
