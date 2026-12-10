import asyncio
import getpass
import json
import sys
import time
import uuid

from refund_agent import audit, guards, llm, prompts, router

MAX_SUBTASKS = 3
DEMO_REQUEST = "Where is my order 1046, and which payment methods do you accept?"


def split(request):
    messages = [
        {"role": "system", "content": prompts.SPLIT_PROMPT},
        {"role": "user", "content": request},
    ]
    reply, tokens = llm.ask_llm(messages)
    text = reply["text"]
    try:
        subtasks = json.loads(text[text.find("["):text.rfind("]") + 1])
    except ValueError:
        return [request]
    subtasks = [str(item).strip() for item in subtasks if str(item).strip()]
    return subtasks[:MAX_SUBTASKS] or [request]


def combine(request, results):
    if len(results) == 1:
        return results[0]["answer"]
    answers = "\n".join(f"- {result['answer']}" for result in results)
    messages = [
        {"role": "system", "content": prompts.COMBINE_PROMPT},
        {"role": "user", "content": f"Customer message: {request}\n\nAnswers from the agents:\n{answers}"},
    ]
    reply, tokens = llm.ask_llm(messages)
    answer = reply["text"].strip()
    if not answer or guards.check_output(answer, request + "\n" + answers):
        return answers
    return answer


async def orchestrate(request, user):
    job_id = "job-" + uuid.uuid4().hex[:8]
    request = guards.mask_pii(request)
    if guards.find_injection(request):
        answer = "Sorry, this message looks like a prompt injection, so no agent was used."
        observation = {"status": "blocked", "reason": "possible prompt injection"}
        audit.log_step(job_id, answer, "input_guard", {"request": request}, observation, 0)
        return {"job_id": job_id, "subtasks": [], "results": [], "seconds": 0.0, "answer": answer}
    subtasks = await asyncio.to_thread(split, request)
    observation = {"status": "done", "subtasks": subtasks}
    thought = "Split the message into independent sub-tasks."
    audit.log_step(job_id, thought, "split", {"request": request}, observation, 0)
    start = time.perf_counter()
    results = await asyncio.gather(*[router.send(subtask, user) for subtask in subtasks])
    seconds = time.perf_counter() - start
    for result in results:
        observation = {"status": result["status"], "agent": result["agent"], "run_id": result["run_id"]}
        audit.log_step(job_id, "The router picked an agent.", "route", {"subtask": result["request"]}, observation, 0)
    answer = await asyncio.to_thread(combine, request, results)
    audit.log_step(job_id, "Combine the agent answers into one answer.", "final_answer", {}, answer, 0)
    return {"job_id": job_id, "subtasks": subtasks, "results": results, "seconds": seconds, "answer": answer}


def main():
    request = " ".join(sys.argv[1:]) or DEMO_REQUEST
    print("Request:", request)
    try:
        job = asyncio.run(orchestrate(request, getpass.getuser()))
    except RuntimeError as error:
        print("Stopped:", error)
        return
    print("Sub-tasks:", json.dumps(job["subtasks"]))
    for result in job["results"]:
        print(f"- {result['agent']} agent ({result['seconds']:.1f} s): {result['request']}")
        print(f"  {result['answer']}")
    one_by_one = sum(result["seconds"] for result in job["results"])
    print(f"Sub-agents in parallel: {job['seconds']:.1f} s (one after another: {one_by_one:.1f} s)")
    print("\nAnswer:", job["answer"])


if __name__ == "__main__":
    main()
