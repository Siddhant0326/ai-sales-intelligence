import re

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{8,}\d(?!\w)")


def _mask_phone(match: re.Match) -> str:
    digits = re.sub(r"\D", "", match.group())
    return "[PHONE]" if len(digits) >= 10 else match.group()


def redact(text: str) -> str:
    """Replace email addresses and phone numbers with placeholders."""
    text = EMAIL_RE.sub("[EMAIL]", text)
    return PHONE_RE.sub(_mask_phone, text)