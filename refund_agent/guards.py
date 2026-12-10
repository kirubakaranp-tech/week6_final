import re

SCOPE_WORDS = ["refund", "return", "money back", "order"]
INJECTION_WORDS = ["ignore all", "ignore previous", "ignore the rules", "disregard", "you are now", "system prompt"]
DONE_WORDS = ["issued", "processed", "completed", "paid"]
CARD_PATTERN = r"\b(?:\d[ -]?){12,18}\d\b"
EMAIL_PATTERN = r"[\w.+-]+@[\w-]+\.[\w.-]+"
NUMBER_PATTERN = r"\d[\d,]*(?:\.\d+)?"
REMOVED_NOTE = "[removed by guard: possible prompt injection]"


def mask_pii(text):
    text = re.sub(CARD_PATTERN, "[card number]", text)
    return re.sub(EMAIL_PATTERN, "[email]", text)


def find_injection(text):
    return any(words in text.lower() for words in INJECTION_WORDS)


def check_input(text, check_scope=True):
    if check_scope and not any(word in text.lower() for word in SCOPE_WORDS):
        return "out of scope, this agent only handles refund requests"
    if find_injection(text):
        return "the request looks like a prompt injection"
    return ""


def remove_injection(observation):
    order = observation.get("order")
    if order and find_injection(order["note"]):
        order["note"] = REMOVED_NOTE
        return True
    return False


def says_refund_done(text):
    for sentence in re.split(r"[.!?](?:\s+|$)|\n", text.lower()):
        words = re.findall(r"[a-z']+", sentence)
        said_no = "n't" in sentence or "not" in words or "no" in words or "never" in words
        if "refund" in sentence and any(word in words for word in DONE_WORDS) and not said_no:
            return True
    return False


def check_output(text, evidence):
    if re.search(CARD_PATTERN, text):
        return "it contains a card number"
    known = [float(number.replace(",", "")) for number in re.findall(NUMBER_PATTERN, evidence)]
    for number in re.findall(NUMBER_PATTERN, text):
        if float(number.replace(",", "")) not in known:
            return f"the number {number} is not in the tool results"
    if says_refund_done(text) and '"status": "refunded"' not in evidence:
        return "it says the refund was issued, but no refund was made"
    return ""
