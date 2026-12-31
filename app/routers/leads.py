from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload
from app.services.scoring import calculate_score
from app.models import Company, Interaction, Lead, LeadScore
from app.services.score_store import save_score
from app.services.signal_store import analyze_lead, latest_signals
from app.services.pipeline import process_lead
from app.services.recommend import (
    generate_recommendation,
    latest_recommendation,
    recommendation_to_dict,
)

from app.core.db import get_db
from app.models import Company, Interaction, Lead
from app.schemas.lead import (
    InteractionCreate,
    InteractionOut,
    LeadCreate,
    LeadDetailOut,
    LeadOut,
)

router = APIRouter()


@router.get("", response_model=list[LeadOut])
def list_leads(
    status: str | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """List leads, 20 at a time. Optionally filter by status."""
    query = select(Lead).options(joinedload(Lead.company)).order_by(Lead.id)
    if status:
        query = query.where(Lead.status == status)
    return db.scalars(query.offset(skip).limit(limit)).all()


@router.get("/{lead_id}", response_model=LeadDetailOut)
def get_lead(lead_id: int, db: Session = Depends(get_db)):
    """One lead with its company and all its messages, oldest first."""
    query = (
        select(Lead)
        .options(joinedload(Lead.company), selectinload(Lead.interactions))
        .where(Lead.id == lead_id)
    )
    lead = db.scalar(query)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    lead.interactions.sort(key=lambda i: i.occurred_at)
    return lead



@router.post("", response_model=LeadOut, status_code=201)
def create_lead(payload: LeadCreate, db: Session = Depends(get_db)):
    """Create a new lead."""
    if db.scalar(select(Lead).where(Lead.email == payload.email)):
        raise HTTPException(status_code=409, detail="A lead with this email already exists")
    if payload.company_id is not None and db.get(Company, payload.company_id) is None:
        raise HTTPException(status_code=404, detail="Company not found")

    lead = Lead(**payload.model_dump())
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return lead


@router.post("/{lead_id}/interactions", response_model=InteractionOut, status_code=201)
def add_interaction(
    lead_id: int,
    payload: InteractionCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Record a new email, call, meeting or web visit. Analysis and scoring run in the background."""
    if db.get(Lead, lead_id) is None:
        raise HTTPException(status_code=404, detail="Lead not found")

    interaction = Interaction(lead_id=lead_id, **payload.model_dump(exclude_none=True))
    db.add(interaction)
    db.commit()
    db.refresh(interaction)

    background_tasks.add_task(process_lead, lead_id)
    return interaction

@router.get("/{lead_id}/score")
def score_lead(lead_id: int, db: Session = Depends(get_db)):
    """Score one lead and explain the result."""
    query = (
        select(Lead)
        .options(joinedload(Lead.company), selectinload(Lead.interactions))
        .where(Lead.id == lead_id)
    )
    lead = db.scalar(query)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    return {
        "lead_id": lead.id,
        "name": lead.name,
        **calculate_score(lead, signals=latest_signals(db, lead.id)),
    }

@router.post("/{lead_id}/score", status_code=201)
def save_lead_score(lead_id: int, db: Session = Depends(get_db)):
    """Score one lead. Saves a new row only if the score changed."""
    query = (
        select(Lead)
        .options(joinedload(Lead.company), selectinload(Lead.interactions))
        .where(Lead.id == lead_id)
    )
    lead = db.scalar(query)
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    row, created = save_score(db, lead)
    db.commit()
    db.refresh(row)
    return {
        "lead_id": lead.id,
        "score": row.score,
        "tier": row.tier,
        "factors": row.factors,
        "new_row_saved": created,
    }


@router.get("/{lead_id}/score-history")
def score_history(lead_id: int, db: Session = Depends(get_db)):
    """Every saved score for a lead, newest first."""
    if db.get(Lead, lead_id) is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    query = (
        select(LeadScore)
        .where(LeadScore.lead_id == lead_id)
        .order_by(LeadScore.computed_at.desc(), LeadScore.id.desc())
    )
    rows = db.scalars(query).all()
    return [
        {
            "score": r.score,
            "tier": r.tier,
            "factors": r.factors,
            "signals": r.signals,
            "computed_at": r.computed_at,
        }
        for r in rows
    ]


@router.post("/{lead_id}/analyze")
def analyze_lead_endpoint(lead_id: int, force: bool = False, db: Session = Depends(get_db)):
    """Read the lead's conversation with the LLM. Skips the call if nothing is new."""
    lead = db.scalar(
        select(Lead).options(selectinload(Lead.interactions)).where(Lead.id == lead_id)
    )
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")

    try:
        row, created = analyze_lead(db, lead, force)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=502, detail="The AI service failed. Try again in a minute.")

    if row is None:
        return {"lead_id": lead.id, "analyzed": False, "reason": "The lead has not written anything yet"}

    db.commit()
    db.refresh(row)
    return {
        "lead_id": lead.id,
        "analyzed": True,
        "new_analysis": created,
        "interest": row.interest,
        "urgency": row.urgency,
        "sentiment": row.sentiment,
        "details": row.details,
    }


@router.get("/{lead_id}/signals")
def get_signals(lead_id: int, db: Session = Depends(get_db)):
    """The latest saved analysis for a lead."""
    if db.get(Lead, lead_id) is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    row = latest_signals(db, lead_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No analysis yet. Run POST /leads/{id}/analyze first")
    return {
        "lead_id": lead_id,
        "interest": row.interest,
        "urgency": row.urgency,
        "sentiment": row.sentiment,
        "details": row.details,
        "analyzed_at": row.created_at,
    }

@router.post("/{lead_id}/recommend")
def recommend_for_lead(lead_id: int, force: bool = False, db: Session = Depends(get_db)):
    """Suggest the next best action for a lead. Never sends anything."""
    lead = db.scalar(
        select(Lead)
        .options(joinedload(Lead.company), selectinload(Lead.interactions))
        .where(Lead.id == lead_id)
    )
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")

    try:
        rec, created = generate_recommendation(db, lead, force)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=502, detail="The AI service failed. Try again in a minute.")

    db.commit()
    db.refresh(rec)
    return recommendation_to_dict(rec, created)


@router.get("/{lead_id}/recommendation")
def get_recommendation(lead_id: int, db: Session = Depends(get_db)):
    """The most recent recommendation for a lead."""
    if db.get(Lead, lead_id) is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    rec = latest_recommendation(db, lead_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="No recommendation yet. Run POST /leads/{id}/recommend first")
    return recommendation_to_dict(rec)