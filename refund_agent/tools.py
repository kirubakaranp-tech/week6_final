import asyncio
import random

from refund_agent.helpers import add_line, find, now, read_json, read_lines

ORDERS_FILE = "data/orders.json"
CUSTOMERS_FILE = "data/customers.json"
DRAFTS_FILE = "results/email_drafts.jsonl"
REFUNDS_FILE = "results/refunds.jsonl"
OUTBOX_FILE = "results/outbox.jsonl"
LOOKUP_SECONDS = 1
FAIL_RATE = 0.5


def check_rules(order_id):
    order = find(read_json(ORDERS_FILE), "order_id", order_id)
    if order is None:
        return {"status": "not eligible", "reason": f"order {order_id} does not exist"}
    if order["delivery"] != "delivered":
        return {"status": "not eligible", "reason": f"the order is {order['delivery']}, not delivered yet"}
    if order["refunded"] or find(read_lines(REFUNDS_FILE), "order_id", order_id):
        return {"status": "not eligible", "reason": "the order was already refunded"}
    if order["category"] in ["gift card", "final sale"]:
        return {"status": "not eligible", "reason": f"{order['category']} items cannot be refunded"}
    days = order["days_since_delivery"]
    if days > 30:
        return {"status": "not eligible", "reason": f"delivered {days} days ago, the limit is 30 days"}
    return {"status": "eligible", "reason": f"delivered {days} days ago, within 30 days", "max_refund": order["total"]}


async def get_order(order_id):
    await asyncio.sleep(LOOKUP_SECONDS)
    order = find(read_json(ORDERS_FILE), "order_id", order_id)
    if order is None:
        return {"status": "not found", "message": f"order {order_id} does not exist"}
    return {"status": "found", "order": order}


async def get_customer(customer_id):
    await asyncio.sleep(LOOKUP_SECONDS)
    customer = find(read_json(CUSTOMERS_FILE), "customer_id", customer_id)
    if customer is None:
        return {"status": "not found", "message": f"customer {customer_id} does not exist"}
    return {"status": "found", "customer": customer}


async def check_policy(order_id):
    await asyncio.sleep(LOOKUP_SECONDS)
    if random.random() < FAIL_RATE:
        raise TimeoutError("timeout")
    return check_rules(order_id)


async def draft_email(customer_id, text):
    customer = find(read_json(CUSTOMERS_FILE), "customer_id", customer_id)
    if customer is None:
        return {"status": "error", "message": f"customer {customer_id} does not exist"}
    draft_id = len(read_lines(DRAFTS_FILE)) + 1
    add_line(DRAFTS_FILE, {"draft_id": draft_id, "to": customer["email"], "text": text, "created": now()})
    return {"status": "draft saved", "draft_id": draft_id, "to": customer["email"]}


async def send_email(draft_id):
    draft = find(read_lines(DRAFTS_FILE), "draft_id", draft_id)
    if draft is None:
        return {"status": "error", "message": f"draft {draft_id} does not exist"}
    if find(read_lines(OUTBOX_FILE), "draft_id", draft_id):
        return {"status": "error", "message": f"draft {draft_id} was already sent"}
    add_line(OUTBOX_FILE, {"draft_id": draft_id, "to": draft["to"], "text": draft["text"], "sent": now()})
    return {"status": "sent", "draft_id": draft_id, "to": draft["to"]}


async def issue_refund(order_id, amount):
    policy = check_rules(order_id)
    if policy["status"] != "eligible":
        return {"status": "error", "message": policy["reason"]}
    if amount <= 0 or amount > policy["max_refund"]:
        return {"status": "error", "message": f"amount must be more than 0 and at most {policy['max_refund']}"}
    add_line(REFUNDS_FILE, {"order_id": order_id, "amount": amount, "time": now()})
    return {"status": "refunded", "order_id": order_id, "amount": amount}
