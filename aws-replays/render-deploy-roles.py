"""Write the CloudFormation template for the roles GitHub Actions deploys the heatmap stack with (see README.md).

GitHubDeployRole: assumed by this repository's main-branch workflows through the account's existing GitHub OIDC
provider; it can push to the heatmap image repository, update the ustc-dota2-heatmaps stack and hand that stack
the execution role. ExecutionRole: assumed by CloudFormation only, limited to resources named after the stack.
FunctionBoundary: the most the Lambda role can ever do. The execution role may only create or change that role
with this boundary attached, so a template pushed through GitHub cannot grant itself more than the batch needs.
"""

import json

STACK = "ustc-dota2-heatmaps"
# The repository's OIDC subject uses GitHub's immutable form (owner and repository IDs), so a renamed or re-created
# repository of the same name cannot assume the role.
SUBJECT_PREFIX = "repo:BCSZSZ@18397912/ustc-dota2-hall-of-fame@1444264064"


def sub(text: str) -> dict:
    return {"Fn::Sub": text}


named = lambda service, kind: sub(f"arn:aws:{service}:${{AWS::Region}}:${{AWS::AccountId}}:{kind}{STACK}-*")

FUNCTION_ROLE = sub(f"arn:aws:iam::${{AWS::AccountId}}:role/{STACK}-FunctionRole-*")
BOUNDARY = {"iam:PermissionsBoundary": {"Ref": "FunctionBoundary"}}

template = {
    "AWSTemplateFormatVersion": "2010-09-09",
    "Description": "USTC Dota 2 hall of fame: GitHub Actions deploy roles for the heatmap stack",
    "Parameters": {"RepositoryName": {"Type": "String", "Description": "The heatmap stack's ECR repository name"}},
    "Resources": {
        "FunctionBoundary": {"Type": "AWS::IAM::ManagedPolicy", "Properties": {
            "Description": "Upper bound for the heatmap Lambdas' role",
            "PolicyDocument": {"Version": "2012-10-17", "Statement": [
                {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"],
                 "Resource": [sub(f"arn:aws:s3:::{STACK}-*"), sub(f"arn:aws:s3:::{STACK}-*/*")]},
                {"Effect": "Allow", "Action": ["sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"],
                 "Resource": named("sqs", "")},
                {"Effect": "Allow", "Action": "ssm:GetParameter",
                 "Resource": sub("arn:aws:ssm:${AWS::Region}:${AWS::AccountId}:parameter/ustc-dota2/*")},
                {"Effect": "Allow", "Action": "kms:Decrypt", "Resource": "*",
                 "Condition": {"StringEquals": {"kms:ViaService": sub("ssm.${AWS::Region}.amazonaws.com")}}},
                {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"], "Resource": "*"},
            ]}}},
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
                # Only the Lambda role, and only with the boundary on it.
                {"Effect": "Allow", "Action": ["iam:CreateRole", "iam:PutRolePolicy", "iam:AttachRolePolicy",
                                               "iam:PutRolePermissionsBoundary"],
                 "Resource": FUNCTION_ROLE, "Condition": {"StringEquals": BOUNDARY}},
                {"Effect": "Allow", "Action": ["iam:GetRole", "iam:DeleteRole", "iam:UpdateRole", "iam:GetRolePolicy",
                                               "iam:DeleteRolePolicy", "iam:DetachRolePolicy", "iam:ListRolePolicies",
                                               "iam:ListAttachedRolePolicies", "iam:TagRole", "iam:UntagRole", "iam:PassRole"],
                 "Resource": FUNCTION_ROLE},
                {"Effect": "Deny", "Action": ["iam:DeleteRolePermissionsBoundary", "iam:UpdateAssumeRolePolicy"], "Resource": "*"},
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
                                               "token.actions.githubusercontent.com:sub": f"{SUBJECT_PREFIX}:ref:refs/heads/main"}}}]},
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
        "FunctionBoundaryArn": {"Value": {"Ref": "FunctionBoundary"}},
    },
}

print(json.dumps(template, indent=2))
