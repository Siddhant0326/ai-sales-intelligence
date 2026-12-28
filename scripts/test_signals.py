from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services.signals import extract_signals

now = datetime.now(timezone.utc)


def msg(days_ago, direction, content):
    return SimpleNamespace(
        occurred_at=now - timedelta(days=days_ago),
        direction=direction,
        type="email",
        content=content,
    )


CONVERSATIONS = {
    "1. Soft no": [
        msg(5, "outbound", "Hi, thanks for signing up for our webinar. Would you like a quick demo?"),
        msg(1, "inbound", "We might revisit this next quarter."),
    ],
    "2. Negation": [
        msg(3, "outbound", "Just checking in to see if you had any questions."),
        msg(1, "inbound", "We are not looking for pricing right now."),
    ],
    "3. Changed mind": [
        msg(20, "outbound", "Following up on my earlier email. Do you have time for a short call?"),
        msg(18, "inbound", "Not the right time for us."),
        msg(6, "outbound", "Sharing a case study from a company similar to yours."),
        msg(1, "inbound", "Actually, can you send pricing? We need to decide this week."),
    ],
}

for title, interactions in CONVERSATIONS.items():
    print(f"\n=== {title} ===")
    result = extract_signals(interactions)
    print(result.model_dump_json(indent=2))