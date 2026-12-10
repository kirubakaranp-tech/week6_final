from refund_agent import tools

PENDING = "PENDING APPROVAL"
JSON_TYPES = {int: "integer", float: "number", str: "string"}

REGISTRY = {
    "get_order": {
        "fn": tools.get_order,
        "schema": {"order_id": int},
        "risk": "low",
        "description": "look up an order: customer, item, total and delivery",
    },
    "get_customer": {
        "fn": tools.get_customer,
        "schema": {"customer_id": int},
        "risk": "low",
        "description": "look up a customer's name and email",
    },
    "check_policy": {
        "fn": tools.check_policy,
        "schema": {"order_id": int},
        "risk": "low",
        "description": "check if an order can be refunded and the max refund",
    },
    "draft_email": {
        "fn": tools.draft_email,
        "schema": {"customer_id": int, "text": str},
        "risk": "medium",
        "description": "save an email draft for the customer, it is not sent",
    },
    "issue_refund": {
        "fn": tools.issue_refund,
        "schema": {"order_id": int, "amount": float},
        "risk": "high",
        "description": "send money back to the customer, a human must approve it",
    },
}


def tool_schemas():
    schemas = []
    for name, tool in REGISTRY.items():
        properties = {}
        for field, kind in tool["schema"].items():
            properties[field] = {"type": JSON_TYPES[kind]}
        schemas.append({
            "type": "function",
            "function": {
                "name": name,
                "description": f"{tool['description']} ({tool['risk']} risk)",
                "parameters": {"type": "object", "properties": properties, "required": list(tool["schema"])},
            },
        })
    return schemas


def check_args(name, args):
    if not isinstance(args, dict):
        raise ValueError("action_input must be a JSON object")
    clean = {}
    for field, kind in REGISTRY[name]["schema"].items():
        if field not in args:
            raise ValueError(f"missing argument {field}")
        try:
            clean[field] = kind(args[field])
        except (TypeError, ValueError):
            raise ValueError(f"{field} must be {kind.__name__}")
    return clean


async def run_tool(name, args, approved=False):
    if name not in REGISTRY:
        return {"status": "error", "message": f"unknown tool {name}"}
    try:
        clean = check_args(name, args)
    except ValueError as error:
        return {"status": "error", "message": str(error)}
    if REGISTRY[name]["risk"] == "high" and approved is not True:
        return {"status": PENDING, "message": f"{name} waits for a human to approve it"}
    try:
        return await REGISTRY[name]["fn"](**clean)
    except Exception as error:
        return {"status": "error", "message": str(error)}
