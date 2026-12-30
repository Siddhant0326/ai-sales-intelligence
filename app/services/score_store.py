from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models import Lead, LeadScore
from app.services.scoring import calculate_score
from app.services.signal_store import latest_signals, latest_signals_map

_UNSET = object()


def latest_score(db: Session, lead_id: int) -> LeadScore | None:
    query = (
        select(LeadScore)
        .where(LeadScore.lead_id == lead_id)
        .order_by(LeadScore.computed_at.desc(), LeadScore.id.desc())
        .limit(1)
    )
    return db.scalar(query)


def save_score(db: Session, lead: Lead, signals=_UNSET) -> tuple[LeadScore, bool]:
    """Score a lead using its latest LLM analysis. Add a row only if the result changed.

    Returns (row, created). The caller commits.
    """
    if signals is _UNSET:
        signals = latest_signals(db, lead.id)

    result = calculate_score(lead, signals=signals)
    latest = latest_score(db, lead.id)

    if (
        latest is not None
        and latest.score == result["score"]
        and latest.tier == result["tier"]
        and latest.factors == result["factors"]
        and latest.signals == result["signals"]
    ):
        return latest, False

    row = LeadScore(
        lead_id=lead.id,
        score=result["score"],
        tier=result["tier"],
        factors=result["factors"],
        signals=result["signals"],
    )
    db.add(row)
    return row, True


def recalculate_all(db: Session) -> dict:
    """Score every active lead (not won or lost). Save only changes."""
    query = (
        select(Lead)
        .options(joinedload(Lead.company), selectinload(Lead.interactions))
        .where(Lead.status.not_in(["won", "lost"]))
    )
    leads = db.scalars(query).all()
    signals_by_lead = latest_signals_map(db)

    new_scores = 0
    for lead in leads:
        _, created = save_score(db, lead, signals_by_lead.get(lead.id))
        if created:
            new_scores += 1
    db.commit()
    return {
        "leads_checked": len(leads),
        "new_scores": new_scores,
        "unchanged": len(leads) - new_scores,
    }