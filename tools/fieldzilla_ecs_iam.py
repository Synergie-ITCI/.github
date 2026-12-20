"""Render reviewed, component-scoped OIDC IAM documents; never applies them.

The central SHA is the protected release workflow commit used by the caller.
Activating a role or changing its trust remains a separate approved AWS action.
"""

import argparse
import json
import re

from fieldzilla_migration import ENVIRONMENTS
from release_ecs import ACCOUNT, COMPANIONS, COMPONENTS, REGION


OIDC = f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com"
APP_REPO_SUBJECT = "repo:Synergie-ITCI@209829096/programme-management-platform@1315697868"
CLUSTER = {"staging": "fieldzilla", "production": "fieldzilla-production"}
EXECUTION_ROLES = {
    ("fieldzilla-admin", "staging"): ["SynergieFieldzillaStagingEcsExecution"],
    ("fieldzilla-admin", "production"): ["SynergieFieldzillaProductionAdminExecution"],
    ("fieldzilla-api", "staging"): ["SynergieFieldzillaStagingEcsExecution", "SynergieFieldzillaStagingTask"],
    ("fieldzilla-api", "production"): ["SynergieFieldzillaProductionTaskExecution",
                                      "SynergieFieldzillaProductionApplication"],
}


def documents(application, environment, central_sha, staging_sha=None):
    if application not in COMPONENTS or environment not in CLUSTER:
        raise ValueError("unknown FieldZilla release component or environment")
    if not re.fullmatch(r"[0-9a-f]{40}", central_sha):
        raise ValueError("central workflow must be pinned to an exact SHA")
    if staging_sha is not None and (environment != "staging" or not re.fullmatch(r"[0-9a-f]{40}", staging_sha)):
        raise ValueError("the staging-only workflow is pinned to an exact SHA and trusted by staging only")
    workflows = f"Synergie-ITCI/.github/.github/workflows/synergie-release.yml@{central_sha}"
    if staging_sha:
        workflows = [workflows, f"Synergie-ITCI/.github/.github/workflows/synergie-staging.yml@{staging_sha}"]
    component = COMPONENTS[application]["service"]
    cluster = CLUSTER[environment]
    service = component if environment == "staging" else f"fieldzilla-production-{component}"
    family = f"fieldzilla-{environment}-{component}"
    source_repo = f"arn:aws:ecr:{REGION}:{ACCOUNT}:repository/synergie/fieldzilla/staging/{component}"
    live_repo = f"arn:aws:ecr:{REGION}:{ACCOUNT}:repository/synergie/fieldzilla/production/{component}"
    cluster_arn = f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/{cluster}"
    family_arn = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{family}:*"
    service_arn = f"arn:aws:ecs:{REGION}:{ACCOUNT}:service/{cluster}/{service}"
    trust = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Federated": OIDC},
        "Action": "sts:AssumeRoleWithWebIdentity",
        "Condition": {"StringEquals": {
            "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
            "token.actions.githubusercontent.com:sub":
                f"{APP_REPO_SUBJECT}:environment:{application}-{environment}",
            "token.actions.githubusercontent.com:job_workflow_ref": workflows,
        }}
    }]}
    statements = [
        {"Sid": "ReadExactEcrComponent", "Effect": "Allow",
         "Action": ["ecr:DescribeRepositories", "ecr:DescribeImages"],
         "Resource": [source_repo] if environment == "staging" else sorted({source_repo, live_repo})},
        {"Sid": "ReadExactEcsCluster", "Effect": "Allow",
         "Action": ["ecs:DescribeServices", "ecs:ListTasks", "ecs:DescribeTasks"],
         "Resource": "*", "Condition": {"ArnEquals": {"ecs:cluster": cluster_arn}}},
        {"Sid": "ReadTaskDefinitionInRegion", "Effect": "Allow",
         "Action": "ecs:DescribeTaskDefinition", "Resource": "*",
         "Condition": {"StringEquals": {"aws:RequestedRegion": REGION}}},
        {"Sid": "RegisterTaggedComponentTask", "Effect": "Allow",
         "Action": "ecs:RegisterTaskDefinition", "Resource": family_arn,
         "Condition": {"StringEquals": {"aws:RequestTag/environment": environment,
                                         "aws:RequestTag/application": application},
                       "StringEqualsIfExists": {"ecs:privileged": "false"}}},
        {"Sid": "TagOnlyOnRegistration", "Effect": "Allow",
         "Action": "ecs:TagResource", "Resource": family_arn,
         "Condition": {"StringEquals": {"ecs:CreateAction": "RegisterTaskDefinition"}}},
        {"Sid": "UpdateOnlyRegisteredComponent", "Effect": "Allow",
         "Action": "ecs:UpdateService", "Resource": service_arn,
         "Condition": {"ArnEquals": {"ecs:cluster": cluster_arn},
                       "ArnLikeIfExists": {"ecs:task-definition": family_arn}}},
        {"Sid": "PassOnlyExistingComponentRoles", "Effect": "Allow",
         "Action": "iam:PassRole",
         "Resource": [f"arn:aws:iam::{ACCOUNT}:role/{role}"
                      for role in EXECUTION_ROLES[(application, environment)]],
         "Condition": {"StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}}},
        {"Sid": "ReadAlbHealthInRegion", "Effect": "Allow",
         "Action": "elasticloadbalancing:DescribeTargetHealth", "Resource": "*",
         "Condition": {"StringEquals": {"aws:RequestedRegion": REGION}}},
    ]
    if environment == "staging":
        statements += [
            {"Sid": "AuthenticateEcrPublisher", "Effect": "Allow",
             "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
            {"Sid": "PublishOnlyStagingComponent", "Effect": "Allow",
             "Action": ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage",
                        "ecr:CompleteLayerUpload", "ecr:InitiateLayerUpload",
                        "ecr:PutImage", "ecr:UploadLayerPart"], "Resource": source_repo},
        ]
    companion = COMPANIONS.get((environment, application))
    if companion:  # same image and roles, its own service and family
        companion_family = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{companion['family']}:*"
        statements += [
            {"Sid": "RegisterTaggedCompanionTask", "Effect": "Allow",
             "Action": "ecs:RegisterTaskDefinition", "Resource": companion_family,
             "Condition": {"StringEquals": {"aws:RequestTag/environment": environment,
                                             "aws:RequestTag/application": application},
                           "StringEqualsIfExists": {"ecs:privileged": "false"}}},
            {"Sid": "TagCompanionTaskOnRegistration", "Effect": "Allow",
             "Action": "ecs:TagResource", "Resource": companion_family,
             "Condition": {"StringEquals": {"ecs:CreateAction": "RegisterTaskDefinition"}}},
            {"Sid": "UpdateOnlyRegisteredCompanion", "Effect": "Allow", "Action": "ecs:UpdateService",
             "Resource": f"arn:aws:ecs:{REGION}:{ACCOUNT}:service/{cluster}/{companion['service']}",
             "Condition": {"ArnEquals": {"ecs:cluster": cluster_arn},
                           "ArnLikeIfExists": {"ecs:task-definition": companion_family}}},
        ]
    if application == "fieldzilla-api":
        statements += _migration_statements(environment)
    return trust, {"Version": "2012-10-17", "Statement": statements}


def _migration_statements(environment):
    """Only the API owns a database: its one-off migration task and its environment's snapshot."""
    settings = ENVIRONMENTS[environment]
    cluster_arn = f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/{settings['cluster']}"
    family = f"arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{settings['family']}:*"
    roles = [settings["execution_role"]] + ([settings["task_role"]] if settings["task_role"] else [])
    statements = [
        {"Sid": "RegisterTaggedMigrationTask", "Effect": "Allow",
         "Action": "ecs:RegisterTaskDefinition", "Resource": family,
         "Condition": {"StringEquals": {"aws:RequestTag/environment": environment,
                                         "aws:RequestTag/application": "fieldzilla-api"},
                       "StringEqualsIfExists": {"ecs:privileged": "false"}}},
        {"Sid": "TagMigrationTaskOnRegistration", "Effect": "Allow",
         "Action": "ecs:TagResource", "Resource": family,
         "Condition": {"StringEquals": {"ecs:CreateAction": "RegisterTaskDefinition"}}},
        {"Sid": "RunOnlyTheMigrationTask", "Effect": "Allow",
         "Action": "ecs:RunTask", "Resource": family,
         "Condition": {"ArnEquals": {"ecs:cluster": cluster_arn}}},
        {"Sid": "PassOnlyMigrationRoles", "Effect": "Allow", "Action": "iam:PassRole",
         "Resource": [f"arn:aws:iam::{ACCOUNT}:role/{role}" for role in roles],
         "Condition": {"StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}}},
        {"Sid": "ReadMigrationResultLines", "Effect": "Allow", "Action": "logs:GetLogEvents",
         "Resource": f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:{settings['log_group']}:log-stream:release-*"},
    ]
    database = f"arn:aws:rds:{REGION}:{ACCOUNT}:db:{settings['database']}"
    snapshot = f"arn:aws:rds:{REGION}:{ACCOUNT}:snapshot:{settings['snapshot_prefix']}*"
    name = environment.title()
    statements += [
        {"Sid": f"Snapshot{name}BeforeMigration", "Effect": "Allow",
         "Action": "rds:CreateDBSnapshot", "Resource": [database, snapshot]},
        # The instance copies its tags to snapshots, which needs this on the new snapshot only.
        {"Sid": "CopyInstanceTagsToReleaseSnapshot", "Effect": "Allow",
         "Action": "rds:AddTagsToResource", "Resource": snapshot},
        {"Sid": f"Verify{name}RecoveryPoint", "Effect": "Allow",
         "Action": ["rds:DescribeDBInstances", "rds:DescribeDBSnapshots"],
         "Resource": [database, snapshot]},
    ]
    if environment == "staging":
        # Read only: the rehearsal starts from what production runs.
        production = f"arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/fieldzilla-production"
        statements += [
            {"Sid": "ReadProductionApiSourceService", "Effect": "Allow",
             "Action": "ecs:DescribeServices", "Resource": "*",
             "Condition": {"ArnEquals": {"ecs:cluster": production}}},
            {"Sid": "ReadProductionApiSourceImage", "Effect": "Allow", "Action": "ecr:DescribeImages",
             "Resource": f"arn:aws:ecr:{REGION}:{ACCOUNT}:repository/synergie/fieldzilla/production/api"},
        ]
    return statements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("application", choices=sorted(COMPONENTS))
    parser.add_argument("environment", choices=sorted(CLUSTER))
    parser.add_argument("central_sha")
    parser.add_argument("--staging-sha", help="commit of synergie-staging.yml, for a staging role")
    args = parser.parse_args()
    trust, policy = documents(args.application, args.environment, args.central_sha, args.staging_sha)
    print(json.dumps({"trust": trust, "policy": policy}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
