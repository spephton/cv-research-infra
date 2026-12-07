"""The research platform's control plane on AWS.

One Fargate task runs two containers: our API, and SkyPilot's API server, which
only the API can reach (it listens inside the task and no port is opened for it).
State lives in RDS Postgres and S3, so the containers are disposable.

    people, agents, GPU nodes --https--> CloudFront --> load balancer --> API --> SkyPilot

CloudFront is there for HTTPS without needing a domain name. Sign-in is checked
by the API itself (Cognito tokens, access tokens, run tokens), so the same check
covers browsers, the command-line tool and collectors.

GPUs are not rented here: SkyPilot rents them from RunPod and Vast.ai.
"""

import json

import pulumi
import pulumi_aws as aws
import pulumi_docker_build as docker_build
import pulumi_random as random

config = pulumi.Config()
NAME = "cvr"
REPO_ROOT = ".."
# The release being deployed: the git commit, set by cvr-infra.sh. It names the
# images and is what /healthz reports.
RELEASE = config.require("release")

# ---- guard: only ever touch the intended account, as the intended user ----------
# cvr-infra.sh checks this too, and aws:allowedAccountIds makes the provider itself refuse.
expected_account = config.require("accountId")
expected_user = config.require("iamUser")
caller = aws.get_caller_identity()
if caller.account_id != expected_account or not caller.arn.endswith(f":user/{expected_user}"):
    raise RuntimeError("signed-in AWS identity is not the account and user this stack is for")
region = aws.get_region().region
tags = {"project": NAME}

# ---- network: two public subnets, no NAT gateway (it would cost more than the rest) --
vpc = aws.ec2.Vpc(
    NAME, cidr_block="10.42.0.0/16", enable_dns_hostnames=True, tags={**tags, "Name": NAME}
)
gateway = aws.ec2.InternetGateway(NAME, vpc_id=vpc.id, tags=tags)
routes = aws.ec2.RouteTable(
    NAME,
    vpc_id=vpc.id,
    routes=[{"cidr_block": "0.0.0.0/0", "gateway_id": gateway.id}],
    tags=tags,
)
zones = aws.get_availability_zones(state="available").names[:2]
subnets = []
for index, zone in enumerate(zones):
    subnet = aws.ec2.Subnet(
        f"{NAME}-{index}",
        vpc_id=vpc.id,
        cidr_block=f"10.42.{index}.0/24",
        availability_zone=zone,
        map_public_ip_on_launch=True,
        tags={**tags, "Name": f"{NAME}-{index}"},
    )
    aws.ec2.RouteTableAssociation(f"{NAME}-{index}", subnet_id=subnet.id, route_table_id=routes.id)
    subnets.append(subnet)
subnet_ids = [s.id for s in subnets]

# The load balancer only accepts traffic that came through CloudFront.
cloudfront_ranges = aws.ec2.get_managed_prefix_list(
    name="com.amazonaws.global.cloudfront.origin-facing"
)
lb_sg = aws.ec2.SecurityGroup(
    f"{NAME}-lb",
    vpc_id=vpc.id,
    description="Load balancer: HTTP from CloudFront only",
    ingress=[
        {
            "protocol": "tcp",
            "from_port": 80,
            "to_port": 80,
            "prefix_list_ids": [cloudfront_ranges.id],
        }
    ],
    egress=[{"protocol": "-1", "from_port": 0, "to_port": 0, "cidr_blocks": ["0.0.0.0/0"]}],
    tags=tags,
)
task_sg = aws.ec2.SecurityGroup(
    f"{NAME}-task",
    vpc_id=vpc.id,
    description="API task: port 8000 from the load balancer only",
    ingress=[
        {"protocol": "tcp", "from_port": 8000, "to_port": 8000, "security_groups": [lb_sg.id]}
    ],
    egress=[{"protocol": "-1", "from_port": 0, "to_port": 0, "cidr_blocks": ["0.0.0.0/0"]}],
    tags=tags,
)
db_sg = aws.ec2.SecurityGroup(
    f"{NAME}-db",
    vpc_id=vpc.id,
    description="Postgres: from the API task only",
    ingress=[
        {"protocol": "tcp", "from_port": 5432, "to_port": 5432, "security_groups": [task_sg.id]}
    ],
    tags=tags,
)

# ---- state: Postgres and the artifact bucket ---------------------------------------
db_password = random.RandomPassword(f"{NAME}-db", length=32, special=False)
db_subnets = aws.rds.SubnetGroup(NAME, subnet_ids=subnet_ids, tags=tags)
db = aws.rds.Instance(
    NAME,
    engine="postgres",
    engine_version="17",
    instance_class="db.t4g.micro",
    allocated_storage=20,
    storage_type="gp3",
    storage_encrypted=True,
    db_name=NAME,
    username=NAME,
    password=db_password.result,
    db_subnet_group_name=db_subnets.name,
    vpc_security_group_ids=[db_sg.id],
    publicly_accessible=False,
    backup_retention_period=7,
    # Destroying the stack deletes job records. Fine while there are none worth
    # keeping; turn on a final snapshot before that changes.
    skip_final_snapshot=True,
    apply_immediately=True,
    tags=tags,
)

# Run artifacts outlive the stack: `pulumi destroy` leaves this bucket in place.
artifacts = aws.s3.Bucket(
    f"{NAME}-artifacts", tags=tags, opts=pulumi.ResourceOptions(retain_on_delete=True)
)
aws.s3.BucketPublicAccessBlock(
    f"{NAME}-artifacts",
    bucket=artifacts.id,
    block_public_acls=True,
    block_public_policy=True,
    ignore_public_acls=True,
    restrict_public_buckets=True,
)


def secret_param(name: str, value: pulumi.Input[str], **kwargs) -> aws.ssm.Parameter:
    return aws.ssm.Parameter(
        f"{NAME}-{name}",
        name=f"/{NAME}/{name}",
        type="SecureString",
        value=value,
        tags=tags,
        **kwargs,
    )


db_host = pulumi.Output.all(db.address, db.port, db_password.result)
api_db_url = secret_param(
    "database-url",
    db_host.apply(lambda a: f"postgresql+psycopg://{NAME}:{a[2]}@{a[0]}:{a[1]}/{NAME}"),
)
# SkyPilot keeps its own tables in the same database; ours are prefixed cvr_.
sky_db_url = secret_param(
    "skypilot-db-uri",
    db_host.apply(lambda a: f"postgresql://{NAME}:{a[2]}@{a[0]}:{a[1]}/{NAME}"),
)
# Provider keys are set by a person, outside Pulumi, so they never enter its state:
#   aws ssm put-parameter --overwrite --type SecureString --name /cvr/runpod-api-key --value ...
provider_keys = {
    key: secret_param(
        f"{key}-api-key", "unset", opts=pulumi.ResourceOptions(ignore_changes=["value"])
    )
    for key in ("runpod", "vast")
}

# ---- sign-in: Cognito, with no self sign-up ----------------------------------------
users = aws.cognito.UserPool(
    NAME,
    admin_create_user_config={"allow_admin_create_user_only": True},
    password_policy={"minimum_length": 14, "temporary_password_validity_days": 7},
    tags=tags,
)
domain_suffix = random.RandomId(f"{NAME}-signin", byte_length=4)
signin_domain = aws.cognito.UserPoolDomain(
    NAME,
    domain=domain_suffix.hex.apply(lambda suffix: f"{NAME}-{suffix}"),
    user_pool_id=users.id,
)
signin_url = signin_domain.domain.apply(lambda d: f"https://{d}.auth.{region}.amazoncognito.com")

# ---- images ------------------------------------------------------------------------
registry_auth = aws.ecr.get_authorization_token_output()


def image(name: str, context: str, dockerfile: str) -> docker_build.Image:
    repo = aws.ecr.Repository(f"{NAME}-{name}", force_delete=True, tags=tags)
    aws.ecr.LifecyclePolicy(
        f"{NAME}-{name}",
        repository=repo.name,
        policy=json.dumps(
            {
                "rules": [
                    {
                        "rulePriority": 1,
                        "description": "keep the last 20 images, to roll back to",
                        "selection": {
                            "tagStatus": "any",
                            "countType": "imageCountMoreThan",
                            "countNumber": 20,
                        },
                        "action": {"type": "expire"},
                    }
                ]
            }
        ),
    )
    return docker_build.Image(
        f"{NAME}-{name}",
        context={"location": context},
        dockerfile={"location": dockerfile},
        platforms=[docker_build.Platform.LINUX_ARM64],
        # One tag per release, so an older release's image can still be named.
        tags=[repo.repository_url.apply(lambda url: f"{url}:{RELEASE}")],
        push=True,
        registries=[
            {
                "address": repo.repository_url,
                "username": registry_auth.user_name,
                "password": registry_auth.password,
            }
        ],
    )


api_image = image("api", REPO_ROOT, f"{REPO_ROOT}/api/Dockerfile")
sky_image = image("skypilot", f"{REPO_ROOT}/skypilot", f"{REPO_ROOT}/skypilot/Dockerfile")

# ---- front door: load balancer behind CloudFront ------------------------------------
lb = aws.lb.LoadBalancer(
    NAME,
    load_balancer_type="application",
    security_groups=[lb_sg.id],
    subnets=subnet_ids,
    tags=tags,
)
targets = aws.lb.TargetGroup(
    NAME,
    port=8000,
    protocol="HTTP",
    target_type="ip",
    vpc_id=vpc.id,
    deregistration_delay=15,
    health_check={"path": "/healthz", "interval": 15, "healthy_threshold": 2},
    tags=tags,
)
listener = aws.lb.Listener(
    NAME,
    load_balancer_arn=lb.arn,
    port=80,
    protocol="HTTP",
    default_actions=[{"type": "forward", "target_group_arn": targets.arn}],
)
# AWS-managed policies: never cache, and pass every header (including Authorization) through.
CACHING_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
ALL_VIEWER = "216adef6-5c7f-47e4-b989-5492eafa07d3"
cdn = aws.cloudfront.Distribution(
    NAME,
    enabled=True,
    comment="cvr research platform",
    price_class="PriceClass_All",
    origins=[
        {
            "origin_id": "api",
            "domain_name": lb.dns_name,
            "custom_origin_config": {
                "http_port": 80,
                "https_port": 443,
                "origin_protocol_policy": "http-only",
                "origin_ssl_protocols": ["TLSv1.2"],
                "origin_read_timeout": 60,
            },
        }
    ],
    default_cache_behavior={
        "target_origin_id": "api",
        "viewer_protocol_policy": "redirect-to-https",
        "allowed_methods": ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
        "cached_methods": ["GET", "HEAD"],
        "cache_policy_id": CACHING_DISABLED,
        "origin_request_policy_id": ALL_VIEWER,
        "compress": True,
    },
    restrictions={"geo_restriction": {"restriction_type": "none"}},
    viewer_certificate={"cloudfront_default_certificate": True},
    tags=tags,
)
public_url = cdn.domain_name.apply(lambda d: f"https://{d}")

signin_client = aws.cognito.UserPoolClient(
    NAME,
    user_pool_id=users.id,
    generate_secret=False,  # a public client: the browser and the CLI use PKCE instead
    allowed_oauth_flows_user_pool_client=True,
    allowed_oauth_flows=["code"],
    allowed_oauth_scopes=["openid"],
    supported_identity_providers=["COGNITO"],
    callback_urls=[public_url.apply(lambda u: f"{u}/"), "http://localhost:8976/callback"],
    # ADMIN_USER_PASSWORD lets someone holding AWS credentials get a token for smoke tests.
    explicit_auth_flows=[
        "ALLOW_USER_SRP_AUTH",
        "ALLOW_REFRESH_TOKEN_AUTH",
        "ALLOW_ADMIN_USER_PASSWORD_AUTH",
    ],
    prevent_user_existence_errors="ENABLED",
)

# ---- the task ------------------------------------------------------------------------
logs = aws.cloudwatch.LogGroup(NAME, name=f"/{NAME}", retention_in_days=14, tags=tags)
assume_ecs = json.dumps(
    {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "ecs-tasks.amazonaws.com"},
                "Action": "sts:AssumeRole",
            }
        ],
    }
)
secret_arns = [api_db_url.arn, sky_db_url.arn, *[p.arn for p in provider_keys.values()]]
execution_role = aws.iam.Role(f"{NAME}-execution", assume_role_policy=assume_ecs, tags=tags)
aws.iam.RolePolicyAttachment(
    f"{NAME}-execution",
    role=execution_role.name,
    policy_arn="arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy",
)
aws.iam.RolePolicy(
    f"{NAME}-execution-secrets",
    role=execution_role.id,
    policy=pulumi.Output.all(*secret_arns).apply(
        lambda arns: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {"Effect": "Allow", "Action": "ssm:GetParameters", "Resource": list(arns)}
                ],
            }
        )
    ),
)
task_role = aws.iam.Role(f"{NAME}-task", assume_role_policy=assume_ecs, tags=tags)
aws.iam.RolePolicy(
    f"{NAME}-task-artifacts",
    role=task_role.id,
    policy=artifacts.arn.apply(
        lambda arn: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": ["s3:GetObject", "s3:PutObject"],
                        "Resource": f"{arn}/runs/*",
                    },
                    {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": arn},
                ],
            }
        )
    ),
)


def log_config(stream: str) -> dict:
    return {
        "logDriver": "awslogs",
        "options": {
            "awslogs-group": f"/{NAME}",
            "awslogs-region": region,
            "awslogs-stream-prefix": stream,
        },
    }


def containers(args: dict) -> str:
    env = {
        "CVR_PUBLIC_URL": args["public_url"],
        "CVR_ORCHESTRATOR": "sky",
        "CVR_ALLOWED_INFRA": "runpod,vast",
        "CVR_ARTIFACT_BUCKET": args["bucket"],
        "CVR_COGNITO_REGION": region,
        "CVR_COGNITO_USER_POOL_ID": args["pool"],
        "CVR_COGNITO_CLIENT_ID": args["client"],
        "CVR_COGNITO_DOMAIN": args["signin_url"],
        "CVR_VERSION": RELEASE,
        "SKYPILOT_API_SERVER_ENDPOINT": "http://127.0.0.1:46580",
        # SkyPilot keeps each user's cluster SSH key in its database under this ID.
        # Left unset it is made up afresh in every new task, so it is pinned here.
        "SKYPILOT_USER_ID": args["sky_user"],
        "AWS_DEFAULT_REGION": region,
    }
    return json.dumps(
        [
            {
                "name": "skypilot",
                "image": args["sky_image"],
                "essential": True,
                "secrets": [
                    {"name": "SKYPILOT_DB_CONNECTION_URI", "valueFrom": args["sky_db"]},
                    {"name": "RUNPOD_API_KEY", "valueFrom": args["runpod"]},
                    {"name": "VAST_API_KEY", "valueFrom": args["vast"]},
                ],
                "healthCheck": {
                    "command": ["CMD-SHELL", "curl -fsS http://127.0.0.1:46580/api/health"],
                    "interval": 15,
                    "retries": 5,
                    "startPeriod": 180,
                },
                "mountPoints": [{"sourceVolume": "sky-state", "containerPath": "/root/.sky"}],
                "logConfiguration": log_config("skypilot"),
            },
            {
                # Applies database migrations, then exits. The API starts only if
                # this succeeds, so a failed migration fails the release.
                "name": "migrate",
                "image": args["api_image"],
                "essential": False,
                "command": ["cvr-api-migrate", "upgrade"],
                "secrets": [{"name": "CVR_DATABASE_URL", "valueFrom": args["api_db"]}],
                "logConfiguration": log_config("migrate"),
            },
            {
                "name": "api",
                "image": args["api_image"],
                "essential": True,
                "portMappings": [{"containerPort": 8000, "protocol": "tcp"}],
                "environment": [{"name": k, "value": v} for k, v in env.items()],
                "secrets": [{"name": "CVR_DATABASE_URL", "valueFrom": args["api_db"]}],
                "dependsOn": [
                    {"containerName": "migrate", "condition": "SUCCESS"},
                    {"containerName": "skypilot", "condition": "HEALTHY"},
                ],
                "logConfiguration": log_config("api"),
            },
        ]
    )


# ---- SkyPilot's working files -------------------------------------------------------
# SkyPilot's records are in Postgres. What it keeps on disk (generated cluster and
# SSH configuration, caches, logs) lives here, so it survives a new task.
sky_state_sg = aws.ec2.SecurityGroup(
    f"{NAME}-sky-state",
    vpc_id=vpc.id,
    description="SkyPilot state filesystem: NFS from the API task only",
    ingress=[
        {"protocol": "tcp", "from_port": 2049, "to_port": 2049, "security_groups": [task_sg.id]}
    ],
    tags=tags,
)
sky_state = aws.efs.FileSystem(f"{NAME}-sky-state", encrypted=True, tags={**tags, "Name": NAME})
sky_state_targets = [
    aws.efs.MountTarget(
        f"{NAME}-sky-state-{index}",
        file_system_id=sky_state.id,
        subnet_id=subnet_id,
        security_groups=[sky_state_sg.id],
    )
    for index, subnet_id in enumerate(subnet_ids)
]
# The SkyPilot container runs as root, and the access point confines it to one directory.
sky_state_access = aws.efs.AccessPoint(
    f"{NAME}-sky-state",
    file_system_id=sky_state.id,
    posix_user={"uid": 0, "gid": 0},
    root_directory={
        "path": "/skypilot",
        "creation_info": {"owner_uid": 0, "owner_gid": 0, "permissions": "700"},
    },
    tags=tags,
)
aws.iam.RolePolicy(
    f"{NAME}-task-sky-state",
    role=task_role.id,
    policy=pulumi.Output.all(fs=sky_state.arn, ap=sky_state_access.arn).apply(
        lambda a: json.dumps(
            {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Action": [
                            "elasticfilesystem:ClientMount",
                            "elasticfilesystem:ClientWrite",
                            "elasticfilesystem:ClientRootAccess",
                        ],
                        "Resource": a["fs"],
                        "Condition": {
                            "StringEquals": {"elasticfilesystem:AccessPointArn": a["ap"]}
                        },
                    }
                ],
            }
        )
    ),
)

sky_user = random.RandomId(f"{NAME}-sky-user", byte_length=4)

task = aws.ecs.TaskDefinition(
    NAME,
    family=NAME,
    requires_compatibilities=["FARGATE"],
    network_mode="awsvpc",
    cpu="1024",
    memory="4096",
    runtime_platform={"cpu_architecture": "ARM64", "operating_system_family": "LINUX"},
    execution_role_arn=execution_role.arn,
    task_role_arn=task_role.arn,
    container_definitions=pulumi.Output.all(
        public_url=public_url,
        bucket=artifacts.bucket,
        pool=users.id,
        client=signin_client.id,
        signin_url=signin_url,
        sky_image=sky_image.ref,
        api_image=api_image.ref,
        sky_db=sky_db_url.arn,
        api_db=api_db_url.arn,
        runpod=provider_keys["runpod"].arn,
        vast=provider_keys["vast"].arn,
        sky_user=sky_user.hex,
    ).apply(containers),
    # Earlier revisions stay registered, so `cvr-infra.sh rollback` can point the
    # service back at one without rebuilding anything.
    volumes=[
        {
            "name": "sky-state",
            "efs_volume_configuration": {
                "file_system_id": sky_state.id,
                "transit_encryption": "ENABLED",
                "authorization_config": {"access_point_id": sky_state_access.id, "iam": "ENABLED"},
            },
        }
    ],
    skip_destroy=True,
    tags={**tags, "release": RELEASE},
    opts=pulumi.ResourceOptions(depends_on=[logs]),
)
cluster = aws.ecs.Cluster(NAME, tags=tags)
service = aws.ecs.Service(
    NAME,
    cluster=cluster.arn,
    task_definition=task.arn,
    desired_count=1,
    launch_type="FARGATE",
    # Never two at once: the reconciler inside the API must be the only one running.
    deployment_minimum_healthy_percent=0,
    deployment_maximum_percent=100,
    # A release whose tasks keep failing is abandoned and the previous one restored.
    deployment_circuit_breaker={"enable": True, "rollback": True},
    # `pulumi up` waits for the new task to be serving, and fails if it never is.
    wait_for_steady_state=True,
    health_check_grace_period_seconds=300,
    network_configuration={
        "subnets": subnet_ids,
        "security_groups": [task_sg.id],
        "assign_public_ip": True,
    },
    load_balancers=[
        {"target_group_arn": targets.arn, "container_name": "api", "container_port": 8000}
    ],
    tags=tags,
    opts=pulumi.ResourceOptions(depends_on=[listener, db, *sky_state_targets]),
)

pulumi.export("url", public_url)
pulumi.export("signin_url", signin_url)
pulumi.export("user_pool_id", users.id)
pulumi.export("user_pool_client_id", signin_client.id)
pulumi.export("artifact_bucket", artifacts.bucket)
pulumi.export("ecs_cluster", cluster.name)
pulumi.export("ecs_service", service.name)
pulumi.export("log_group", logs.name)
pulumi.export("release", RELEASE)
pulumi.export("task_family", task.family)
