"""What every new workspace starts with. Safe to run again: nothing existing is changed."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import vocab
from app.models import LeadSource, MessageTemplate, Pipeline, PipelineStage, Setting

DEAL_STAGES = [
    ("discussion", "In discussion", "open"),
    ("offer", "Offer made", "open"),
    ("booking", "Booking form", "open"),
    ("agreement", "Agreement", "open"),
    ("won", "Won", "won"),
    ("lost", "Lost", "lost"),
]
# Written plainly and unapproved: an administrator reads and approves each before use, and
# WhatsApp templates must also exist under the same name in the client's Meta account.
TEMPLATES = [
    (
        "email",
        "follow_up_requested",
        "Following up on your property enquiry",
        "Hello {{name}},\n\nYou asked us to get back in touch about your property search. "
        "Reply to this email or call us, and we'll pick up where we left off.\n\n{{company}}\n\n"
        "If you'd rather not hear from us, reply STOP.",
    ),
    (
        "whatsapp",
        "follow_up_requested",
        None,
        "Hello {{name}}, this is {{company}}. You asked us to follow up on your property search. "
        "Would you like to continue? Reply STOP to opt out.",
    ),
    (
        "sms",
        "follow_up_requested",
        None,
        "{{company}}: you asked us to follow up on your property search. Reply YES to continue "
        "or STOP to opt out.",
    ),
]


async def ensure(db: AsyncSession) -> None:
    have = set(await db.scalars(select(LeadSource.key)))
    for key, label in vocab.LEAD_SOURCE_LABELS.items():
        if key not in have:
            db.add(LeadSource(key=key, label=label))
    if not await db.scalar(select(Pipeline.id).limit(1)):
        p = Pipeline(name="Sales", is_default=True)
        db.add(p)
        await db.flush()
        for i, (key, label, outcome) in enumerate(DEAL_STAGES):
            db.add(
                PipelineStage(pipeline_id=p.id, key=key, label=label, position=i, outcome=outcome)
            )
    if not await db.scalar(select(MessageTemplate.id).limit(1)):
        for channel, name, subject, body in TEMPLATES:
            db.add(
                MessageTemplate(
                    channel=channel,
                    name=name,
                    subject=subject,
                    body=body,
                    variables=["name", "company"],
                )
            )
    if await db.get(Setting, "visit_rules") is None:
        db.add(
            Setting(
                key="visit_rules",
                value={
                    "weekdays": [0, 1, 2, 3, 4, 5],
                    "times": ["10:00", "12:00", "15:00", "17:00"],
                    "per_slot": 2,
                },
            )
        )
    await db.flush()
