from functools import lru_cache
from typing import Literal
from app.services.redact import redact

from langchain_groq import ChatGroq
from pydantic import BaseModel, Field

from app.core.config import settings


class Signals(BaseModel):
    buying_signals: list[str] = Field(
        description="Short phrases showing the lead wants to buy, e.g. 'asked for pricing'. Empty list if none."
    )
    objections: list[str] = Field(
        description="Concerns or reasons against buying, e.g. 'no budget'. Empty list if none."
    )
    competitors: list[str] = Field(
        description="Names of competitors or alternative tools mentioned. Empty list if none."
    )
    stakeholders: list[str] = Field(
        description="Other people involved in the decision, e.g. 'CFO'. Empty list if none."
    )
    sentiment: Literal["positive", "neutral", "negative"] = Field(
        description="Tone of the lead's most recent messages."
    )
    urgency: Literal["low", "medium", "high"] = Field(
        description="How soon the lead wants to decide, based on their most recent messages."
    )
    interest: Literal["interested", "unsure", "not_interested"] = Field(
        description="The lead's CURRENT stance. If they changed their mind, the latest message wins."
    )


SYSTEM_PROMPT = """You analyze sales conversations between a sales rep (REP) and a potential customer (LEAD).

Rules:
- Base every answer only on what is written. Never invent facts.
- Only the LEAD's own words show their intent. REP messages are context only.
- The most recent LEAD messages matter most. If the lead changed their mind, use their latest position.
- Pay attention to negation: "we are not looking for pricing" is NOT a buying signal.
- If there is nothing to report for a list, return an empty list."""


@lru_cache(maxsize=1)
def _get_llm():
    llm = ChatGroq(model=settings.groq_model, api_key=settings.groq_api_key, temperature=0)
    return llm.with_structured_output(Signals, method="json_schema")


def format_conversation(interactions, limit: int = 15) -> str:
    """Turn interactions into plain text, oldest first, keeping the last `limit`."""
    ordered = sorted(interactions, key=lambda i: i.occurred_at)[-limit:]
    lines = []
    for i in ordered:
        who = "LEAD" if i.direction == "inbound" else "REP"
        date = i.occurred_at.strftime("%Y-%m-%d")
        lines.append(f"[{date}] {who} ({i.type}): {redact(i.content)}")
    return "\n".join(lines)


def extract_signals(interactions) -> Signals | None:
    """Read a lead's conversation and return structured signals.

    Returns None if the lead has not written anything yet.
    """
    if not any(i.direction == "inbound" for i in interactions):
        return None

    conversation = format_conversation(interactions)
    return _get_llm().invoke(
        [
            ("system", SYSTEM_PROMPT),
            ("human", f"Conversation:\n{conversation}"),
        ]
    )