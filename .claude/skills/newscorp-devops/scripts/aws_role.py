# The saved newscorp-cdl-devops session: import session() from Python, or run a command with it (python aws_role.py <command> [args...])
import datetime
import json
import os
import sys

import boto3

CREDS = os.environ.get("NEWSCORP_DEVOPS_CREDS", os.path.expanduser("~/.newscorp-devops/creds.json"))
REGION = "us-east-1"


def creds():
    try:
        with open(CREDS) as f:
            c = json.load(f)
    except FileNotFoundError:
        sys.exit("Not signed in: ask the user for a 6-digit MFA code, then run 'devops signin <code>'")
    expires = datetime.datetime.fromisoformat(c["Expiration"])
    if expires <= datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=2):
        sys.exit(f"The newscorp-cdl-devops session expired at {expires:%Y-%m-%d %H:%M} UTC: ask the user for a new MFA code, then run 'devops signin <code>'")
    return c


def session(region=REGION):
    c = creds()
    return boto3.Session(aws_access_key_id=c["AccessKeyId"], aws_secret_access_key=c["SecretAccessKey"],
                         aws_session_token=c["SessionToken"], region_name=region)


def env():
    c = creds()
    e = {k: v for k, v in os.environ.items() if k != "AWS_PROFILE"}
    e.update(AWS_ACCESS_KEY_ID=c["AccessKeyId"], AWS_SECRET_ACCESS_KEY=c["SecretAccessKey"],
             AWS_SESSION_TOKEN=c["SessionToken"], AWS_REGION=REGION, AWS_DEFAULT_REGION=REGION)
    tools = os.environ.get("NEWSCORP_DEVOPS_TOOLS")
    if tools:
        e["PATH"] = os.pathsep.join([os.path.join(tools, "bin"), os.path.join(tools, "venv", "bin"), e.get("PATH", "")])
    return e


if __name__ == "__main__":
    if sys.argv[1:] == ["--whoami"]:
        c = creds()
        arn = session().client("sts").get_caller_identity()["Arn"]
        print(f"{arn.split(':')[-1]}, session valid until {datetime.datetime.fromisoformat(c['Expiration']):%Y-%m-%d %H:%M} UTC")
    elif len(sys.argv) > 1:
        os.execvpe(sys.argv[1], sys.argv[1:], env())
    else:
        sys.exit("usage: aws_role.py <command> [args...] | --whoami")
