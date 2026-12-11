"""A boto3 session whose credentials renew themselves inside GitHub Actions.

configure-aws-credentials gives a one-hour session; a long evaluation outlives it. Here botocore refreshes the
credentials before they expire by asking GitHub for a fresh OIDC token (the job has id-token: write) and assuming the
same role again. Outside GitHub Actions it returns a normal session.
"""
import json
import os
import urllib.request

import boto3
from botocore.credentials import RefreshableCredentials
from botocore.session import get_session


def _github_token():
    url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"] + "&audience=sts.amazonaws.com"
    req = urllib.request.Request(url, headers={"Authorization": "bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]})
    return json.load(urllib.request.urlopen(req, timeout=20))["value"]


def session(region, role_arn=None):
    role_arn = role_arn or os.environ.get("ROLE_ARN")
    if not (role_arn and os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL")):
        return boto3.Session(region_name=region)

    def refresh():
        c = boto3.client("sts", region_name=region).assume_role_with_web_identity(
            RoleArn=role_arn, RoleSessionName="eval", WebIdentityToken=_github_token(), DurationSeconds=3600)["Credentials"]
        return {"access_key": c["AccessKeyId"], "secret_key": c["SecretAccessKey"], "token": c["SessionToken"],
                "expiry_time": c["Expiration"].isoformat()}

    bs = get_session()
    bs._credentials = RefreshableCredentials.create_from_metadata(metadata=refresh(), refresh_using=refresh, method="github-oidc")
    bs.set_config_variable("region", region)
    return boto3.Session(botocore_session=bs)
