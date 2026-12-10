from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from refund_agent import agent, audit, database

app = FastAPI(title="Customer Refund Agent")


class RunRequest(BaseModel):
    user: str
    task: str


@app.post("/runs")
async def start_run(request: RunRequest):
    try:
        return await agent.run_agent(request.task, request.user)
    except agent.RateLimitError as error:
        raise HTTPException(status_code=429, detail=str(error))
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error))


@app.get("/runs/{run_id}")
def get_run(run_id: str):
    run = database.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"run {run_id} does not exist")
    steps = [audit.short_line(record) for record in audit.get_audit(run_id)]
    return {
        "run_id": run_id,
        "user": run["user"],
        "status": run["status"],
        "stop_reason": run["stop_reason"],
        "answer": run["answer"],
        "steps": steps,
    }


@app.get("/pending-actions")
def pending_actions(status: str = "pending"):
    return database.list_actions(status)


@app.post("/pending-actions/{action_id}/approve")
async def approve(action_id: int, reviewer: str = "store team"):
    return await decide(action_id, True, reviewer)


@app.post("/pending-actions/{action_id}/reject")
async def reject(action_id: int, reviewer: str = "store team"):
    return await decide(action_id, False, reviewer)


@app.get("/notifications")
def notifications():
    return database.get_notifications()


async def decide(action_id, approved, reviewer):
    try:
        return await agent.decide(action_id, approved, reviewer)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error))
