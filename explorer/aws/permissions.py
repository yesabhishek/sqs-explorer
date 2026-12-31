"""The IAM policies the app hands out on the connect screen."""

import json

READ = [
    "sqs:ListQueues",
    "sqs:GetQueueAttributes",
    "sqs:GetQueueUrl",
    "sqs:ReceiveMessage",
    "sqs:ChangeMessageVisibility",
    "cloudwatch:GetMetricData",
    "cloudtrail:LookupEvents",
    "cloudtrail:DescribeTrails",
    "logs:FilterLogEvents",
    "lambda:ListEventSourceMappings",
    "sns:ListSubscriptions",
    "events:ListRuleNamesByTarget",
]
WRITE = [
    "sqs:SendMessage",
    "sqs:DeleteMessage",
    "sqs:CreateQueue",
    "sqs:DeleteQueue",
    "sqs:PurgeQueue",
    "sqs:StartMessageMoveTask",
]


def policy(actions: list[str]) -> str:
    statement = {"Effect": "Allow", "Action": actions, "Resource": "*"}
    return json.dumps({"Version": "2012-10-17", "Statement": [statement]}, indent=2)


LOOK_AROUND = policy(READ)
DO_EVERYTHING = policy(READ + WRITE)
