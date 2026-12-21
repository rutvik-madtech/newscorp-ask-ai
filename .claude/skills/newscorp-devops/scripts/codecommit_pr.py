# CodeCommit pull requests: list, show, create and merge (fast-forward when the branch hasn't moved, otherwise a merge commit). Run it through 'devops'.
import argparse
import json
import subprocess
import sys

import boto3

cc = boto3.Session(region_name="us-east-1").client("codecommit")


def target(pid):
    pr = cc.get_pull_request(pullRequestId=str(pid))["pullRequest"]
    return pr, pr["pullRequestTargets"][0]


def branch_head(repo, ref):
    return cc.get_branch(repositoryName=repo, branchName=ref.removeprefix("refs/heads/"))["branch"]["commitId"]


def cmd_list(a):
    ids, token = [], None
    while True:
        page = cc.list_pull_requests(repositoryName=a.repo, pullRequestStatus=a.status, **({"nextToken": token} if token else {}))
        ids += page["pullRequestIds"]
        token = page.get("nextToken")
        if not token:
            break
    for pid in ids:
        pr, t = target(pid)
        print(f"PR {pid}: {pr['title'][:90]} | {t['sourceReference'].removeprefix('refs/heads/')} -> "
              f"{t['destinationReference'].removeprefix('refs/heads/')} | {pr['authorArn'].split('/')[-1]} | {pr['creationDate']:%Y-%m-%d}")
    if not ids:
        print(f"No {a.status.lower()} pull requests in {a.repo}")


def cmd_show(a):
    pr, t = target(a.pr)
    head = branch_head(t["repositoryName"], t["destinationReference"])
    options = cc.get_merge_options(repositoryName=t["repositoryName"], sourceCommitSpecifier=t["sourceCommit"],
                                   destinationCommitSpecifier=head)["mergeOptions"]
    print(json.dumps({
        "id": pr["pullRequestId"], "title": pr["title"], "status": pr["pullRequestStatus"], "repository": t["repositoryName"],
        "author": pr["authorArn"].split("/")[-1], "source": t["sourceReference"], "source_commit": t["sourceCommit"],
        "destination": t["destinationReference"], "destination_head": head, "merged": t["mergeMetadata"]["isMerged"],
        "merge_options": options, "description": pr.get("description", ""),
    }, indent=2, default=str))


def cmd_create(a):
    with open(a.description_file) as f:
        description = f.read().strip()
    pr = cc.create_pull_request(title=a.title, description=description, targets=[{
        "repositoryName": a.repo, "sourceReference": a.branch, "destinationReference": a.into}])["pullRequest"]
    t = pr["pullRequestTargets"][0]
    print(f"PR {pr['pullRequestId']} opened: {a.branch} -> {a.into} at {t['sourceCommit'][:7]} (destination {t['destinationCommit'][:7]})")


def cmd_merge(a):
    pr, t = target(a.pr)
    repo, source = t["repositoryName"], t["sourceCommit"]
    if pr["pullRequestStatus"] != "OPEN":
        sys.exit(f"PR {a.pr} is {pr['pullRequestStatus']}")
    if not source.startswith(a.commit):
        sys.exit(f"PR {a.pr} is at {source[:7]}, not the reviewed {a.commit}: review the new commits first")
    head = branch_head(repo, t["destinationReference"])
    options = cc.get_merge_options(repositoryName=repo, sourceCommitSpecifier=source, destinationCommitSpecifier=head)["mergeOptions"]
    if "FAST_FORWARD_MERGE" in options:
        cc.merge_pull_request_by_fast_forward(pullRequestId=str(a.pr), repositoryName=repo, sourceCommitId=source)
    elif not a.merge_commit:
        sys.exit(f"{t['destinationReference'].removeprefix('refs/heads/')} has moved since this branch was cut, so the merged result "
                 "isn't what was planned. Merge it into the branch, push, re-plan and re-check, then merge again; "
                 "pass --merge-commit only when the user accepts merging without that")
    else:
        email = a.email or subprocess.run(["git", "config", "--get", "user.email"], capture_output=True, text=True).stdout.strip()
        if not email:
            sys.exit("A merge commit needs an author email: pass --email or set git config user.email")
        if not cc.get_merge_conflicts(repositoryName=repo, destinationCommitSpecifier=head, sourceCommitSpecifier=source,
                                      mergeOption="THREE_WAY_MERGE")["mergeable"]:
            sys.exit(f"PR {a.pr} conflicts with {t['destinationReference']}: merge the branch in and resolve it first")
        cc.merge_pull_request_by_three_way(pullRequestId=str(a.pr), repositoryName=repo, sourceCommitId=source,
                                           commitMessage=f"Merge PR {a.pr}: {pr['title']}", authorName=a.author, email=email,
                                           conflictDetailLevel="FILE_LEVEL", conflictResolutionStrategy="NONE")
    print(f"PR {a.pr} merged; {t['destinationReference'].removeprefix('refs/heads/')} is at {branch_head(repo, t['destinationReference'])}")


p = argparse.ArgumentParser(description=__doc__)
sub = p.add_subparsers(dest="command", required=True)
s = sub.add_parser("list"); s.add_argument("--repo", default="newscorp-infra"); s.add_argument("--status", default="OPEN", choices=["OPEN", "CLOSED"]); s.set_defaults(fn=cmd_list)
s = sub.add_parser("show"); s.add_argument("pr"); s.set_defaults(fn=cmd_show)
s = sub.add_parser("create"); s.add_argument("--repo", default="newscorp-infra"); s.add_argument("--branch", required=True)
s.add_argument("--into", default="dev"); s.add_argument("--title", required=True); s.add_argument("--description-file", required=True); s.set_defaults(fn=cmd_create)
s = sub.add_parser("merge"); s.add_argument("pr"); s.add_argument("--commit", required=True, help="the source commit that was reviewed (a prefix is fine)")
s.add_argument("--author", default="Rutvik"); s.add_argument("--email")
s.add_argument("--merge-commit", action="store_true", help="allow a merge commit when the branch has moved; the merged tree wasn't planned"); s.set_defaults(fn=cmd_merge)
args = p.parse_args()
args.fn(args)
