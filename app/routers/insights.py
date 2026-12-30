from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.db import get_db
from app.models import Lead
from app.services.scoring import calculate_score
from app.services.score_store import recalculate_all
from app.services.signal_store import analyze_pending, latest_signals_map

router = APIRouter()


@router.get("/priority-leads")
def priority_leads(
    limit: int = Query(10, ge=1, le=100),
    tier: str | None = None,
    db: Session = Depends(get_db),
):
    """Active leads ranked by score, highest first."""
    query = (
        select(Lead)
        .options(joinedload(Lead.company), selectinload(Lead.interactions))
        .where(Lead.status.not_in(["won", "lost"]))
    )
    leads = db.scalars(query).all()
    signals_by_lead = latest_signals_map(db)

    results = []
    for lead in leads:
        result = calculate_score(lead, signals=signals_by_lead.get(lead.id))
        if tier and result["tier"] != tier:
            continue
        results.append(
            {
                "lead_id": lead.id,
                "name": lead.name,
                "title": lead.title,
                "company": lead.company.name if lead.company else None,
                "status": lead.status,
                **result,
            }
        )

    results.sort(key=lambda r: r["score"], reverse=True)
    return results[:limit]


@router.post("/recalculate")
def recalculate(db: Session = Depends(get_db)):
    """Score all active leads. Saves a new row only when a score changed."""
    return recalculate_all(db)

@router.post("/analyze-pending")
def analyze_pending_endpoint(limit: int = Query(10, ge=1, le=50), db: Session = Depends(get_db)):
    """Run the LLM on leads with new messages. At most `limit` calls per request."""
    return analyze_pending(db, limit)