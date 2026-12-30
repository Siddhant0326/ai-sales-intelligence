import math
import re
from datetime import datetime, timezone

TARGET_INDUSTRIES = {"Logistics", "Retail", "Manufacturing", "IT Services"}

# Fallback only: used for leads the LLM has not analyzed yet.
POSITIVE_KEYWORDS = {
    "pricing": 8,
    "decide": 6,
    "next steps": 5,
    "roi": 5,
    "case study": 4,
    "call": 3,
    "this week": 3,
    "competitor": 3,
    "details": 2,
    "integrations": 2,
}
NEGATIVE_KEYWORDS = {
    "remove me": 25,
    "not the right time": 15,
    "no budget": 15,
    "already use": 10,
}


def _title_points(title):
    t = (title or "").lower()
    if any(word in t for word in ("ceo", "founder", "vp", "head", "chief")):
        return 10
    if any(word in t for word in ("manager", "lead")):
        return 6
    return 2


def _size_points(employee_count):
    if employee_count is None:
        return 0
    if employee_count >= 200:
        return 8
    if employee_count >= 80:
        return 6
    if employee_count >= 40:
        return 4
    return 2


def _find_keywords(text, keywords):
    return [k for k in keywords if re.search(rf"\b{re.escape(k)}\b", text)]


def _tier(score):
    if score >= 60:
        return "hot"
    if score >= 30:
        return "warm"
    return "cold"


def _keyword_intent(inbound):
    text = " ".join(i.content.lower() for i in inbound)
    positive = _find_keywords(text, POSITIVE_KEYWORDS)
    negative = _find_keywords(text, NEGATIVE_KEYWORDS)
    raw = sum(POSITIVE_KEYWORDS[k] for k in positive) - sum(
        NEGATIVE_KEYWORDS[k] for k in negative
    )
    return max(0, min(raw, 25)), positive, negative


def _llm_intent(signals):
    details = signals.details or {}
    buying = details.get("buying_signals", [])
    objections = details.get("objections", [])
    points = {"interested": 12, "unsure": 5, "not_interested": 0}.get(signals.interest, 0)
    points += {"high": 8, "medium": 4, "low": 0}.get(signals.urgency, 0)
    points += min(len(buying), 3) * 2
    points -= min(len(objections), 3) * 2
    return max(0, min(points, 25)), buying, objections


def calculate_score(lead, now=None, signals=None):
    """Score one lead from 0 to 100 and explain why.

    Expects lead.company and lead.interactions to be loaded.
    `signals` is the lead's latest LLM analysis (a LeadSignal row), or None.
    """
    now = now or datetime.now(timezone.utc)
    interactions = lead.interactions
    inbound = [i for i in interactions if i.direction == "inbound"]

    # 1. Fit (max 25)
    company = lead.company
    industry_points = 7 if company and company.industry in TARGET_INDUSTRIES else 0
    size_points = _size_points(company.employee_count) if company else 0
    fit = _title_points(lead.title) + size_points + industry_points

    # 2. Engagement (max 30)
    reply_points = min(len(inbound), 4) * 5
    meetings = [i for i in interactions if i.type in ("call", "meeting")]
    meeting_points = min(len(meetings), 2) * 5
    engagement = reply_points + meeting_points

    # 3. Recency (max 20)
    if interactions:
        last = max(i.occurred_at for i in interactions)
        days_since = max((now - last).total_seconds() / 86400, 0)
        recency = 20 * math.exp(-days_since / 7)
    else:
        days_since = None
        recency = 0

    # 4. Intent (max 25): from the LLM if we have it, else from keywords
    signal_info = {}
    if signals is not None:
        intent, positive, negative = _llm_intent(signals)
        capped = signals.interest == "not_interested"
        source = "llm"
        signal_info = {"interest": signals.interest, "urgency": signals.urgency}
    else:
        intent, positive, negative = _keyword_intent(inbound)
        capped = bool(negative)
        source = "keywords"

    total = fit + engagement + recency + intent
    if capped:
        total = min(total, 25)  # a lead who said no should not look attractive

    score = round(max(0, min(total, 100)), 1)
    return {
        "score": score,
        "tier": _tier(score),
        "intent_source": source,
        "factors": {
            "fit": fit,
            "engagement": engagement,
            "recency": round(recency, 1),
            "intent": intent,
        },
        "signals": {"positive": positive, "negative": negative, **signal_info},
        "days_since_last_contact": None if days_since is None else round(days_since, 1),
    }