# FieldZilla accepted image publication: stopped or partial runs

The accepted image lane (executor v2) is deliberately conservative. It publishes once per reviewed source head and
never retries. This page says what an operator does when a run stops. Nothing here deletes a record, changes IAM or
bypasses a check.

## What a stop means
| Message contains | State | Safe next step |
|---|---|---|
| `already published; use reviewed recovery` | A publication record for this head exists. | Do not re-run. Read the earlier run's receipt artifact and the ECR tag for the head (step 1). |
| `contested; do not publish or retry` | Two runs raced for the same head. Neither published. | Read both runs. Take the new-head path (step 3). |
| `not confirmed after creation` | The record may exist but could not be read back. No image was pushed by this run (the record is created before any push). | Check ECR (step 1). If no tag exists, take the new-head path. |
| `Only the release owner may ...` | Wrong dispatcher. Nothing happened. | The owner dispatches it. |

## Steps
1. **Read, do not change.** In the production registry, list the tag equal to the reviewed head for `api` and
   `admin-web` (immutable tags, so what exists is final). Note each digest and compare with the run's
   `registry-receipt.json` if it was uploaded.
2. **Both images exist with the expected digests:** the publication did complete. Use those digests in the Gate D
   manifest. Nothing else is needed.
3. **Neither or only one image exists:** do not reuse this head. A partial tag cannot be overwritten (immutable) and
   the head's record blocks another run on purpose. Make a new reviewed head by the normal PR route (a no-op commit
   is enough), merge it, then publish that head. The old tag stays unused.
4. **Never** delete or edit the deployment record, re-run the failed job, or ask for a second owner comment to
   override it. Those are the controls that stop two publications of one head.

Gate D is unaffected: only digests named in the owner's single Gate D comment can run, and the deploy checks that the
head tag and each digest name one image.
