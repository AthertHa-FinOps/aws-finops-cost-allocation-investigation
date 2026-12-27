# Offline cost allocation demo

Run from the repository root with Python 3.10 or later:

```sh
python demo/run.py
python -m unittest discover -s demo/tests -v
```

Open `demo/output/index.html` in a browser. The report includes service totals, resource-level allocation exceptions and the results of a simulated tag-control replay. A machine-readable copy is at `demo/output/analysis.json`. Use `--output <directory>` to choose another location.

The sample ledger reconstructs the published scenario totals with five fictional resources; it is not an export of the original Athena data. The analysis checks that billed amounts reconcile to allocated plus unallocated amounts, that exceptions reconcile to the gap and that resource-level amounts agree with total usage. It uses integer cents and SQLite SQL. Blank tag values count as missing. The denominator is Usage line items for January 2026, so invoices, tax, credits and other line item types are outside scope.

The event replay exercises the three historical prototype defects locally:

- A `CreateBucket` event starts a five-minute simulated grace period instead of issuing an immediate alert. A later tag update can satisfy the requirement; a synthetic sweep checks a bucket that remains untagged.
- The historical proposed PascalCase `PutBucketTagging` format accepts both a single tag object and a list. Malformed or unavailable tag data is marked for review.
- Both `us-east-1` and `us-east-2` have simulated regional coverage; an event from another region produces a coverage-gap outcome.

Mock alerts are records in the output JSON and HTML, never external messages. Replay state is in memory; it is not a durable event processor. This sample is scoped to the historical `RunInstances`, `CreateBucket` and `PutBucketTagging` patterns. Current S3 tagging capabilities, live payloads, TagResource/ABAC variants, event ordering and delivery guarantees, tag deletion, escalation, owner routing, and production regional deployment need separate validation. A live control must query actual resource state and handle unavailable observations without assuming missing tags.

Sources: [AWS CloudTrail event record fields](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/cloudtrail-event-reference-record-contents.html), [S3 events via EventBridge](https://docs.aws.amazon.com/eventbridge/latest/ref/events-ref-s3.html), and [tagging S3 buckets at creation](https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucket-create-tag.html).

No dependencies beyond the standard library, AWS credentials, SDK, live account or internet access are required. The demo generates local files and does not modify input CSV/JSON fixtures.
