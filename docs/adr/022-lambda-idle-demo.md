# 022. Idle demo: Lambda and a stopped database, no load balancer

- Status: Accepted
- Date: 2026-12-01

## Context

The portfolio demo is not a product people use every day. ADR 008 avoided a NAT gateway, but the application load balancer still costs about $0.85 a day when every container is at zero. Fargate and a running `db.t4g.micro` add more. Sleeping the ECS services does not remove the load balancer. The demo also had to be started with `make aws-up` on a laptop.

## Decision

`api_runtime = lambda` (the default):

- The API is one container Lambda behind the existing CloudFront `/api/*` behavior. There is no load balancer. GitHub Actions updates the image. No laptop.
- RDS stays **stopped**. The first request calls `StartDBInstance` and returns HTTP 503 with `Retry-After: 60`. The page is the static site the whole time. Postgres is usable about 5–10 minutes later. A schedule stops it two hours after the last request, and also stops the automatic restart AWS performs after seven stopped days.
- The outbox worker is the same function, once a minute, and only while the database is up.
- Fargate schedules stay disabled in this mode.
- Lambda is **not** in the VPC. A VPC Lambda cannot reach Daraja or Secrets Manager without a NAT gateway or interface endpoints, and those cost more than the load balancer this ADR removes. Postgres is on the public subnets, TLS required, port 5432 open to the internet, password from Secrets Manager. The instance is stopped almost all day.

## Consequences

- Idle cost is disk, a secret, and CloudFront. A day someone actually clicks includes a few hours of `db.t4g.micro`.
- The first top-up after a quiet period waits for RDS. It does not fail silently into a credit.
- Port 5432 is reachable from the internet while the database is up. The mitigation is a long password, TLS, and stopping the instance. This is the wrong shape for a real wallet.
- Switching an existing private RDS onto public subnets replaces the instance. Take the snapshot Terraform already keeps.

## Alternatives considered

- **Scale ECS to zero and keep the load balancer.** Still about $1 a day.
- **Lambda inside the VPC plus interface endpoints.** About $7 a month per endpoint per AZ, more than the idle target.
- **Aurora Serverless.** The minimum capacity is not cheap enough for an idle portfolio demo.
