import json
import os
import uuid

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

TABLE = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
BEDROCK = boto3.client("bedrock-runtime")
MODEL_ID = os.environ.get("MODEL_ID", "apac.amazon.nova-micro-v1:0")
COLD_START = True  # module scope survives between warm invocations


def resp(code, body):
    return {
        "statusCode": code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, default=str),
    }


def lambda_handler(event, context):
    global COLD_START
    cold, COLD_START = COLD_START, False
    route = event.get("routeKey", "")
    print(json.dumps({"cold_start": cold, "route": route}))

    params = event.get("pathParameters") or {}
    qs = event.get("queryStringParameters") or {}
    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return resp(400, {"error": "Body must be valid JSON"})

    try:
        # Create a flashcard
        if route == "POST /cards":
            if not all(body.get(k) for k in ("topic", "question", "answer")):
                return resp(400, {"error": "topic, question and answer are required"})
            item = {
                "topic": body["topic"].upper(),
                "cardId": uuid.uuid4().hex[:8],
                "question": body["question"],
                "answer": body["answer"],
            }
            TABLE.put_item(Item=item)
            return resp(201, item)

        # List every card in one topic (Query = fast, uses partition key)
        if route == "GET /cards":
            topic = (qs.get("topic") or "").upper()
            if not topic:
                return resp(400, {"error": "Add ?topic=VPC (or S3, IAM...)"})
            r = TABLE.query(KeyConditionExpression=Key("topic").eq(topic))
            return resp(200, {"topic": topic, "count": r["Count"], "items": r["Items"]})

        # Get / delete one card by its full primary key
        if route in ("GET /cards/{topic}/{cardId}", "DELETE /cards/{topic}/{cardId}"):
            key = {"topic": params["topic"].upper(), "cardId": params["cardId"]}
            if route.startswith("GET"):
                item = TABLE.get_item(Key=key).get("Item")
                return resp(200, item) if item else resp(404, {"error": "Card not found"})
            TABLE.delete_item(Key=key)
            return resp(200, {"deleted": key})

        # Deliberately NOT allowed by the IAM policy: proves least privilege
        if route == "GET /scan":
            r = TABLE.scan()
            return resp(200, {"count": r["Count"], "items": r["Items"]})

        # Ask Bedrock for a fresh SAA-C03 practice question
        if route == "POST /quiz":
            topic = (body.get("topic") or "VPC").upper()
            cards = TABLE.query(KeyConditionExpression=Key("topic").eq(topic))["Items"]
            notes = "\n".join(f"- {c['question']} -> {c['answer']}" for c in cards[:10])
            prompt = (
                f"You are an AWS SAA-C03 exam coach. Write ONE scenario-based multiple-choice "
                f"question about {topic} with options A-D, then the correct answer and a "
                f"two-sentence explanation. Keep it under 150 words."
                + (f"\nBase it on these study notes:\n{notes}" if notes else "")
            )
            r = BEDROCK.converse(
                modelId=MODEL_ID,
                messages=[{"role": "user", "content": [{"text": prompt}]}],
                inferenceConfig={"maxTokens": 500, "temperature": 0.7},
            )
            return resp(200, {
                "topic": topic,
                "quiz": r["output"]["message"]["content"][0]["text"],
                "model": MODEL_ID,
                "usage": r["usage"],
            })

        return resp(404, {"error": f"No route for {route}"})

    except ClientError as e:
        err = e.response["Error"]
        print(json.dumps({"aws_error": err["Code"], "message": err["Message"]}))
        status = 403 if err["Code"] in ("AccessDeniedException", "AccessDenied") else 500
        return resp(status, {"error": err["Code"], "message": err["Message"]})
