# AWS FinOps cost allocation investigation

A personal cloud governance project that connects a cost reconciliation exercise with real AWS sandbox evidence. The case investigates why resources were created without the tags Finance needs for chargeback and how to detect the problem earlier.

| Monthly scenario | Amount |
|---|---:|
| Total spend | $315.00 |
| Allocated | $260.00 |
| Unallocated | $55.00 |
| Allocation gap | 17.5% |

The amounts are synthetic scenario values, not actual billed spend or savings. If the gap repeats for 12 months, $660 would remain unattributed.

## Run the demo

```sh
python demo/run.py
python -m unittest discover -s demo/tests -v
```

Open `demo/output/index.html`. The report reconciles service totals using Python and SQLite, lists resources with incomplete tags and replays simulated AWS events to demonstrate how the detection logic handles lifecycle timing, tag parsing and regional coverage. No AWS account or software dependencies beyond Python are needed.

[Demo instructions and limitations](demo/README.md)

## Investigation

The original sandbox captured EC2 and CloudTrail records for a real console-launched resource with missing required tags. Athena was used to analyse a representative billing dataset, and an EventBridge/Lambda prototype was tested with a synthetic EC2 event.

The investigation identified three defects in that historical control: evaluating S3 buckets too early, parsing the proposed tag event with the wrong key casing, and deploying in a different region from the EC2 event. The offline replay exercises these corrected design paths locally. No changes were redeployed to AWS.

- [Full historical report and evidence](docs/investigation.md)
- [Five-minute portfolio summary](https://github.com/AthertHa-FinOps/finops-cost-allocation-gap-summary)

## Skills demonstrated

Cost allocation and SQL reconciliation; resource attribution; CloudTrail evidence analysis; control design and failure-mode review; Python and SQLite development; regression testing and clear separation of captured, illustrative and simulated evidence.

The project is a self-directed sandbox exercise. It does not represent a client engagement or prior employer's work. Production deployment, owner routing, Slack delivery and operational KPI measurement remain outside the verified scope.
