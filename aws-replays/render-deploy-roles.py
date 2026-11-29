"""Write the CloudFormation template for the roles GitHub Actions deploys the heatmap stack with (see README.md).

GitHubDeployRole: assumed by this repository's main-branch workflows through the account's existing GitHub OIDC
provider; it can push to the heatmap image repository, update the ustc-dota2-heatmaps stack and hand that stack
the execution role. ExecutionRole: assumed by CloudFormation only, limited to resources named after the stack.
"""

import json

STACK = "ustc-dota2-heatmaps"
REPO = "BCSZSZ/ustc-dota2-hall-of-fame"


def sub(text: str) -> dict:
    return {"Fn::Sub": text}


named = lambda service, kind: sub(f"arn:aws:{service}:${{AWS::Region}}:${{AWS::AccountId}}:{kind}{STACK}-*")

template = {
    "AWSTemplateFormatVersion": "2010-09-09",
    "Description": "USTC Dota 2 hall of fame: GitHub Actions deploy roles for the heatmap stack",
    "Parameters": {"RepositoryName": {"Type": "String", "Description": "The heatmap stack's ECR repository name"}},
    "Resources": {
        "ExecutionRole": {"Type": "AWS::IAM::Role", "Properties": {
            "AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [{
                "Effect": "Allow", "Principal": {"Service": "cloudformation.amazonaws.com"}, "Action": "sts:AssumeRole"}]},
            "Policies": [{"PolicyName": "heatmap-stack", "PolicyDocument": {"Version": "2012-10-17", "Statement": [
                {"Effect": "Allow", "Action": "s3:*", "Resource": [sub(f"arn:aws:s3:::{STACK}-*"), sub(f"arn:aws:s3:::{STACK}-*/*")]},
                {"Effect": "Allow", "Action": "ecr:*", "Resource": named("ecr", "repository/")},
                {"Effect": "Allow", "Action": "sqs:*", "Resource": named("sqs", "")},
                {"Effect": "Allow", "Action": "lambda:*", "Resource": named("lambda", "function:")},
                {"Effect": "Allow", "Action": ["lambda:CreateEventSourceMapping", "lambda:UpdateEventSourceMapping",
                                               "lambda:DeleteEventSourceMapping", "lambda:GetEventSourceMapping",
                                               "lambda:ListEventSourceMappings", "lambda:TagResource"], "Resource": "*"},
                {"Effect": "Allow", "Action": "events:*", "Resource": named("events", "rule/")},
                {"Effect": "Allow", "Action": "logs:*", "Resource": [named("logs", "log-group:/aws/lambda/"),
                                                                     sub(f"arn:aws:logs:${{AWS::Region}}:${{AWS::AccountId}}:log-group:/aws/lambda/{STACK}-*:*")]},
                {"Effect": "Allow", "Action": ["iam:GetRole", "iam:CreateRole", "iam:DeleteRole", "iam:UpdateRole",
                                               "iam:UpdateAssumeRolePolicy", "iam:PutRolePolicy", "iam:GetRolePolicy",
                                               "iam:DeleteRolePolicy", "iam:AttachRolePolicy", "iam:DetachRolePolicy",
                                               "iam:ListRolePolicies", "iam:ListAttachedRolePolicies", "iam:TagRole",
                                               "iam:UntagRole", "iam:PassRole"],
                 "Resource": sub(f"arn:aws:iam::${{AWS::AccountId}}:role/{STACK}-*")},
                {"Effect": "Allow", "Action": ["logs:DescribeLogGroups", "sqs:ListQueues", "events:ListRules", "events:DescribeRule",
                                               "lambda:GetFunction", "s3:ListAllMyBuckets", "ecr:DescribeRepositories",
                                               "ssm:GetParameters"], "Resource": "*"},
            ]}}]}},
        "GitHubDeployRole": {"Type": "AWS::IAM::Role", "Properties": {
            "MaxSessionDuration": 3600,
            "AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [{
                "Effect": "Allow",
                "Principal": {"Federated": sub("arn:aws:iam::${AWS::AccountId}:oidc-provider/token.actions.githubusercontent.com")},
                "Action": "sts:AssumeRoleWithWebIdentity",
                "Condition": {"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                                               "token.actions.githubusercontent.com:sub": f"repo:{REPO}:ref:refs/heads/main"}}}]},
            "Policies": [{"PolicyName": "deploy-heatmaps", "PolicyDocument": {"Version": "2012-10-17", "Statement": [
                {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
                {"Effect": "Allow", "Action": ["ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
                                               "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage", "ecr:DescribeImages",
                                               "ecr:GetDownloadUrlForLayer"],
                 "Resource": sub("arn:aws:ecr:${AWS::Region}:${AWS::AccountId}:repository/${RepositoryName}")},
                {"Effect": "Allow", "Action": ["cloudformation:CreateChangeSet", "cloudformation:DescribeChangeSet",
                                               "cloudformation:ExecuteChangeSet", "cloudformation:DeleteChangeSet",
                                               "cloudformation:DescribeStacks", "cloudformation:DescribeStackEvents",
                                               "cloudformation:GetTemplateSummary", "cloudformation:GetTemplate"],
                 "Resource": sub(f"arn:aws:cloudformation:${{AWS::Region}}:${{AWS::AccountId}}:stack/{STACK}/*")},
                {"Effect": "Allow", "Action": "cloudformation:GetTemplateSummary", "Resource": "*"},
                {"Effect": "Allow", "Action": "iam:PassRole", "Resource": {"Fn::GetAtt": ["ExecutionRole", "Arn"]}},
            ]}}]}},
    },
    "Outputs": {
        "GitHubDeployRoleArn": {"Value": {"Fn::GetAtt": ["GitHubDeployRole", "Arn"]}},
        "ExecutionRoleArn": {"Value": {"Fn::GetAtt": ["ExecutionRole", "Arn"]}},
    },
}

print(json.dumps(template, indent=2))
