import logging

from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload

from app.core.db import SessionLocal
from app.models import Lead
from app.services.score_store import save_score
from app.services.signal_store import analyze_lead

logger = logging.getLogger("uvicorn.error")


def process_lead(lead_id: int) -> None:
    """Analyze a lead's conversation with the LLM, then re-score it.

    Runs in the background, so it opens its own database session.
    """
    db = SessionLocal()
    try:
        lead = db.scalar(
            select(Lead)
            .options(joinedload(Lead.company), selectinload(Lead.interactions))
            .where(Lead.id == lead_id)
        )
        if lead is None:
            return

        try:
            _, analyzed = analyze_lead(db, lead)
            db.commit()  # save the analysis first so scoring can see it
        except Exception as exc:
            db.rollback()
            analyzed = False
            logger.warning("Lead %s: AI analysis failed (%s). Scoring with older data.", lead_id, type(exc).__name__)

        _, score_saved = save_score(db, lead)
        db.commit()
        logger.info("Lead %s processed: new_analysis=%s, new_score=%s", lead_id, analyzed, score_saved)
    except Exception:
        db.rollback()
        logger.exception("Lead %s: processing failed", lead_id)
    finally:
        db.close()