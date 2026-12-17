# Project 4: Serverless SAA-C03 Study API (Lambda + API Gateway + DynamoDB + Bedrock)

🔌 **API endpoint:** [https://he492ssf2j.execute-api.ap-southeast-2.amazonaws.com/cards?topic=VPC](https://he492ssf2j.execute-api.ap-southeast-2.amazonaws.com/cards?topic=VPC)

A serverless backend for my AWS study flashcards, with **zero EC2 servers**. An **API Gateway HTTP API** passes HTTPS requests to a **Python Lambda function**, which stores flashcards in a **DynamoDB** table and calls **Amazon Bedrock** (Amazon Nova Micro) to write fresh SAA-C03 practice questions based on my own cards. I then ran live experiments on Query vs Scan, cold vs warm starts in CloudWatch Logs, and a least-privilege IAM test where a `Scan` is deliberately denied. Built hands-on in the console in Sydney (ap-southeast-2) as part of my **AWS Solutions Architect Associate (SAA-C03)** preparation. All resources are tagged `Project=p4-serverless`.

## Architecture

```mermaid
flowchart LR
    U[Browser / curl] -->|HTTPS| APIGW["API Gateway HTTP API<br/>proj4-study-api (he492ssf2j)<br/>$default stage, auto-deploy<br/>payload format 2.0"]
    APIGW -->|Invoke<br/>resource-based policy| L["AWS Lambda: proj4-study-api<br/>Python 3.13, arm64<br/>256 MB, 30 s timeout"]
    L -->|execution role<br/>proj4-lambda-role| DDB[("DynamoDB: proj4-study-cards<br/>PK topic, SK cardId<br/>on-demand")]
    L -->|execution role<br/>bedrock:InvokeModel| BR["Amazon Bedrock<br/>apac.amazon.nova-micro-v1:0"]
    L -.->|AWSLambdaBasicExecutionRole| CW["CloudWatch Logs"]
```

## What I built

| Component | Details | Why |
|---|---|---|
| DynamoDB table | `proj4-study-cards`, **composite primary key**: partition key `topic` (String) + sort key `cardId` (String), **On-demand** capacity, DynamoDB Standard, AWS-owned encryption | Schemaless key-value store with millisecond lookups and no server to manage. The composite key lets one **Query** fetch every card for one topic |
| IAM execution role | `proj4-lambda-role` (trusted by `lambda.amazonaws.com`) with `AWSLambdaBasicExecutionRole` + inline policy `proj4-least-privilege` | Lambda starts with zero permissions. The role hands it short-lived credentials at runtime, so no access keys sit in the code |
| Least-privilege policy | `dynamodb:PutItem`, `GetItem`, `Query`, `DeleteItem` only on this table's ARN; `bedrock:InvokeModel` only on `amazon.nova-*` foundation models and inference profiles. `dynamodb:Scan` is **deliberately omitted** | Only the actions the API needs, only on the resources it needs. Leaving out `Scan` lets me prove least privilege with a real AccessDenied |
| Lambda function | `proj4-study-api`, **Python 3.13**, **arm64 (Graviton)**, 256 MB memory, 30 s timeout, env vars `TABLE_NAME=proj4-study-cards` and `MODEL_ID=apac.amazon.nova-micro-v1:0`, **no VPC** | The "server" with no server: runs only when a request arrives. Config lives in environment variables instead of the code. DynamoDB and Bedrock are public AWS endpoints, so no VPC, NAT or VPC endpoints are needed |
| API Gateway | **HTTP API** `proj4-study-api` (`he492ssf2j`), `$default` stage with auto-deploy, Lambda payload format **2.0** (sends `routeKey`) | Managed Layer 7 reverse proxy: public HTTPS endpoint, TLS termination, and routing by method + path to Lambda |
| Routes | `POST /cards`, `GET /cards`, `GET /cards/{topic}/{cardId}`, `DELETE /cards/{topic}/{cardId}`, `GET /scan`, `POST /quiz` | Each route maps to one block of code in the function, like a router matching an ACL |

### API reference

| Route | What it does | DynamoDB call |
|---|---|---|
| `POST /cards` | Saves a flashcard (`topic`, `question`, `answer`), returns 201 with a random 8-char `cardId` | `PutItem` |
| `GET /cards?topic=VPC` | Lists every card in one topic | `Query` on the partition key |
| `GET /cards/{topic}/{cardId}` | Reads one card by its full key (404 if missing) | `GetItem` |
| `DELETE /cards/{topic}/{cardId}` | Deletes one card by its full key | `DeleteItem` |
| `GET /scan` | Reads the whole table. Blocked by IAM on purpose | `Scan` |
| `POST /quiz` | Reads the cards for a topic and asks Bedrock for a new multiple-choice question | `Query` + Bedrock `Converse` |

![DynamoDB table proj4-study-cards, Active, topic + cardId, On-demand](01-dynamodb-table.png)

![IAM role proj4-lambda-role with its two policies](02-iam-role-policies.png)

![API Gateway HTTP API routes](04-apigw-routes.png)

## Experiments

All live tests ran on **17 Dec 2026**.

### 1. Console smoke test: create the first card
Before putting API Gateway in front, I invoked the function from the Lambda **Test** tab with a `POST /cards` event. It returned **HTTP 201** with the new card `6ba3ee6b`.

```text
Duration: 133.17 ms    Billed duration: 533 ms    Memory size: 256 MB    Max memory used: 92 MB
Init duration: 399.31 ms
{"cold_start": true, "route": "POST /cards"}
```

The **Init duration** is the micro-container booting and loading `boto3`. It only appears on a cold start. The function used 92 MB of its 256 MB.

![Lambda test succeeded with 201 and cold_start true](03-lambda-test-201.png)

### 2. Cold vs warm starts through the live API
The first live request, `GET /cards?topic=VPC`, took **1.26 s** and logged `"cold_start": true`. The next `POST /cards` and `GET /cards` calls dropped to about **0.64–0.67 s** with `"cold_start": false`, because AWS reused the warm container and skipped the init step. Filtering the log group by `cold_start` shows the first request as `true` and every later call, including browser hits minutes later, as `false`.

![CloudWatch Logs filtered by cold_start](07-cloudwatch-cold-vs-warm.png)

### 3. DynamoDB Query: partition isolation
I added a second VPC card (`10886a1d`, Security Group vs NACL) and an S3 card (`4391f44d`, why CloudFront returns 403 instead of 404), both **HTTP 201**. `GET /cards?topic=VPC` returned **only the 2 VPC cards** (`"count": 2`). The Query goes straight to the `VPC` partition and never reads the `S3` item.

![GET /cards?topic=VPC returns the 2 VPC cards](05-query-vpc-200.png)

![DynamoDB items: 2 VPC cards and 1 S3 card](08-dynamodb-items.png)

> **Console gotcha:** the table's Overview showed **Item count: 0** even though 3 cards were stored. DynamoDB updates that table-level metadata only about every **6 hours**, which is why the console offers a **Get live item count** button next to it.

### 4. IAM least privilege: Scan is denied
`GET /scan` returned **HTTP 403** with:

```json
{"error": "AccessDeniedException", "message": "User: arn:aws:sts::<ACCOUNT_ID>:assumed-role/proj4-lambda-role/proj4-study-api is not authorized to perform: dynamodb:Scan on resource: arn:aws:dynamodb:ap-southeast-2:<ACCOUNT_ID>:table/proj4-study-cards because no identity-based policy allows the dynamodb:Scan action"}
```

Two things show up in that one error. The caller is `assumed-role/proj4-lambda-role/...`, so Lambda is using **temporary STS credentials** from its execution role. And because the policy never grants `dynamodb:Scan`, the call is denied by default. The console's own Explore items view could still Scan (screenshot 08), because my admin user has different permissions from the function.

![GET /scan returns AccessDeniedException](06-scan-iam-403.png)

### 5. Amazon Bedrock writes a practice question
`POST /quiz` with `{"topic": "VPC"}` returned **HTTP 200 in 1.35 s**. The function queried my VPC cards and passed them to `apac.amazon.nova-micro-v1:0`, which used **129 input + 145 output = 274 tokens**. It generated this question, grounded in both stored VPC cards:

> **Question:** Your organization wants to ensure that traffic from private subnets can access the internet while maintaining strict control over inbound and outbound traffic to all subnets in their VPC. Which AWS service should be used to achieve this?
> A. Security Group · B. Network Access Control List (NACL) · C. Internet Gateway · D. NAT Gateway
>
> **Answer:** B. Network Access Control List (NACL)

## Exam takeaways (SAA-C03)

- **HTTP API vs REST API:** HTTP APIs are newer, lower latency and cheaper, and fit standard Lambda or HTTP backends. Pick a **REST API** when the question needs **API keys and usage plans**, **built-in caching**, **request/response mapping (transformation)**, or **AWS WAF**.
- **Lambda architecture:** **arm64 (Graviton)** is about 20% cheaper than x86 for the same work. More **memory** also gives proportionally more **vCPU**.
- **Cold starts:** a cold start adds the init time (here 399.31 ms) when AWS creates a new execution environment. **Provisioned concurrency** keeps environments warm and removes cold starts.
- **Lambda and VPCs:** a function outside a VPC reaches public AWS APIs like DynamoDB directly. A function in a private subnet needs a **NAT gateway** or **VPC endpoints** to reach them.
- **DynamoDB composite key:** partition key + sort key. **Query** needs the partition key and is fast and cheap. **Scan** reads every item in the table and gets slower and more expensive as the table grows.
- **On-demand vs provisioned capacity:** on-demand suits unknown or spiky traffic and charges per request. Provisioned suits steady, predictable traffic (and can use Auto Scaling or reserved capacity).
- **DynamoDB item count** in the console is updated roughly every 6 hours, so it can lag behind the real number.
- **Execution role vs resource-based policy:** the **execution role** controls what Lambda can call *outbound* (DynamoDB, Bedrock, logs). The **resource-based policy** on the function controls *inbound* who may invoke it (API Gateway). Lambda uses **temporary credentials from STS** when it assumes the role.
- **Bedrock cross-region inference:** the `apac.` **inference profile** can route a request from Sydney to other APAC regions for capacity, which is why the IAM policy allows `amazon.nova-*` in any region.

## Lessons learned

- **The console moves things around.** The Lambda Architecture and execution role options now sit under **Additional settings**, not at the top of the create page.
- **Routes need a target.** Typing the 6 routes wasn't enough; each route's **Integration target** had to be set to `proj4-study-api` before it had a backend to forward to.
- **A bare `/` returns `{"message":"Not Found"}`.** That's expected, because no root route was defined.
- **Default timeouts are short.** Lambda's default 3 s timeout is too short for a Bedrock call, so I raised it to 30 s.
- **AccessDenied is a good result** when it's the one you designed. The Scan denial proved the least-privilege policy works.

## Cost hygiene

- The stack is **kept running on purpose**. At idle it costs **$0**: DynamoDB on-demand, Lambda pay-per-request, HTTP API pay-per-request, and Bedrock pay-per-token.
- To tear down later: **delete the HTTP API**, **delete the Lambda function** and its **CloudWatch log group**, **delete the DynamoDB table**, then **delete the IAM role** `proj4-lambda-role`.

## IAM inline policy `proj4-least-privilege` (account ID redacted)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "StudyCardsTableOnly",
      "Effect": "Allow",
      "Action": [
        "dynamodb:PutItem",
        "dynamodb:GetItem",
        "dynamodb:Query",
        "dynamodb:DeleteItem"
      ],
      "Resource": "arn:aws:dynamodb:ap-southeast-2:<ACCOUNT_ID>:table/proj4-study-cards"
    },
    {
      "Sid": "BedrockNovaOnly",
      "Effect": "Allow",
      "Action": "bedrock:InvokeModel",
      "Resource": [
        "arn:aws:bedrock:*::foundation-model/amazon.nova-*",
        "arn:aws:bedrock:*:<ACCOUNT_ID>:inference-profile/*"
      ]
    }
  ]
}
```

## Lambda code

The function source is in [`lambda/lambda_function.py`](lambda/lambda_function.py).

## Next

**Next:** Project 5 (coming soon).

---

**Previous:** [Project 3: Portfolio site at the edge (S3 + CloudFront + OAC)](../project3-portfolio-edge/README.md)
