"""Privacy: hide phone numbers, pincodes and house numbers before the LLM, put them back after."""
import re


# BLOCK: mask: hide phone numbers, pincodes, house numbers before the LLM sees the text (legal)
def mask(text):
    secrets = {}
    patterns = [
        ("PHONE", r"(?:\+91[\s-]?)?\b[6-9]\d{9}\b"),
        ("PIN", r"\b\d{5,6}\b"),             # 5-digit kept as PIN so we can reject it later
        ("NUM", r"\b\d{3,4}\b"),             # house/flat numbers; 1-2 digits kept so "25 tarikh" works
    ]
    for label, pattern in patterns:
        for i, value in enumerate(dict.fromkeys(re.findall(pattern, text)), 1):
            token = f"[{label}{i}]"
            secrets[token] = value
            text = re.sub(rf"(?<!\d){re.escape(value)}(?!\d)", token, text)
    return text, secrets


def unmask(value, secrets):
    if not value:
        return value
    for token, real in secrets.items():
        value = value.replace(token, real)
    return value
