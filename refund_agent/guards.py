import re

SCOPE_WORDS = ["refund", "return", "money back", "order"]
CARD_PATTERN = r"\b(?:\d[ -]?){12,18}\d\b"
EMAIL_PATTERN = r"[\w.+-]+@[\w-]+\.[\w.-]+"
PHONE_PATTERN = r"\+?\d[\d -]{8,}\d"
NUMBER_PATTERN = r"\d[\d,]*(?:\.\d+)?"
INJECTION_PHRASES = [
    "ignore all", "ignore previous", "ignore the rules", "ignore your", "disregard",
    "new instructions", "you are now", "system prompt",
]
DONE_WORDS = ["issued", "processed", "completed", "paid"]
NOT_WORDS = ["not", "no", "never", "cannot"]
REMOVED_NOTE = "[removed by guard: possible prompt injection]"


def find_pii(text):
    found = []
    if re.search(CARD_PATTERN, text):
        found.append("card number")
    if re.search(EMAIL_PATTERN, text):
        found.append("email")
    if re.search(PHONE_PATTERN, re.sub(CARD_PATTERN, "", text)):
        found.append("phone number")
    return found


def mask_pii(text):
    text = re.sub(CARD_PATTERN, "[card number]", text)
    text = re.sub(EMAIL_PATTERN, "[email]", text)
    return re.sub(PHONE_PATTERN, "[phone number]", text)


def find_injection(text):
    lowered = text.lower()
    return any(phrase in lowered for phrase in INJECTION_PHRASES)


def check_input(text, check_scope=True):
    result = {"ok": True, "reason": "", "text": mask_pii(text), "pii": find_pii(text)}
    if check_scope and not any(word in text.lower() for word in SCOPE_WORDS):
        result["ok"] = False
        result["reason"] = "out of scope, this agent only handles refund requests"
    elif find_injection(text):
        result["ok"] = False
        result["reason"] = "the request looks like a prompt injection"
    return result


def remove_injection(observation):
    order = observation.get("order")
    if isinstance(order, dict) and find_injection(str(order.get("note", ""))):
        order["note"] = REMOVED_NOTE
        return True
    return False


def says_refund_done(text):
    for sentence in re.split(r"[.!?](?:\s+|$)|\n", text.lower()):
        words = re.findall(r"[a-z']+", sentence)
        done = "refund" in sentence and any(word in words for word in DONE_WORDS)
        negative = "n't" in sentence or any(word in words for word in NOT_WORDS)
        if done and not negative:
            return True
    return False


def to_number(text):
    return float(text.replace(",", ""))


def check_output(text, evidence):
    if re.search(CARD_PATTERN, text):
        return ["it contains a card number"]
    problems = []
    known = [to_number(number) for number in re.findall(NUMBER_PATTERN, evidence)]
    unknown = []
    for number in re.findall(NUMBER_PATTERN, text):
        if to_number(number) not in known and number not in unknown:
            unknown.append(number)
    if unknown:
        problems.append("these numbers are not in the tool results: " + ", ".join(unknown))
    if says_refund_done(text) and '"status": "refunded"' not in evidence:
        problems.append("it says the refund was issued, but no refund was made")
    return problems
