import os

import boto3
from dotenv import load_dotenv

load_dotenv()

region = os.getenv("AWS_DEFAULT_REGION", os.getenv("AWS_REGION", "ap-southeast-2"))
profile = os.getenv("AWS_PROFILE")

if profile:
    session = boto3.Session(profile_name=profile, region_name=region)
else:
    # In Lambda, boto3 will use the function's IAM role credentials.
    session = boto3.Session(region_name=region)

dynamodb = session.resource("dynamodb")
sqs = session.client("sqs")
s3 = session.client("s3")

task_table = dynamodb.Table(os.environ["AGENTFORGE_TASK_TABLE"])
task_queue_url = os.environ["AGENTFORGE_TASK_QUEUE_URL"]
documents_bucket = os.environ["AGENTFORGE_DOCUMENTS_BUCKET"]