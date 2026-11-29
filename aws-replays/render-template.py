"""Write the CloudFormation template for the recent-normal-game heatmap pipeline to stdout (see README.md)."""

import json

ARN_BUCKET = {"Fn::GetAtt": ["Bucket", "Arn"]}
BUCKET_OBJECTS = {"Fn::Sub": "${Bucket.Arn}/*"}
HAS_IMAGE = "HasImage"


def function(command: str, memory: int, timeout: int, extra_env: dict | None = None, **extra) -> dict:
    return {
        "Type": "AWS::Lambda::Function",
        "Condition": HAS_IMAGE,
        "Properties": {
            "PackageType": "Image",
            "Code": {"ImageUri": {"Ref": "ImageUri"}},
            "ImageConfig": {"Command": [command]},
            "Architectures": ["arm64"],
            "MemorySize": memory,
            "Timeout": timeout,
            "Role": {"Fn::GetAtt": ["FunctionRole", "Arn"]},
            "LoggingConfig": {"LogGroup": {"Ref": f"{command.split('.')[1].title().replace('_', '')}Logs"}},
            "Environment": {"Variables": {
                "BUCKET": {"Ref": "Bucket"},
                "POSITION_STATS_URL": {"Ref": "PositionStatsUrl"},
                **(extra_env or {}),
            }},
            **extra,
        },
    }


def logs(name: str) -> dict:
    return {"Type": "AWS::Logs::LogGroup", "Properties": {
        "LogGroupName": {"Fn::Sub": f"/aws/lambda/${{AWS::StackName}}-{name}"}, "RetentionInDays": 30}}


def schedule(target: str, cron: str) -> dict:
    return {"Type": "AWS::Events::Rule", "Condition": HAS_IMAGE, "Properties": {
        "ScheduleExpression": cron,
        "State": {"Ref": "SchedulesState"},
        "Targets": [{"Id": target, "Arn": {"Fn::GetAtt": [target, "Arn"]}}],
    }}


def permission(target: str, rule: str) -> dict:
    return {"Type": "AWS::Lambda::Permission", "Condition": HAS_IMAGE, "Properties": {
        "Action": "lambda:InvokeFunction", "FunctionName": {"Ref": target}, "Principal": "events.amazonaws.com",
        "SourceArn": {"Fn::GetAtt": [rule, "Arn"]}}}


template = {
    "AWSTemplateFormatVersion": "2010-09-09",
    "Description": "USTC Dota 2 hall of fame: replay archive, parsing and heatmaps of league players' recent normal games",
    "Parameters": {
        "ImageUri": {"Type": "String", "Default": "",
                     "Description": "Lambda image (ECR URI with digest). Empty on the first deploy, which only creates the bucket and repository."},
        "SchedulesState": {"Type": "String", "Default": "DISABLED", "AllowedValues": ["ENABLED", "DISABLED"]},
        "MaxEnqueue": {"Type": "Number", "Default": 60, "Description": "Games the planner queues per hourly run"},
        "WorkerConcurrency": {"Type": "Number", "Default": 2, "MinValue": 2, "MaxValue": 10},
        "PositionStatsUrl": {"Type": "String",
                             "Default": "https://bcszsz.github.io/ustc-dota2-hall-of-fame/data/position-stats.json"},
        "SiteOrigin": {"Type": "String", "Default": "https://bcszsz.github.io"},
        "OpenDotaKeyParameter": {"Type": "String", "Default": "/ustc-dota2/opendota-api-key"},
        "StratzTokenParameter": {"Type": "String", "Default": "/ustc-dota2/stratz-token"},
        "FunctionPermissionsBoundary": {"Type": "String", "Default": "",
                                        "Description": "FunctionBoundaryArn from the ustc-dota2-heatmaps-deploy stack"},
    },
    "Conditions": {HAS_IMAGE: {"Fn::Not": [{"Fn::Equals": [{"Ref": "ImageUri"}, ""]}]},
                   "HasBoundary": {"Fn::Not": [{"Fn::Equals": [{"Ref": "FunctionPermissionsBoundary"}, ""]}]}},
    "Resources": {
        "Bucket": {"Type": "AWS::S3::Bucket", "DeletionPolicy": "Retain", "UpdateReplacePolicy": "Retain", "Properties": {
            # Only maps/ is public, through the bucket policy; ACLs stay blocked.
            "PublicAccessBlockConfiguration": {"BlockPublicAcls": True, "IgnorePublicAcls": True,
                                               "BlockPublicPolicy": False, "RestrictPublicBuckets": False},
            "OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
            "LifecycleConfiguration": {"Rules": [
                {"Id": "ExpireReplays", "Status": "Enabled", "Prefix": "replays/", "ExpirationInDays": 180},
                {"Id": "ExpireParsedGames", "Status": "Enabled", "Prefix": "parsed/", "ExpirationInDays": 1095},
                {"Id": "AbortUploads", "Status": "Enabled", "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1}},
            ]},
            "CorsConfiguration": {"CorsRules": [{
                "AllowedMethods": ["GET", "HEAD"], "AllowedHeaders": ["*"], "MaxAge": 3600,
                "AllowedOrigins": [{"Ref": "SiteOrigin"}, "http://localhost:8010", "http://127.0.0.1:8010"]}]},
        }},
        "BucketPolicy": {"Type": "AWS::S3::BucketPolicy", "Properties": {"Bucket": {"Ref": "Bucket"}, "PolicyDocument": {
            "Version": "2012-10-17",
            "Statement": [{"Sid": "PublicMaps", "Effect": "Allow", "Principal": "*", "Action": "s3:GetObject",
                           "Resource": {"Fn::Sub": "${Bucket.Arn}/maps/*"}}]}}},
        "Repository": {"Type": "AWS::ECR::Repository", "Properties": {
            "ImageScanningConfiguration": {"ScanOnPush": True},
            "LifecyclePolicy": {"LifecyclePolicyText": json.dumps({"rules": [{
                "rulePriority": 1, "description": "Keep the last five images",
                "selection": {"tagStatus": "any", "countType": "imageCountMoreThan", "countNumber": 5},
                "action": {"type": "expire"}}]})}}},
        "DeadLetters": {"Type": "AWS::SQS::Queue", "Properties": {"MessageRetentionPeriod": 1209600}},
        "Queue": {"Type": "AWS::SQS::Queue", "Properties": {
            "VisibilityTimeout": 900, "MessageRetentionPeriod": 345600,
            "RedrivePolicy": {"deadLetterTargetArn": {"Fn::GetAtt": ["DeadLetters", "Arn"]}, "maxReceiveCount": 3}}},
        "FunctionRole": {"Type": "AWS::IAM::Role", "Properties": {
            "PermissionsBoundary": {"Fn::If": ["HasBoundary", {"Ref": "FunctionPermissionsBoundary"}, {"Ref": "AWS::NoValue"}]},
            "AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [{
                "Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]},
            "ManagedPolicyArns": ["arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"],
            "Policies": [{"PolicyName": "heatmaps", "PolicyDocument": {"Version": "2012-10-17", "Statement": [
                {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], "Resource": BUCKET_OBJECTS},
                {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": ARN_BUCKET},
                {"Effect": "Allow", "Action": ["sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"],
                 "Resource": {"Fn::GetAtt": ["Queue", "Arn"]}},
                {"Effect": "Allow", "Action": "ssm:GetParameter", "Resource": [
                    {"Fn::Sub": "arn:aws:ssm:${AWS::Region}:${AWS::AccountId}:parameter${OpenDotaKeyParameter}"},
                    {"Fn::Sub": "arn:aws:ssm:${AWS::Region}:${AWS::AccountId}:parameter${StratzTokenParameter}"}]},
                {"Effect": "Allow", "Action": "kms:Decrypt", "Resource": "*",
                 "Condition": {"StringEquals": {"kms:ViaService": {"Fn::Sub": "ssm.${AWS::Region}.amazonaws.com"}}}},
            ]}}]}},
        "PlannerLogs": logs("planner"),
        "WorkerLogs": logs("worker"),
        "StratzJobLogs": logs("stratz"),
        "Planner": function("handlers.planner", 1024, 600, {
            "QUEUE_URL": {"Ref": "Queue"}, "MAX_ENQUEUE": {"Ref": "MaxEnqueue"}}),
        "Worker": function("handlers.worker", 3008, 600, {"OPENDOTA_KEY_PARAMETER": {"Ref": "OpenDotaKeyParameter"}},
                           EphemeralStorage={"Size": 2048}),
        "StratzJob": function("handlers.stratz_job", 1024, 900, {"STRATZ_TOKEN_PARAMETER": {"Ref": "StratzTokenParameter"}}),
        "WorkerQueue": {"Type": "AWS::Lambda::EventSourceMapping", "Condition": HAS_IMAGE, "Properties": {
            "EventSourceArn": {"Fn::GetAtt": ["Queue", "Arn"]}, "FunctionName": {"Ref": "Worker"}, "BatchSize": 1,
            "FunctionResponseTypes": ["ReportBatchItemFailures"],
            "ScalingConfig": {"MaximumConcurrency": {"Ref": "WorkerConcurrency"}}}},
        # Hourly, half an hour apart, so the STRATZ job never overlaps the planner's queue and the daily
        # GitHub deploy (01:00 UTC) keeps its own STRATZ IP slot.
        "PlannerSchedule": schedule("Planner", "cron(5 * * * ? *)"),
        "PlannerInvoke": permission("Planner", "PlannerSchedule"),
        "StratzSchedule": schedule("StratzJob", "cron(35 * * * ? *)"),
        "StratzInvoke": permission("StratzJob", "StratzSchedule"),
    },
    "Outputs": {
        "BucketName": {"Value": {"Ref": "Bucket"}},
        "MapsBaseUrl": {"Value": {"Fn::Sub": "https://${Bucket}.s3.${AWS::Region}.amazonaws.com/maps/"}},
        "RepositoryUri": {"Value": {"Fn::GetAtt": ["Repository", "RepositoryUri"]}},
        "QueueUrl": {"Value": {"Ref": "Queue"}},
        "DeadLetterQueueUrl": {"Value": {"Ref": "DeadLetters"}},
    },
}

print(json.dumps(template, indent=2, ensure_ascii=False))
