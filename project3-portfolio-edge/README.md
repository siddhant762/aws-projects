# Project 3: Portfolio site at the edge (S3 + CloudFront + OAC)

🌐 **Live site:** [https://ds69cl90mq5dn.cloudfront.net](https://ds69cl90mq5dn.cloudfront.net)

My personal portfolio website, linking to my AWS project write-ups. The site files live in a **private, versioned S3 bucket** in Sydney (ap-southeast-2) and are served globally over HTTPS through **Amazon CloudFront**, which is the only thing allowed to read the bucket thanks to **Origin Access Control (OAC)**. I also tested the classic CloudFront caching trap (S3 had v2 but visitors still got v1), fixed it with an invalidation, cleaned up old versions with a lifecycle rule, and hardened the site with CloudFront security headers. Built hands-on in the console as part of my **AWS Solutions Architect Associate (SAA-C03)** preparation.

## Architecture

```mermaid
flowchart LR
    User((Visitor)) -->|HTTPS<br/>HTTP redirected to HTTPS| CF["CloudFront: proj3-portfolio<br/>E1MEVAOFCF06OV<br/>ds69cl90mq5dn.cloudfront.net<br/>edge POP SYD62 (Sydney)<br/>cache + security headers"]
    Direct((Direct S3 URL)) -.->|"403 AccessDenied"| S3
    CF -->|"OAC E3IKLW6EFS13U<br/>signed s3:GetObject"| S3[("Private S3 bucket<br/>proj3-portfolio-siddhant-2026<br/>ap-southeast-2<br/>Block Public Access ON<br/>versioning, SSE-S3<br/>lifecycle: expire-old-versions")]
```

## What I built

| Component | Details | Why |
|---|---|---|
| S3 bucket (origin) | `proj3-portfolio-siddhant-2026`, ap-southeast-2, **Block Public Access ON**, **versioning enabled**, SSE-S3 encryption (responses show `x-amz-server-side-encryption: AES256`) | The private "file server" behind the reverse proxy. Versioning keeps old copies, so a bad deploy can be rolled back |
| Static website hosting | Deliberately **off** | It only serves HTTP and needs a public bucket. CloudFront does the web serving instead |
| CloudFront distribution | `proj3-portfolio` (`E1MEVAOFCF06OV`), pay-as-you-go, price class **all edge locations**, viewer protocol policy **Redirect HTTP to HTTPS** | Global reverse proxy and CDN, caching content near visitors. Cheaper price classes exclude Australia and New Zealand |
| Origin | S3 **REST endpoint** (`...s3.ap-southeast-2.amazonaws.com`), not the `s3-website` endpoint | Only the REST endpoint works with OAC |
| Origin Access Control | OAC `E3IKLW6EFS13U` | CloudFront signs its requests to S3, like a service account. Replaces legacy OAI |
| Bucket policy | Allows only `cloudfront.amazonaws.com`, only `s3:GetObject`, only from this distribution (`AWS:SourceArn` condition) | Least privilege: direct bucket access returns 403 |
| Default root object | `index.html` | Serves the home page at `/`, like a default document on IIS or Apache |
| Cache policy | `Managed-CachingOptimized` | Edge caching; default TTL 24 hours |
| Custom error response | 403 → `/error.html`, HTTP response code **404**, error caching minimum TTL 10 s | Friendly 404 page instead of raw XML `AccessDenied` |
| Lifecycle rule | `expire-old-versions`: keep the 3 newest noncurrent versions, delete older ones after 30 days, abort incomplete multipart uploads after 7 days | Automatic rotation of old versions |
| Response headers policy | `Managed-SecurityHeadersPolicy` | Adds HSTS, X-Frame-Options and other security headers at the edge |

![S3 bucket after upload](01-s3-private-bucket.png)

### Default behaviour: HTTPS redirect, caching and security headers

![Behaviors tab](11-behavior-policies.png)

## Experiments

### 1. Prove the bucket is private
Opening the direct S3 object URL (`https://proj3-portfolio-siddhant-2026.s3.ap-southeast-2.amazonaws.com/index.html`) returned an XML **403 AccessDenied**. The same page loads fine through CloudFront. Like confirming a firewall blocks traffic before opening the one allowed path.

![Direct S3 URL returns AccessDenied](02-s3-direct-403.png)

![Portfolio site served via CloudFront](04-site-via-cloudfront.png)

The bucket policy is what makes this work. It only allows the CloudFront service principal, only `s3:GetObject`, and only when the request comes from **this** distribution. Without the `AWS:SourceArn` condition, **any CloudFront distribution in any AWS account** could read the bucket.

![Bucket policy with OAC and SourceArn condition](03-bucket-policy-oac.png)

### 2. Cache: Miss then Hit
Two `curl -I` requests to the CloudFront URL:

```text
Request 1: x-cache: Miss from cloudfront     x-amz-cf-pop: SYD62-P2
Request 2: x-cache: Hit from cloudfront     age: 3
```

The first request was a cache **Miss**, so the Sydney edge (`SYD62`) fetched the page from S3. The second was a **Hit** served straight from the edge cache, and S3 never saw it.

### 3. Why a missing page returns 403, not 404
A missing page (`/nope.html`) returned **403**, not 404. S3 only says "404 not found" to callers that have `s3:ListBucket`. CloudFront only has `s3:GetObject`, so S3 won't reveal whether the key exists. That's deliberate, because it stops attackers from probing for files, but a raw XML 403 looks ugly.

**Fix:** a custom error response mapping **403 → `/error.html`** with HTTP response code **404** and an error caching minimum TTL of 10 seconds.

![Custom 404 error page](05-custom-error-page.png)

> **Exam note:** this is also how single-page apps (React and similar) run on S3 + CloudFront. Map 403/404 to `/index.html` with response code **200** so the app's own router handles the URL.

### 4. The stale cache puzzle, and the invalidation fix
I uploaded a **v2** `index.html` to S3 at **4:23 PM AEDT, 8 Dec 2026** (the footer changed from "Site version v1" to "Site version v2"). `curl` to CloudFront still returned:

```text
Site version v1                                    ← old page
x-cache: Hit from cloudfront
age: 1061
last-modified: ... 04:03:19 GMT                    ← the v1 upload
```

**S3 had v2, but visitors got v1.** The edge cached v1 and won't ask S3 again until the TTL runs out. The default TTL of `CachingOptimized` is **24 hours**. It's like a DNS record cached until its TTL expires.

![Site still showing v1 after the v2 upload](06-stale-cache-v1.png)

**Fix:** a CloudFront **invalidation** for `/index.html` and `/`. The root URL is cached as its own entry, so both paths are needed. The invalidation completed, and the footer showed **v2**.

![Completed invalidation](07-invalidation.png)

![Site showing v2 after invalidation](08-site-v2.png)

> The first **1,000 invalidation paths per month are free**, then it's per path. A wildcard `/*` counts as **one** path. In real deployments, **versioned file names** (e.g. `style.v2.css`) are the better practice because they avoid invalidations entirely.

### 5. Lifecycle rule for old versions
With versioning on, every upload keeps the old copy forever, and you pay for each one. The `expire-old-versions` rule applies to the whole bucket:
- keeps the **3 newest noncurrent versions**
- **permanently deletes** all other noncurrent versions **30 days** after they become noncurrent
- aborts **incomplete multipart uploads after 7 days** (failed big uploads leave invisible chunks that you still pay for)

![Lifecycle rule expire-old-versions](09-lifecycle-rule.png)

**Why not move old versions to Standard-IA?** IA classes bill every object as **at least 128 KB** and have a **30-day minimum** storage duration. The site files are about **3.4 KB**, so moving them to IA would *cost more*. Expiring old versions is the smarter choice here.

### 6. Security headers at the edge
`curl -I` before and after adding the managed `SecurityHeadersPolicy` to the default behaviour:

```text
Before:
HTTP/2 200
content-type: text/html
server: AmazonS3
x-cache: Miss from cloudfront
```

```text
After:
HTTP/2 200
content-type: text/html
server: AmazonS3
x-cache: Hit from cloudfront
age: 654
x-xss-protection: 1; mode=block                     ← NEW
x-frame-options: SAMEORIGIN                         ← NEW
referrer-policy: strict-origin-when-cross-origin    ← NEW
x-content-type-options: nosniff                     ← NEW
strict-transport-security: max-age=31536000         ← NEW
```

The page itself is unchanged. CloudFront stamps **5 new security headers** onto every response as it leaves the edge:
- **Strict-Transport-Security (HSTS):** browser only ever uses HTTPS, for 1 year. Blocks SSL-stripping downgrades.
- **X-Frame-Options: SAMEORIGIN:** stops other sites framing the page (clickjacking).
- **X-Content-Type-Options: nosniff:** browser won't guess the file type (script smuggling).
- **Referrer-Policy:** limits URL info leaked to other sites.
- **X-XSS-Protection:** legacy cross-site scripting filter.

![DevTools response headers with security headers](10-security-headers.png)

Note `x-cache: Hit` with `age: 654`: this copy was cached **before** the policy was added, yet it still got the headers. That proves they're added **on the way out** of the edge, not stored in the cache, so no invalidation was needed. The DevTools screenshot also shows `x-amz-server-side-encryption: AES256` (SSE-S3) and a `304 Not Modified`, where the browser revalidated its copy and no page body was re-sent.

## Exam takeaways (SAA-C03)

- **OAC vs OAI:** Origin Access Control is the recommended way to keep an S3 origin private. OAI is legacy. Use the S3 REST endpoint as the origin, not the static website endpoint.
- Lock the bucket policy to one distribution with the **`AWS:SourceArn`** condition.
- A **default root object** only applies to the **root** (`/`), not to subfolders like `/blog/`. Subfolders need a CloudFront Function.
- Missing objects behind OAC return **403**, not 404. **Custom error responses** can serve a custom page and change the response code; for SPAs, map 403/404 to `/index.html` with **200**.
- Edge caches serve stale content until the **TTL** expires. Use an **invalidation** or versioned file names.
- An **ACM certificate for CloudFront must be in us-east-1**, even if the origin is in another region.
- At the **zone apex** (e.g. `example.com`), use a Route 53 **alias** record to CloudFront; a CNAME isn't allowed at the apex. Alias records to AWS resources are free.
- **CloudFront vs Global Accelerator:** CloudFront caches content at edge locations (HTTP/HTTPS). Global Accelerator doesn't cache; it moves traffic onto the AWS backbone to a regional endpoint and gives static anycast IPs (TCP/UDP, non-HTTP workloads too).
- **S3 storage classes and minimum storage durations:** Standard and Intelligent-Tiering have no minimum. **Standard-IA** and **One Zone-IA** have a 30-day minimum. **Glacier Instant Retrieval** and **Glacier Flexible Retrieval** have a 90-day minimum. **Glacier Deep Archive** has a 180-day minimum. IA classes also bill a 128 KB minimum object size.
- CloudFront **price classes** that are cheaper exclude some regions, including **Australia and New Zealand**.

## Lessons learned

- **"Deploying" doesn't mean "not live yet".** The security headers were already visible while the distribution still said "Deploying". CloudFront rolls config out to 600+ edge locations gradually, and the Sydney edge (`SYD62`) got it early. This is **eventual consistency**.
- **403 vs 404 surprise:** a missing page returned 403 because CloudFront lacks `s3:ListBucket`. The custom error response turned it into a friendly 404 page.
- **The stale cache:** uploading v2 to S3 didn't change what visitors saw until I invalidated `/index.html` and `/`.
- In DevTools, the **Request headers** are what the browser sends; the security header change is in the **Response headers**, what CloudFront sends back.

## Cost hygiene

- The site is **kept running on purpose** as my portfolio home. S3 + CloudFront at this traffic level costs cents.
- No custom domain, by choice. Domain registration usually can't be paid with credits, and the free `cloudfront.net` address works fine.
- To tear down later: **disable, then delete** the distribution; **empty all object versions** in the bucket; **delete the bucket**; then **delete the OAC**.

## Bucket policy (OAC)

```json
{
    "Version": "2008-10-17",
    "Id": "PolicyForCloudFrontPrivateContent",
    "Statement": [
        {
            "Sid": "AllowCloudFrontServicePrincipal",
            "Effect": "Allow",
            "Principal": {
                "Service": "cloudfront.amazonaws.com"
            },
            "Action": "s3:GetObject",
            "Resource": "arn:aws:s3:::proj3-portfolio-siddhant-2026/*",
            "Condition": {
                "ArnLike": {
                    "AWS:SourceArn": "arn:aws:cloudfront::935692170856:distribution/E1MEVAOFCF06OV"
                }
            }
        }
    ]
}
```

## Site source

The site files are in [`site/`](site/): `index.html` (latest, v3, with this write-up linked) and `error.html` (custom 404 page).

## Next

**Next:** [Project 4: Serverless SAA-C03 Study API (Lambda + API Gateway + DynamoDB + Bedrock)](../project4-serverless-study-api/README.md)

---

**Previous:** [Project 2: Highly Available 3-Tier Web App (ALB + Auto Scaling + RDS)](../project2-ha-3tier-app/)
