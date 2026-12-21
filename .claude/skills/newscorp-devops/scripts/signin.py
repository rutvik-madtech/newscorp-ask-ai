# Signs in to the newscorp-cdl-devops role with the user's 6-digit MFA code; the session goes to a 0600 file, never to the output
import argparse
import json
import os
import sys

import boto3

ROLE = "arn:aws:iam::140561641190:role/newscorp-cdl-devops"
SERIAL = "arn:aws:iam::140561641190:mfa/Rutvik-iphone-authenticator"
CREDS = os.environ.get("NEWSCORP_DEVOPS_CREDS", os.path.expanduser("~/.newscorp-devops/creds.json"))

parser = argparse.ArgumentParser(description="Sign in to the newscorp-cdl-devops role with an MFA code")
parser.add_argument("code", help="the 6-digit code from the user's authenticator app")
parser.add_argument("--serial", default=os.environ.get("NEWSCORP_DEVOPS_MFA_SERIAL", SERIAL))
args = parser.parse_args()

if not os.environ.get("AWS_ACCESS_KEY_ID"):
    sys.exit("No IAM user key in this environment: the session must run in the Madconnect cloud environment, which holds it")

sts = boto3.Session(region_name="us-east-1").client("sts")
creds = None
for seconds in (43200, 3600):
    try:
        creds = sts.assume_role(RoleArn=ROLE, RoleSessionName="rutvik-devops", SerialNumber=args.serial,
                                TokenCode=args.code, DurationSeconds=seconds)["Credentials"]
        break
    except sts.exceptions.ClientError as e:
        if "DurationSeconds" not in str(e):
            sys.exit(f"Sign-in failed: {e.response['Error']['Code']}: {e.response['Error']['Message'][:200]}")

os.makedirs(os.path.dirname(CREDS), mode=0o700, exist_ok=True)
fd = os.open(CREDS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({"AccessKeyId": creds["AccessKeyId"], "SecretAccessKey": creds["SecretAccessKey"],
               "SessionToken": creds["SessionToken"], "Expiration": creds["Expiration"].isoformat()}, f)

who = boto3.Session(aws_access_key_id=creds["AccessKeyId"], aws_secret_access_key=creds["SecretAccessKey"],
                    aws_session_token=creds["SessionToken"]).client("sts").get_caller_identity()["Arn"]
print(f"Signed in as {who.split(':')[-1]} until {creds['Expiration']:%Y-%m-%d %H:%M} UTC")
