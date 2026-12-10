from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from refund_agent import agent, database

app = FastAPI(title="Customer Refund Agent")


class RunRequest(BaseModel):
    user: str
    task: str


@app.post("/runs")
async def start_run(request: RunRequest):
    try:
        result = await agent.run_agent(request.task, request.user)
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error))
    if result["status"] == "rate limited":
        raise HTTPException(status_code=429, detail=result["stop_reason"])
    return result


@app.get("/pending-actions")
def pending_actions():
    return database.pending_actions()


@app.post("/pending-actions/{action_id}/approve")
async def approve(action_id: int):
    return await decide(action_id, True)


@app.post("/pending-actions/{action_id}/reject")
async def reject(action_id: int):
    return await decide(action_id, False)


async def decide(action_id, approved):
    try:
        return await agent.decide(action_id, approved)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error))
