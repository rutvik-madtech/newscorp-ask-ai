# Waits for every infra and approval pipeline a newscorp-infra commit started, then prints how each ended. Run it through 'devops'.
import argparse
import time

import boto3

p = argparse.ArgumentParser(description="Watch the pipelines a newscorp-infra commit started")
p.add_argument("commit", help="the commit on dev (a prefix is fine)")
p.add_argument("--timeout", type=int, default=1500, help="seconds to wait")
a = p.parse_args()

s = boto3.Session(region_name="us-east-1")
cp, cb, logs = s.client("codepipeline"), s.client("codebuild"), s.client("logs")
names = sorted(x["name"] for x in cp.list_pipelines()["pipelines"] if x["name"].endswith("-infra-dev") or x["name"].startswith("newscorp-cdl-approvals-"))


def run_for(name):
    for e in cp.list_pipeline_executions(pipelineName=name, maxResults=10)["pipelineExecutionSummaries"]:
        if any(r.get("revisionId", "").startswith(a.commit) for r in e.get("sourceRevisions", [])):
            return e
    return None


def waiting_for_approval(name, run):
    for stage in cp.get_pipeline_state(name=name)["stageStates"]:
        latest = stage.get("latestExecution", {})
        if stage["stageName"] == "Approve" and latest.get("pipelineExecutionId") == run["pipelineExecutionId"] and latest.get("status") == "InProgress":
            return True
    return False


def build_summary(name, run):
    lines = []
    for act in cp.list_action_executions(pipelineName=name, filter={"pipelineExecutionId": run["pipelineExecutionId"]})["actionExecutionDetails"]:
        build_id = act.get("output", {}).get("executionResult", {}).get("externalExecutionId", "")
        if act["stageName"] not in ("Plan", "Apply") or ":" not in build_id:
            continue
        b = cb.batch_get_builds(ids=[build_id])["builds"][0]
        events = logs.get_log_events(logGroupName=b["logs"]["groupName"], logStreamName=b["logs"]["streamName"], startFromHead=False, limit=500)["events"]
        hits = [e["message"].strip() for e in events if e["message"].lstrip().startswith(("Plan:", "Apply complete", "Error", "Approved by", "Only "))]
        lines.append(f"{act['stageName']} {act['status']}: {hits[-1][:110] if hits else 'no summary in the log'}")
    return lines


deadline = time.time() + a.timeout
while True:
    runs = {n: run_for(n) for n in names}
    pending = [n for n, r in runs.items() if r is None or (r["status"] == "InProgress" and not waiting_for_approval(n, r))]
    if not pending or time.time() > deadline:
        break
    time.sleep(20)

for n in names:
    r = runs[n]
    if r is None:
        print(f"{n:40} no run for {a.commit}")
        continue
    state = "Waiting for approval" if r["status"] == "InProgress" and waiting_for_approval(n, r) else r["status"]
    print(f"{n:40} {state:20} {r.get('stopTrigger', {}).get('reason', '')[:60]}")
    if r["status"] != "Stopped":
        for line in build_summary(n, r):
            print(f"{'':42}{line}")
if pending:
    print(f"Still running after {a.timeout}s: {', '.join(pending)}")
