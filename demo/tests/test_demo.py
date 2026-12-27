import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

DEMO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEMO))

from analysis import DATA, FIELDS, cents, reconcile
from controls import Replay, ec2_tags, run_fixture, timestamp, TAGS
from run import report

def event(name, params, region="us-east-2", ident="synthetic-01", stamp="00:00:00", **extra):
    service = "ec2" if name == "RunInstances" else "s3"
    return {"source": "aws." + service, "detail-type": "AWS API Call via CloudTrail",
            "detail": {"eventName": name, "eventSource": service + ".amazonaws.com",
                       "eventID": ident, "recipientAccountId": "demo-account",
                       "awsRegion": region, "eventTime": "2026-01-01T" + stamp + "Z",
                       "requestParameters": params, **extra}}

def bucket_tags(name, tags):
    return {"bucketName": name, "Tagging": {"TagSet": {"Tag": tags}}}

def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

class CostTests(unittest.TestCase):
    def test_expected_totals(self):
        data = reconcile()
        self.assertEqual((data["billed_cents"], data["allocated_cents"], data["unallocated_cents"]),
                         (31500, 26000, 5500))
        self.assertEqual(data["allocation_gap_pct"], "17.5")
        self.assertEqual(data["allocation_coverage_pct"], "82.5")
        self.assertEqual(data["annualised_gap_cents"], 66000)
        self.assertEqual({r["service"]: r["unallocated_cents"] for r in data["service_totals"]},
                         {"EC2": 4000, "RDS": 0, "S3": 1500})
        self.assertEqual(len(data["exceptions"]), 3)
        self.assertEqual(sorted(r["cents"] for r in data["exceptions"] if r["service"] == "S3"), [700, 800])
        self.assertTrue(all(not r["environment"] and r["project"] and r["owner"]
                            for r in data["exceptions"] if r["service"] == "S3"))

    def test_period_without_data(self):
        data = reconcile(month="2026-02")
        self.assertEqual(data["billed_cents"], 0)
        self.assertIsNone(data["allocation_gap_pct"])

    def test_invalid_costs(self):
        for raw in ("NaN", "Infinity", "2.001", "-1", "", "1000000001"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                cents(raw)
        self.assertEqual(cents("0.10"), 10)

    def test_whitespace_and_usage_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.csv"
            with path.open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(FIELDS)
                writer.writerows([
                    ["a","EC2","r","2026-01-01","Usage","0.10","prod","web"," "],
                    ["a","EC2","r","2026-01-02","Usage","0.20","prod","web","owner"],
                    ["a","EC2","r","2026-01-02","Tax","10","prod","web","owner"],
                    ["a","EC2","r","2026-02-02","Usage","3","prod","web","owner"]])
            before = fingerprint(path)
            data = reconcile(path)
            self.assertEqual((data["billed_cents"], data["allocated_cents"], data["unallocated_cents"]), (30,20,10))
            self.assertEqual(fingerprint(path), before)

class ControlTests(unittest.TestCase):
    def setUp(self):
        self.replay = Replay(["us-east-1", "us-east-2"])

    def test_fixture(self):
        rows = run_fixture()
        self.assertEqual([row["action"] for row in rows], [
            "mock_alert","deferred","compliant","deferred","mock_alert","coverage_gap","manual_review","mock_alert"])
        self.assertEqual(rows[0]["missing_tags"], list(TAGS))
        self.assertEqual(rows[4]["missing_tags"], ["Project","Owner"])

    def test_ec2_instance_scope_and_duplicate_empty(self):
        params = {"tagSpecificationSet":{"items":[{"resourceType":"volume", "tags":{"items":[
            {"key":key,"value":"yes"} for key in TAGS]}}]}}
        self.assertEqual(self.replay.event(event("RunInstances", params))["missing_tags"], list(TAGS))
        empty = {"resourceType":"instance","tags":{"items":[]}}
        with self.assertRaises(ValueError):
            ec2_tags({"tagSpecificationSet":{"items":[empty, empty]}})

    def test_ec2_compliant(self):
        params = {"tagSpecificationSet":{"items":[{"resourceType":"instance","tags":{"items":[
            {"key":key,"value":"yes"} for key in TAGS]}}]}}
        self.assertEqual(self.replay.event(event("RunInstances", params))["action"], "compliant")

    def test_bucket_grace_and_missing_observation(self):
        self.assertEqual(self.replay.event(event("CreateBucket", {"bucketName":"b"}))["action"], "deferred")
        self.assertEqual(len(self.replay.sweep(timestamp("2026-01-01T00:04:59Z"), {})), 1)
        self.assertEqual(self.replay.sweep(timestamp("2026-01-01T00:05:00Z"), {})[-1]["action"], "manual_review")
        snapshot = {("demo-account","us-east-2","b"): {}}
        self.assertEqual(self.replay.sweep(timestamp("2026-01-01T00:06:00Z"), snapshot)[-1]["action"], "mock_alert")
        self.assertEqual(self.replay.pending, {})

    def test_tag_update_cancels_sweep(self):
        self.replay.event(event("CreateBucket", {"bucketName":"b"}))
        all_tags = [{"Key":key,"Value":"yes"} for key in TAGS]
        result = self.replay.event(event("PutBucketTagging", bucket_tags("b", all_tags), ident="02", stamp="00:01:00"))
        self.assertEqual(result["action"], "compliant")
        self.assertEqual(len(self.replay.sweep(timestamp("2026-01-01T00:10:00Z"), {})), 2)

    def test_partial_single_and_blank_tag(self):
        result = self.replay.event(event("PutBucketTagging", bucket_tags("b", {"Key":"Owner","Value":" "})))
        self.assertEqual(result["missing_tags"], list(TAGS))

    def test_malformed_and_duplicate(self):
        self.assertEqual(self.replay.event({})["action"], "manual_review")
        bad = event("PutBucketTagging", {"bucketName":"b"})
        self.assertEqual(self.replay.event(bad)["action"], "manual_review")
        self.assertEqual(self.replay.event(bad)["action"], "duplicate")

    def test_out_of_order_and_regions(self):
        self.replay.event(event("PutBucketTagging", bucket_tags("b", []), stamp="00:03:00"))
        self.assertEqual(self.replay.event(event("CreateBucket", {"bucketName":"b"}, ident="02"))["action"], "manual_review")
        self.assertEqual(self.replay.event(event("RunInstances", {}, region="us-west-2"))["action"], "coverage_gap")
        self.assertEqual(self.replay.event(event("RunInstances", {}, region="us-east-1", errorCode="Denied"))["action"], "ignored")

    def test_unsupported_out_of_region(self):
        self.assertEqual(self.replay.event(event("DeleteBucket", {}, region="us-west-2"))["action"], "ignored")

    def test_malformed_ec2_spec(self):
        self.assertEqual(self.replay.event(event("RunInstances", {"tagSpecificationSet":{"wrong":[]}}))["action"], "manual_review")

    def test_wrong_event_source(self):
        wrong = event("RunInstances", {})
        wrong["source"] = "aws.s3"
        self.assertEqual(self.replay.event(wrong)["action"], "ignored")

class ReportTests(unittest.TestCase):
    def test_render_and_escape(self):
        data, events = reconcile(), run_fixture()
        events[0]["resource"] = "<script>alert(1)</script>"
        html = report(data, events)
        for value in ("$315.00", "$55.00", "17.5%", "Mock Alert", "Coverage Gap", "Manual Review", "&lt;script&gt;"):
            self.assertIn(value, html)
        self.assertNotIn("<script>", html)
        self.assertIn("default-src 'none'", html)
        self.assertEqual(html.count('tabindex="0" role="region"'), 3)
        self.assertIn("min-width:470px", html)

    def test_cli_and_input_integrity(self):
        paths = (DATA, DEMO / "data" / "events.json")
        before = [fingerprint(path) for path in paths]
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(DEMO/"run.py"), "--output",tmp],
                                    capture_output=True, check=True, text=True)
            self.assertIn("17.5%", result.stdout)
            self.assertEqual(json.loads((Path(tmp)/"analysis.json").read_text())["costs"]["billed_cents"],31500)
            self.assertTrue((Path(tmp)/"index.html").is_file())
        self.assertEqual(before, [fingerprint(path) for path in paths])

if __name__ == "__main__":
    unittest.main()
