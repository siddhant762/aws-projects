# Project 1: Custom AWS VPC from Scratch (Sydney, ap-southeast-2)

Hands-on build of a production-style two-tier network in AWS, built by hand in the console to learn the "why" behind every piece. Part of my AWS Solutions Architect Associate (SAA-C03) preparation, coming from a sysadmin / networking / firewall background.

## Architecture

```mermaid
flowchart TB
    Internet((Internet))
    IGW[Internet Gateway<br/>proj1-igw]
    subgraph VPC["proj1-vpc 10.0.0.0/16"]
        subgraph AZa["AZ ap-southeast-2a"]
            PubA["public-a 10.0.1.0/24<br/>EC2 web test (proj1-web-sg)<br/>NAT Gateway (test only)"]
            PrivA["private-a 10.0.11.0/24<br/>EC2 app test (proj1-app-sg)"]
        end
        subgraph AZb["AZ ap-southeast-2b"]
            PubB["public-b 10.0.2.0/24"]
            PrivB["private-b 10.0.12.0/24"]
        end
    end
    S3[(S3: VPC Flow Logs)]
    Internet <--> IGW <--> PubA & PubB
    PrivA -- "0.0.0.0/0 via NAT" --> PubA
    VPC -. Flow Logs .-> S3
```

## What I built

| Component | Details | Why |
|---|---|---|
| VPC | `10.0.0.0/16`, DNS hostnames on | Isolated network; default VPC left untouched |
| Subnets | 2 public + 2 private /24s across 2 AZs | Multi-AZ foundation for HA (AWS reserves 5 IPs per subnet: 251 usable) |
| Internet Gateway | `proj1-igw` | Internet edge for public subnets |
| Route tables | Public RT: `0.0.0.0/0 → IGW`; private RT: local only | A subnet is "public" *only* because of its route. Main RT kept private as a safety net |
| Security groups | `web-sg`: HTTP 80 from anywhere. `app-sg`: HTTP 80 **only from web-sg** | SG referencing = identity-based rules that survive IP changes; defence in depth |
| Network ACL | `proj1-public-nacl`: allow 80/443 + ephemeral 1024-65535, implicit deny; associated with the subnets `public-a` and `public-b` | Stateless subnet-level filter; numbered rules leave room for deny rules (e.g. block a bad IP at rule 90) |
| Access | **SSM Session Manager**, IAM role `AmazonSSMManagedInstanceCore`, no key pairs, **port 22 never opened** | Zero inbound management ports |
| NAT Gateway | Zonal NAT in public-a with Elastic IP (created, tested, deleted). Created in **Zonal** mode because the console defaults to Regional mode, which has no subnet picker | Outbound-only internet for private subnets |
| VPC Flow Logs | All traffic → S3, 1-minute aggregation | NetFlow-style visibility for troubleshooting and security |

## Experiments

### 1. Public subnet works end to end
`curl -I https://aws.amazon.com` from the public instance returned `HTTP/2 200` via the IGW, served from the CloudFront SYD edge.

### 2. Private subnet proves isolation
The private instance could not register with Session Manager (`dial tcp ...:443: i/o timeout`), because there was no route out.

### 3. NAT fixes it, still private
After adding `0.0.0.0/0 → NAT` to the private route table, the instance connected via SSM, and `curl ifconfig.me` returned the **NAT's Elastic IP**, not the instance's address. That's PAT in action. The NAT was deleted right after testing to avoid hourly charges.

### 4. Flow Logs analysis
- **ACCEPT**: outbound HTTPS 443 and replies on ephemeral ports, which confirms NACL rule 120 is required because NACLs are stateless.
- **REJECT (inbound)**: internet scanners probing random ports and ICMP within minutes of the public IP going live, all dropped by the SG and NACL.
- **REJECT (outbound UDP 123)**: the instance's NTP requests to public time servers were blocked, because the NACL outbound rules only allowed TCP. The SG allowed it, so this showed clearly how a stateless subnet ACL can break things the host firewall allows. (Harmless here, since Amazon Time Sync at `169.254.169.123` isn't filtered by NACLs.)

## Exam takeaways (SAA-C03)

- Security groups are stateful, allow-only and per-ENI. NACLs are stateless, allow + deny, per-subnet, and use the lowest-numbered matching rule.
- A NAT gateway must live in a public subnet. For HA, use one per AZ.
- Session Manager removes the need for bastion hosts and SSH.
- Flow Logs capture metadata (no payload; use Traffic Mirroring for that), and they don't log metadata, Time Sync or Amazon DNS traffic.

## Lessons learned

- A subnet is public only because its route table points `0.0.0.0/0` to the IGW; the private subnet had no way out until the NAT route was added.
- NACLs are stateless, so return traffic needs its own rule: the ephemeral-port rule 120. The outbound UDP 123 rejects showed this the hard way.
- A custom NACL only takes effect once it's associated with subnets (here `public-a` and `public-b`).
- In the console, the NAT gateway defaults to Regional mode with no subnet picker; I had to switch to **Zonal** to place it in `public-a`.
- After every lab, check Load Balancers, Instances, NAT gateways and Elastic IPs.

## Cost hygiene

- NAT gateway and Elastic IP deleted immediately after testing.
- An audit found leftover course resources (an idle ALB from an earlier course demo, holding 3 public IPv4s) that were causing ELB and public IPv4 charges. They were deleted.
- Lesson: after every lab, check Load Balancers, Instances, NAT gateways and Elastic IPs.

## Next

**Next:** [Project 2: Highly Available 3-Tier Web App (ALB + Auto Scaling + RDS)](../project2-ha-3tier-app/): ALB, Auto Scaling Group, RDS Multi-AZ, built on this network pattern.
