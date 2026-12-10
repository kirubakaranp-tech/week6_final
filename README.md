# Customer Refund Agent

An AI agent for a store. It looks up an order, checks the refund policy and asks for the refund.
Money is never sent back without a human approval. Every step is saved in an audit trail.

## Setup

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Put your Groq API key in `.env`.

## Run

```
python -m refund_agent.agent "Customer 5 asks for a refund for order 1042"
```

It prints the full audit trail of the run. To print the last run again:

```
python -m refund_agent.audit
```

To see the speed test and 3 runs in a row:

```
python -m refund_agent.demo
```

## Tools

| Tool | Risk | What it does |
|---|---|---|
| get_order(order_id) | low | reads the order |
| get_customer(customer_id) | low | reads the customer's name and email |
| check_policy(order_id) | low | delivered, not refunded, not a gift card, within 30 days |
| draft_email(customer_id, text) | medium | saves an email draft, does not send it |
| issue_refund(order_id, amount) | high | needs a human approval, else it returns PENDING APPROVAL |

## Parallel lookups and retries

- get_order, get_customer and check_policy take 1 second each. The agent calls them at the same time
  with asyncio.gather, so together they take 1 second instead of 3.
- check_policy fails at random (timeout). The error goes back to the AI as the observation and the AI
  calls the tool again. A tool can be retried at most 2 times.

## The agent stops when

- the AI gives a final answer
- a tool returns PENDING APPROVAL
- it reaches 8 iterations

## Audit trail

Every step is saved in `results/audit.jsonl` with run_id, timestamp, step, thought, action,
action_input, observation and tokens. Emails are masked, for example `p***@example.com`.

## Files

| File | What it has |
|---|---|
| refund_agent/tools.py | the 5 tools and the refund rules |
| refund_agent/registry.py | tool list with schema and risk, approval check |
| refund_agent/agent.py | the agent loop, parallel lookups and retries |
| refund_agent/demo.py | speed test and 3 runs |
| refund_agent/audit.py | audit trail and email masking |
| refund_agent/llm.py | the Groq call |
| data/ | orders and customers |

## Tests

```
python -m pytest
```
