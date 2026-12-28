from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Lead, LeadSignal
from app.services.signals import extract_signals


def latest_signals(db: Session, lead_id: int) -> LeadSignal | None:
    query = (
        select(LeadSignal)
        .where(LeadSignal.lead_id == lead_id)
        .order_by(LeadSignal.id.desc())
        .limit(1)
    )
    return db.scalar(query)


def analyze_lead(db: Session, lead: Lead, force: bool = False):
    """Analyze a lead's conversation with the LLM, only if there is something new.

    Returns (row, created). row is None if the lead has not written anything.
    The caller commits.
    """
    interactions = lead.interactions
    if not any(i.direction == "inbound" for i in interactions):
        return None, False

    newest_id = max(i.id for i in interactions)
    latest = latest_signals(db, lead.id)
    if latest is not None and latest.last_interaction_id == newest_id and not force:
        return latest, False  # nothing new, so no LLM call

    result = extract_signals(interactions)
    row = LeadSignal(
        lead_id=lead.id,
        last_interaction_id=newest_id,
        interest=result.interest,
        urgency=result.urgency,
        sentiment=result.sentiment,
        details=result.model_dump(),
    )
    db.add(row)
    return row, True