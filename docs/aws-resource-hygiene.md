# AWS resource expiry and cost hygiene

A weekly, report-only check. It deletes nothing and blocks no deployment.

## Tags
| Tag | Required on | Notes |
|---|---|---|
| `Owner` | every resource | a person |
| `Project` or `Application` | every resource | existing `Application` tags stay valid |
| `Environment` | every resource | production, staging, development, test, shared |
| `Purpose` | every resource | |
| `ManagedBy`, `CostCentre` | where known | |
| `Lifecycle` | temporary resources | `temporary` |
| `ExpiryDate` | temporary resources | `YYYY-MM-DD`; `DeleteAfter` and `ExpiresAt` are also read |
| `RetainUntil` | evidence, legal holds | never proposed for removal |

Do not split the cost of a shared server between projects; tag it `shared`.

## Rules for temporary resources
1. Give it an owner, a purpose and an expiry date when it is created.
2. A finished temporary database is deleted with a final snapshot, not stopped. AWS restarts a stopped database after seven days.
3. State the expected monthly cost in the pull request or task that creates it.
4. An extension is a new date set by the owner.

## Results
The run fails on overdue resources, stopped databases, an unexpected spend increase, or anything it could not read. A failed scheduled run is the notification.

## Enabling it
Needs separate approval: create the role from the two templates in `iam/`, choose one private caller repository, copy `workflow-templates/aws-resource-hygiene-caller.yml.example` into it, and set the two repository variables. Cost: GitHub Actions minutes and about USD 0.02 of Cost Explorer requests per run.
