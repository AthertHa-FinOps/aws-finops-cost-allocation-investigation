"""Offline replay of the historical tagging-control design; no AWS client."""
from __future__ import annotations
from datetime import datetime, timedelta
import json
from pathlib import Path

TAGS = ("Environment", "Project", "Owner")
HERE = Path(__file__).resolve().parent

def mapping(value):
    if not isinstance(value, dict):
        raise ValueError("Expected object")
    return value

def items(value):
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [mapping(x) for x in value]
    raise ValueError("Expected tag object/list")

def tag_values(value, key="key", field="value"):
    tags = {}
    for item in items(value):
        name = item.get(key)
        val = item.get(field)
        if not isinstance(name, str) or not isinstance(val, str) or name in tags:
            raise ValueError("Invalid or duplicate tag")
        tags[name] = val
    return tags

def ec2_tags(params):
    tags = {}
    instance_spec_seen = False
    specs = mapping(params["tagSpecificationSet"])["items"] if "tagSpecificationSet" in params else []
    for spec in items(specs):
        if spec.get("resourceType") == "instance":
            if instance_spec_seen:
                raise ValueError("Duplicate instance tag specification")
            instance_spec_seen = True
            tags = tag_values(mapping(spec["tags"])["items"])
    return tags

def s3_tags(params):
    # Historical report's proposed request shape, not a verified CloudTrail contract.
    return tag_values(mapping(mapping(params["Tagging"])["TagSet"])["Tag"], "Key", "Value")

def absent(tags):
    return [key for key in TAGS if not tags.get(key, "").strip()]

def timestamp(value):
    stamped = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamped.utcoffset() != timedelta(0):
        raise ValueError("Expected UTC timestamp")
    return stamped

class Replay:
    def __init__(self, configured_regions):
        self.regions = set(configured_regions)
        self.pending = {}
        self.seen = set()
        self.latest = {}
        self.results = []

    def result(self, event_id, region, resource, action, *, missing=None, reason=""):
        result = {"event_id": event_id, "region": region, "resource": resource,
                  "action": action, "missing_tags": missing or [], "reason": reason}
        self.results.append(result)
        return result

    def event(self, envelope):
        try:
            envelope = mapping(envelope)
            detail = mapping(envelope.get("detail"))
            event_id = detail["eventID"]
            region, account, event = detail["awsRegion"], detail["recipientAccountId"], detail["eventName"]
            if not all(isinstance(x, str) and x for x in (event_id, region, account, event)):
                raise ValueError("Missing event identity")
        except (ValueError, KeyError):
            return self.result("unknown", "", "", "manual_review", reason="Missing event identity")
        event_key = (account, region, event_id)
        if event_key in self.seen:
            return self.result(event_id, region, "", "duplicate")
        self.seen.add(event_key)
        if detail.get("errorCode"):
            return self.result(event_id, region, "", "ignored", reason="Unsuccessful API call")
        expected = {"RunInstances": "aws.ec2", "CreateBucket": "aws.s3", "PutBucketTagging": "aws.s3"}
        if (envelope.get("detail-type") != "AWS API Call via CloudTrail" or
            envelope.get("source") != expected.get(event) or event not in expected or
            detail.get("eventSource") != expected[event][4:] + ".amazonaws.com"):
            return self.result(event_id, region, "", "ignored", reason="Unsupported event")
        if region not in self.regions:
            return self.result(event_id, region, "", "coverage_gap", reason="No simulated regional rule")
        resource = ""
        try:
            params = mapping(detail["requestParameters"])
            moment = timestamp(detail["eventTime"])
            if event == "RunInstances":
                tags = ec2_tags(params)
                # A tag specification applies to all instances in this launch request.
                resource = "EC2 launch request"
            else:
                resource = params["bucketName"]
                if not isinstance(resource, str) or not resource:
                    raise ValueError("Missing bucket name")
                key = (account, region, resource)
                if key in self.latest and moment < self.latest[key]:
                    return self.result(event_id, region, resource, "manual_review",
                                       reason="Out-of-order bucket event")
                self.latest[key] = moment
                if event == "CreateBucket":
                    # Defer even when inline tags may be possible; current tag state
                    # must be checked by a simulated independent observation.
                    self.pending[key] = moment + timedelta(minutes=5)
                    return self.result(event_id, region, resource, "deferred",
                                       reason="Await latest tag evidence")
                tags = s3_tags(params)
                self.pending.pop(key, None)
            missing = absent(tags)
            return self.result(event_id, region, resource, "mock_alert" if missing else "compliant", missing=missing)
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.result(event_id, region, resource, "manual_review",
                               reason="Unsupported or incomplete event payload")

    def sweep(self, now, observed):
        """Synthetic tag snapshots keyed by account, region and bucket; unavailable isn't untagged."""
        for key, due in list(self.pending.items()):
            if now < due:
                continue
            account, region, bucket = key
            if key not in observed:
                self.result("sweep", region, bucket, "manual_review", reason="No tag state available")
                continue
            tags = observed[key]
            if (not isinstance(tags, dict) or
                not all(isinstance(k, str) and isinstance(v, str) for k, v in tags.items())):
                self.result("sweep", region, bucket, "manual_review", reason="Invalid tag state")
                continue
            missing = absent(tags)
            self.result("sweep", region, bucket, "mock_alert" if missing else "compliant", missing=missing)
            self.pending.pop(key)
        return self.results

def run_fixture(path=HERE / "data" / "events.json"):
    with Path(path).open(encoding="utf-8") as source:
        fixture = json.load(source)
    replay = Replay(fixture["configured_regions"])
    for event in fixture["events"]:
        replay.event(event)
    observed = {(row["account"], row["region"], row["bucket"]): row["tags"]
                for row in fixture["observed_bucket_tags"]}
    return replay.sweep(timestamp(fixture["sweep_at"]), observed)
