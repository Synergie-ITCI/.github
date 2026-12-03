# PR 1005 Admin image publisher trust template

This is an inactive review artifact. It must not be attached to an IAM role with the `${IMMUTABLE_RELEASE_TAG}` placeholder present.

After the central candidate workflow changes pass governed review and are published as a protected immutable release, replace the single placeholder in the adjacent JSON with that exact release tag. Verify the annotated tag's target commit, the workflow's `job_workflow_ref`, the application caller SHA, and the proposed role's Admin-only ECR policy before a separately approved IAM change creates or attaches the role. The trust is scoped to the approved repository and owner IDs, `main`, the `synergie-app-production` environment, and the exact candidate workflow release.

No IAM change is made by this template.
