"""Privacy: hide numbers before the LLM, put them back after. Addresses never go to the LLM at all: we split them here."""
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


# BLOCK: is this message an address? Then PLL parses it and the LLM never sees it (legal: no addresses in LLM prompts)
def looks_like_address(convo, text):
    if convo["pending"]:                                   # waiting for Confirm/Change, not an address
        return False
    digits = re.sub(r"(?:\+91[\s-]?)?\b[6-9]\d{9}\b", "", text)  # a phone number alone isn't an address
    collecting = convo["ndr"]["reason_code"] == "ADDRESS_ISSUE" or "address_draft" in convo
    if collecting:
        return bool(re.search(r"(?<!\d)\d{3,6}(?!\d)", digits))   # house number or pincode
    return bool(re.search(r"(?<!\d)\d{6}(?!\d)", digits))         # otherwise only a real pincode counts


# BLOCK: split an address: pincode = last 5-6 digit number (5 kept so we can reject it), landmark = "landmark X" / "near X" / "X ke paas"
LANDMARK = [r"\blandmark[\s:-]+([^,.।]+)", r"\bnear\s+([^,.।]+)", r"([^,.।]+?)\s+(?:ke\s+paas|के\s+पास|அருகில்)",
            r"\bopp(?:osite|\.)?\s+([^,.।]+)"]
PIN_WORD = r"(?:\b(?:pin\s*code|pincode|pin)\b|पिन\s*कोड|पिनकोड|பின்கோடு)[\s:-]*"
START = r"\b(?:flat|house|plot|door|shop|h\.?\s?no)\b|\b[a-z]?-?\d"     # where the real address begins


def parse_address(text):
    pins = re.findall(r"(?<!\d)\d{5,6}(?!\d)", text)
    rest = re.sub(PIN_WORD, " ", text, flags=re.I)
    for p in pins:
        rest = rest.replace(p, " ")
    landmark = None
    for pattern in LANDMARK:
        m = re.search(pattern, rest, re.I)
        if m:
            landmark, rest = m.group(1).strip(), rest.replace(m.group(0), " ")
            break
    # BLOCK: drop the lead-in ("The address is wrong. It is ..."): the address starts at the first house word or number
    parts = re.split(r"(?<=[.।:])\s+", rest)               # sentences; keep from the first one with a number in it
    rest = " ".join(parts[next((i for i, x in enumerate(parts) if re.search(r"\d", x)), 0):])
    m = re.search(START, rest, re.I)
    rest = rest[m.start():] if m else rest
    line1 = re.sub(r"\s*,(?:\s*,)+", ",", re.sub(r"\s+", " ", rest)).strip(" ,.-।")
    if not re.search(r"\d", line1):
        line1 = None                                       # "Sorry, 411021 hai" = just a pincode fix, keep earlier line1
    return {"line1": line1, "landmark": landmark, "pincode": pins[-1] if pins else None}
