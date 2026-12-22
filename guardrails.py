import re
import json
from pydantic import BaseModel

# Regex patterns for Indian phone numbers, emails, Aadhaar, and PAN
PII_PATTERNS = [
    (re.compile(r"\b[6-9]\d{9}\b"), "[REDACTED_PHONE]"),
    (re.compile(r"\b[\w\.-]+@[\w\.-]+\.\w+\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b"), "[REDACTED_AADHAAR]"),
    (re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "[REDACTED_PAN]"),
]

def redact_pii(text: str) -> str:
    for pattern, replacement in PII_PATTERNS:
        text = pattern.sub(replacement, text)
    return text

def sanitize_messages(messages: list[dict]) -> list[dict]:
    cleaned = []
    for msg in messages:
        new_msg = dict(msg)
        if isinstance(new_msg.get("content"), str):
            new_msg["content"] = redact_pii(new_msg["content"])
        cleaned.append(new_msg)
    return cleaned

def check_blocked_topics(messages: list[dict], blocked_topics: list[str]) -> str | None:
    if not blocked_topics:
        return None
    full_text = " ".join(str(m.get("content", "")) for m in messages).lower()
    for topic in blocked_topics:
        if topic.strip() and topic.strip().lower() in full_text:
            return topic.strip()
    return None

def validate_json_output(raw_text: str) -> tuple[bool, str]:
    """Checks if LLM output is valid JSON (strips markdown code fences if present)."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
    try:
        json.loads(cleaned)
        return True, cleaned
    except Exception as e:
        return False, str(e)
