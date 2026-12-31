from datetime import datetime, timezone
from functools import lru_cache
from typing import Literal

from langchain_groq import ChatGroq
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Lead, Recommendation
from app.services.score_store import save_score
from app.services.signal_store import analyze_lead, latest_signals
from app.services.signals import format_conversation

Action = Literal[
    "call",
    "send_email",
    "send_case_study",
    "schedule_demo",
    "send_proposal",
    "nurture",
    "escalate_to_manager",
    "deprioritize",
]

# Actions where a written message makes sense
MESSAGE_ACTIONS = {"send_email", "send_case_study", "send_proposal", "schedule_demo"}


class RecommendationOutput(BaseModel):
    action: Action = Field(description="The single best next action for the sales rep.")
    reasoning: str = Field(description="2 to 3 sentences explaining why, using facts from the data.")
    suggested_timing: str = Field(description="When to act, e.g. 'within 24 hours', 'this week', 'in 2 weeks'.")
    confidence: float = Field(description="Number between 0 and 1.")
    risk_flags: list[str] = Field(description="Short risks, e.g. 'competitor in play'. Empty list if none.")
    draft_message: str = Field(
        description="A short email for message actions. Empty string for other actions."
    )


SYSTEM_PROMPT = """You are a sales assistant helping a sales rep decide the next best action for one lead.

Choose exactly one action:
- call: the lead is warm or hot and a conversation would move things forward
- send_email: a short personal follow-up is enough
- send_case_study: the lead needs proof or is comparing options
- schedule_demo: the lead is interested but has not seen the product
- send_proposal: the lead asked for pricing or is ready to decide
- nurture: interested later or unsure; keep in touch lightly
- escalate_to_manager: a large or complex deal that needs senior help
- deprioritize: the lead said no or shows no real interest

Guidance (a simple playbook):
- interested + high urgency + asked for pricing -> send_proposal, act within 24 hours
- a competitor is mentioned -> send_case_study or schedule_demo
- not_interested -> deprioritize (or nurture if they only said "later")
- unsure -> nurture or send_case_study
- a hot lead silent for more than 5 days -> call

Rules:
- Base everything only on the data given. Never invent facts, prices, discounts or features.
- For message actions, write a draft email under 120 words. Start with "Hi [Name]," and end with "[Your name]". Do not include email addresses or phone numbers.
- For call, nurture, escalate_to_manager and deprioritize, leave draft_message as an empty string.
- Keep reasoning short and concrete."""


@lru_cache(maxsize=1)
def _get_llm():
    llm = ChatGroq(model=settings.groq_model, api_key=settings.groq_api_key, temperature=0.2)
    return llm.with_structured_output(RecommendationOutput, method="json_schema")


def _build_prompt(lead: Lead, score_row, signals) -> str:
    company = lead.company
    interactions = lead.interactions
    if interactions:
        last = max(i.occurred_at for i in interactions)
        days_silent = round((datetime.now(timezone.utc) - last).total_seconds() / 86400, 1)
    else:
        days_silent = None

    if signals is not None:
        d = signals.details or {}
        analysis = (
            f"interest: {signals.interest}; urgency: {signals.urgency}; sentiment: {signals.sentiment}\n"
            f"buying signals: {d.get('buying_signals', [])}\n"
            f"objections: {d.get('objections', [])}\n"
            f"competitors: {d.get('competitors', [])}\n"
            f"other people involved: {d.get('stakeholders', [])}"
        )
    else:
        analysis = "No AI analysis available (the lead has not written yet)."

    conversation = format_conversation(interactions, limit=8) if interactions else "(no messages yet)"

    return (
        f"Lead job title: {lead.title}\n"
        f"Lead source: {lead.source}\n"
        f"Pipeline status: {lead.status}\n"
        f"Company industry: {company.industry if company else 'unknown'}; "
        f"size: {company.employee_count if company else 'unknown'} employees\n"
        f"Score: {score_row.score} ({score_row.tier}); factors: {score_row.factors}\n"
        f"Days since last contact: {days_silent}\n\n"
        f"AI analysis of the lead's messages:\n{analysis}\n\n"
        f"Recent conversation:\n{conversation}"
    )


def latest_recommendation(db: Session, lead_id: int) -> Recommendation | None:
    query = (
        select(Recommendation)
        .where(Recommendation.lead_id == lead_id)
        .order_by(Recommendation.id.desc())
        .limit(1)
    )
    return db.scalar(query)


def generate_recommendation(db: Session, lead: Lead, force: bool = False):
    """Suggest the next best action for a lead. Returns (recommendation, created).

    Reuses the existing pending recommendation if the lead's score has not changed.
    The caller commits. Nothing is ever sent to the lead.
    """
    # 1. Make sure the analysis and score are up to date
    try:
        analyze_lead(db, lead)
        db.commit()
    except Exception:
        db.rollback()  # fall back to the older analysis

    score_row, _ = save_score(db, lead)
    db.flush()  # gives a new score row its id

    # 2. Reuse a pending recommendation made from the same score
    if not force:
        existing = db.scalar(
            select(Recommendation)
            .where(
                Recommendation.lead_id == lead.id,
                Recommendation.based_on_score_id == score_row.id,
                Recommendation.status == "pending",
            )
            .order_by(Recommendation.id.desc())
            .limit(1)
        )
        if existing is not None:
            return existing, False

    # 3. Ask the LLM
    signals = latest_signals(db, lead.id)
    result = _get_llm().invoke(
        [("system", SYSTEM_PROMPT), ("human", _build_prompt(lead, score_row, signals))]
    )

    # 4. Validate and clean up
    draft = None
    if result.action in MESSAGE_ACTIONS and result.draft_message.strip():
        first_name = lead.name.split()[0]
        draft = result.draft_message.replace("[Name]", first_name)

    row = Recommendation(
        lead_id=lead.id,
        based_on_score_id=score_row.id,
        action=result.action,
        reasoning=result.reasoning,
        suggested_timing=result.suggested_timing,
        confidence=max(0.0, min(result.confidence, 1.0)),
        risk_flags=result.risk_flags,
        draft_message=draft,
        status="pending",
    )
    db.add(row)
    db.flush()
    return row, True


def recommendation_to_dict(rec: Recommendation, created: bool | None = None) -> dict:
    out = {
        "id": rec.id,
        "lead_id": rec.lead_id,
        "action": rec.action,
        "reasoning": rec.reasoning,
        "suggested_timing": rec.suggested_timing,
        "confidence": rec.confidence,
        "risk_flags": rec.risk_flags,
        "draft_message": rec.draft_message,
        "status": rec.status,
        "created_at": rec.created_at,
    }
    if created is not None:
        out["new_recommendation"] = created
    return out