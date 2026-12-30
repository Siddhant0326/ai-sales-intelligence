from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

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

def latest_signals_map(db: Session) -> dict:
    """Latest analysis for every lead, in one query: {lead_id: LeadSignal}."""
    newest_ids = select(func.max(LeadSignal.id)).group_by(LeadSignal.lead_id)
    rows = db.scalars(select(LeadSignal).where(LeadSignal.id.in_(newest_ids))).all()
    return {row.lead_id: row for row in rows}


def analyze_pending(db: Session, limit: int = 10) -> dict:
    """Run the LLM on active leads that have new messages, at most `limit` calls."""
    query = (
        select(Lead)
        .options(selectinload(Lead.interactions))
        .where(Lead.status.not_in(["won", "lost"]))
        .order_by(Lead.id)
    )
    leads = db.scalars(query).all()

    analyzed = 0
    nothing_to_do = 0
    stopped_by = None
    for lead in leads:
        if analyzed >= limit:
            stopped_by = "limit"
            break
        try:
            _, created = analyze_lead(db, lead)
        except Exception as exc:
            db.rollback()
            stopped_by = f"error: {type(exc).__name__}"
            break
        if created:
            db.commit()
            analyzed += 1
        else:
            nothing_to_do += 1
    return {"analyzed": analyzed, "already_up_to_date_or_no_messages": nothing_to_do, "stopped_by": stopped_by}