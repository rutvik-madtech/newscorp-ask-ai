# AWS access

## Sign-in model

| Piece | Value |
|---|---|
| Account | `140561641190` (`nna-nchq-prod-datadex`), region `us-east-1`; the dev environment |
| IAM user | `newscorp-cdl-devops`. Its key is in the Madconnect cloud environment's variables. On its own it can only assume the role below |
| Role | `arn:aws:iam::140561641190:role/newscorp-cdl-devops`, assumed with MFA, sessions up to 12 hours, session name `rutvik-devops` |
| MFA device | `arn:aws:iam::140561641190:mfa/Rutvik-iphone-authenticator`; the user reads the 6-digit code from their phone |
| Networks | The role works only from Anthropic's published outbound ranges, which cloud sessions use. It won't work from a laptop |

`scripts/signin.py` (run as `devops signin <code>`) does the assume-role call and writes the session to `~/.newscorp-devops/creds.json` with mode 0600. `scripts/aws_role.py` reads it: `devops <command>` runs a command with it, and Python can `from aws_role import session`. Override paths with `NEWSCORP_DEVOPS_CREDS` and `NEWSCORP_DEVOPS_TOOLS` if needed.

If sign-in fails:
- `No IAM user key in this environment`: the session isn't in the Madconnect environment.
- `AccessDenied ... MultiFactorAuthentication` or `invalid MFA one time pass code`: the code was mistyped or expired (they last about 30 seconds); ask for a fresh one.
- Anything about the source IP: the session isn't running in Anthropic's cloud.

## What the DevOps role can do

- Everything in AWS's `PowerUserAccess` (all services except IAM, Organizations and account settings), within the project.
- IAM for the project's own identities: create and change roles named `newscorp-cdl-*` and `cdl-api-*`, policies named `newscorp-cdl-*`, instance profiles named `newscorp-cdl-*` and `cdl-api-*`, pass those roles. Read everything in IAM, and run the policy simulator.

## What it can never do (denied in `terraform/access`)

- Create or change IAM users, access keys, groups, login profiles, MFA devices or identity providers.
- Change its own role, its own user or the branch rule policy `newscorp-cdl-codecommit-pr-only`.
- Assume any other role. To check what another role can do, use the IAM policy simulator, never `sts:AssumeRole`.
- Change CloudTrail, Config, GuardDuty or Security Hub.
- Touch anything tagged with another `Project` than `newscorp-cdl`, or buckets, secrets, KMS keys, event rules, DynamoDB tables and log groups outside the project.
- Use CodeCommit repositories other than `newscorp-infra` and `cdl-*`. A new repository must be named `cdl-<something>`; `newscorp-infra-icl` is out of reach.
- Create an IAM policy whose name doesn't start with `newscorp-cdl-`. Name new boundaries and policies `newscorp-cdl-...`.
- Push to `dev` or `main` in any repository; those change only through merged pull requests.

`nct-admin` is NCT's administrator role (Vaibhav and Venkat). The `nct-*` roles are managed by the NCT landing zone; never change them.

## Using the session from Python

```python
import sys
sys.path.insert(0, "<this skill>/scripts")
from aws_role import session

s = session()
print(s.client("sts").get_caller_identity()["Arn"])
```

Run Python through the tools' interpreter (`devops python3 -` with a heredoc, or `devops python3 file.py`), because that's where boto3 is installed. Under `devops`, plain `boto3.Session()` also picks up the role from the environment.

## Checking IAM without assuming roles

The simulator answers "would this principal be allowed" with the principal's own policies, its permissions boundary, and the organization's SCPs:

```python
iam = session().client("iam")
r = iam.simulate_principal_policy(
    PolicySourceArn="arn:aws:iam::140561641190:role/cdl-api-dev-role",
    ActionNames=["sqs:SendMessage"],
    ResourceArns=["arn:aws:sqs:us-east-1:140561641190:cdl-api-dev-delivery-requests"],
    # PolicyInputList=[json.dumps(new_identity_policy)],                 # add a policy you're about to grant
    # PermissionsBoundaryPolicyInputList=[json.dumps(new_boundary)],     # replace the boundary with a planned one
    # ContextEntries=[{"ContextKeyName": "s3:prefix", "ContextKeyValues": ["x/"], "ContextKeyType": "string"}],
)["EvaluationResults"][0]
print(r["EvalDecision"], r.get("PermissionsBoundaryDecisionDetail"), r.get("OrganizationsDecisionDetail"))
```

- `simulate_custom_policy` evaluates policy documents on their own; use it for a pipeline's new write policy.
- Resource policies (bucket, queue, key and API policies) aren't included unless you pass `ResourcePolicy`. Most project buckets and queues have none, but check before trusting an "allowed".
- Check both sides: what must be allowed, and what must stay denied (data, other teams' resources, the boundary itself).
- Pass context keys as `ContextKeyType: "string"`; for `codecommit:References`, `stringList` gives wrong answers.
- The API throttles; add `Config(retries={"max_attempts": 10, "mode": "adaptive"})` and a short sleep in loops.

## CloudTrail

`lookup_events` covers 90 days of management events, usually 5 to 15 minutes behind. It's useful for:
- who did something: `LookupAttributes=[{"AttributeKey": "EventName", "AttributeValue": "CreatePolicyVersion"}]` shows, for example, which `nct-admin` session applied a policy;
- which read calls a Terraform plan makes: plan, wait, then look up `Username = rutvik-devops` over that window;
- access errors from a role after a change: look for `errorCode` in its events.
