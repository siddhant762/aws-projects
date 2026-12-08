# Project 2: Highly Available 3-Tier Web App (ALB + Auto Scaling + RDS)

A self-healing web application on AWS: an internet-facing **Application Load Balancer** spreads traffic across an **Auto Scaling group** of web servers in **private subnets across two AZs**, which talk to a private **RDS MySQL** database. Built and chaos-tested hands-on while studying for **AWS Solutions Architect Associate (SAA-C03)**.

## Architecture

```mermaid
flowchart TB
    User((Internet user)) -->|HTTP 80| ALB

    subgraph VPC["proj1-vpc 10.0.0.0/16 (ap-southeast-2)"]
        subgraph PUB["Public subnets (2a, 2b)"]
            ALB[Application Load Balancer<br/>proj2-alb-sg: 80 from 0.0.0.0/0]
        end
        subgraph PRIV["Private subnets (2a, 2b)"]
            ASG[Auto Scaling group 2-4 x t3.micro<br/>Apache + PHP<br/>proj2-app-sg: 80 from ALB SG]
            RDS[(RDS MySQL 8.4<br/>proj2-db-sg: 3306 from app SG)]
        end
        S3EP[S3 Gateway endpoint]
    end

    ALB -->|health check /health.html| ASG
    ASG -->|3306| RDS
    ASG -->|dnf packages| S3EP --> S3[(Amazon S3<br/>Amazon Linux repos)]
```

## What I built

| Component | Details | Why |
|---|---|---|
| Security group chain | `alb-sg` (80 from anywhere), `app-sg` (80 from alb-sg only), `db-sg` (3306 from app-sg only) | Each tier only accepts traffic from the tier in front of it, referenced by SG ID instead of IPs |
| DB subnet group | Private subnets in 2a and 2b | RDS always needs 2 AZs available for failover/recovery |
| RDS MySQL | `db.t4g.micro`, private (no public access), single-AZ (Free plan) | Managed database: AWS handles patching, backups, and the endpoint DNS |
| S3 Gateway endpoint | Route to S3 prefix list in the private route table | Private servers download packages from S3 **for free**, with no NAT gateway |
| Launch template | Amazon Linux 2023, t3.micro, no key pair, user-data boot script | The "golden config" Auto Scaling clones every server from |
| Target group | HTTP 80, health check `/health.html`, 2 checks x 10 s | Lightweight health page so a DB outage doesn't pull every web server |
| Application Load Balancer | Internet-facing, public subnets in 2 AZs | Single stable DNS name in front of servers that come and go |
| Auto Scaling group | Desired 2, min 2, max 4, private subnets in 2 AZs, ELB health checks, CPU target tracking 50% | Self-healing and elastic web tier |

### Database: RDS MySQL (private, single-AZ)

![RDS proj2-db](05-rds-db.png)

### S3 Gateway endpoint

Lets the private web servers reach the Amazon Linux package repos in S3 without a NAT gateway or internet access.

![S3 Gateway endpoint](06-s3-gateway-endpoint.png)

## Experiments

### 1. Load balancing across AZs
Refreshing the ALB DNS name alternated between instances in **ap-southeast-2a** and **ap-southeast-2b**, each showing "Connected to RDS".

![App page](08-app-page.png)
![App page AZ b](08b-app-page-az-b.png)
![Healthy instances](07-asg-instances-healthy.png)

### 2. Chaos test: kill a server
I terminated one instance. The site stayed up on the remaining server, the ALB **drained** the dead target, and the ASG launched a replacement **about one second** after detecting it. Within minutes the target group was back to 2 healthy targets.

![ASG self-healing](09-asg-self-healing.png)
![Target group back to 2 healthy targets](09b-targets-recovered.png)

### 3. Chaos test: database outage
Rebooting RDS returned **HTTP 500**. Root cause: PHP 8.1+ `mysqli` throws exceptions by default, so the `@` suppression didn't catch the failed connection. The web tier stayed **healthy** throughout because the health check doesn't touch the DB.

![DB outage 500](10-db-outage-500.png)

A few seconds later, once the DB finished rebooting, the app recovered by itself and showed "Connected to RDS" again:

![DB recovered](11-db-recovered.png)

### 4. Fixing it with a rolling deployment
I added `mysqli_report(MYSQLI_REPORT_OFF);` in **launch template version 2**, set it as default, and ran an **instance refresh** (min healthy 50%). Servers were replaced one at a time with zero downtime. Rebooting the DB again showed a graceful `DB connection failed: Connection refused` message.

![Instance refresh](12-instance-refresh.png)
![DB outage handled](13-db-outage-handled.png)

> "Connection refused" (TCP RST) means the packet reached the host but nothing was listening on 3306. A security group or NACL block would show a **timeout** instead.

## Exam takeaways (SAA-C03)

- **RDS Multi-AZ** is for high availability (synchronous standby, same endpoint, automatic failover). **Read replicas** are for read scaling (asynchronous, readable).
- **Gateway endpoints** (free) exist only for **S3 and DynamoDB**. **Interface endpoints** (PrivateLink, paid) cover most other services and are reachable from on-prem.
- The **ALB has no static IP**; use its DNS name. Need a static IP? Use an **NLB** or Global Accelerator.
- Turn on **ELB health checks** in the ASG so instances that are running but broken get replaced, not just stopped VMs.
- **Connection draining / deregistration delay** lets in-flight requests finish before a target is removed.
- Changing a launch template only affects **new** instances. Use an **instance refresh** to roll it out (immutable infrastructure).
- 5xx sources: **500** app error, **502** bad response from target, **503** no healthy targets, **504** target timeout.
- Don't put secrets in user data (visible to anyone with EC2 read access). Use **Secrets Manager** with the instance's IAM role.

## Lessons learned

- My account is on the AWS **Free plan**, which blocks Multi-AZ RDS, so I used single-AZ and tested the outage behaviour instead.
- Using an S3 Gateway endpoint instead of a NAT gateway saved roughly $1.50 a day and still let private servers install packages.
- Keep health checks lightweight and independent of downstream dependencies to avoid cascading failures.

## Cost hygiene

Everything was torn down after testing: ASG (and instances), ALB, target group, RDS, launch template, S3 endpoint, DB subnet group, and security groups. The VPC is kept (free) for the next project.

## User data (password redacted)

```bash
#!/bin/bash
dnf install -y httpd php php-mysqlnd
TOKEN=$(curl -s -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 300")
IID=$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/instance-id)
AZ=$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/placement/availability-zone)
cat > /var/www/html/index.php <<EOF
<?php
mysqli_report(MYSQLI_REPORT_OFF);
\$db = mysqli_init();
\$ok = @mysqli_real_connect(\$db, "<RDS-ENDPOINT>", "admin", "REPLACE_WITH_PASSWORD", "appdb", 3306, NULL, MYSQLI_CLIENT_SSL | MYSQLI_CLIENT_SSL_DONT_VERIFY_SERVER_CERT);
\$status = \$ok ? "Connected to RDS" : "DB connection failed: " . mysqli_connect_error();
?>
<h1>Project 2: HA web app</h1>
<p>Served by instance: <b>$IID</b></p>
<p>Availability Zone: <b>$AZ</b></p>
<p>Database: <b><?php echo \$status; ?></b></p>
EOF
echo OK > /var/www/html/health.html
systemctl enable --now httpd
```

## Next

**Next:** [Project 3: Portfolio site at the edge (S3 + CloudFront + OAC)](../project3-portfolio-edge/)

---

**Previous:** [Project 1: Custom AWS VPC from Scratch (Sydney, ap-southeast-2)](../project1-custom-vpc/)
