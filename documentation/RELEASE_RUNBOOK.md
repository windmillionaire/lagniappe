# Lagniappe Release Runbook

**Updated:** December 8, 2026

## Release model

| Ref | Purpose |
| --- | --- |
| `main` | Latest stable, installer-ready release |
| `next/X.Y.Z` | Active development for the next release |
| `hotfix/X.Y.Z` | Urgent patch based on `main` |
| `vX.Y.Z` | Immutable tag for a published release |

- Every change to `main` uses a pull request and squash merge.
- Commit the SHA-256 pin for the published production ZIP before hosted validation.
- Never commit installation-local configuration, deployment descriptors,
  credentials, reports, or source maps.
- Use annotated, unsigned, immutable release tags.
- Delete each completed `next/*` or `hotfix/*` branch locally and remotely. Do
  not maintain a permanent development branch.

Increment `Z` for a compatible fix, `Y` for a normal feature release, and `X`
when the owner must perform documented post-upgrade data or cache maintenance.
For a major release, the release notes and `setup.sh upgrade` must clearly say
that the software upgrade finishes before the owner completes the required
Admin / Site Settings / Maintenance steps.

## Start the next release train

Run after `publish-release.yml` finishes publishing `X.Y.Z` (waiting lets the
publisher clean up `frontend-staging` while no `next/*` or `hotfix/*` branch is
open), using the next planned version as `A.B.C`:

```bash
git switch main
git pull --ff-only origin main
git switch -c next/A.B.C
venv/bin/python run.py version set A.B.C
git add documentation/releases/A.B.C.md
git commit -am "Started version A.B.C"
git push -u origin next/A.B.C
```

Pull `main` first because GitHub creates a new squash commit for the release.

## During development

- Commit directly to `next/X.Y.Z`.
- Run focused tests for changed behavior.
- Use `npm run dev` or `npm run watch` while changing frontend source.
- Keep `documentation/releases/X.Y.Z.md` current.

Ordinary pushes to `next/*` do not trigger hosted E2E. Release validation runs
only when a non-draft pull request to `main` is opened, reopened, or marked
ready for review, or when explicitly dispatched with `-f mode=release`. Manual
diagnostic runs (`-f mode=manual`) do not publish the release pull request's
required status.

### Promote a train when maintenance becomes required

A train may begin as a minor or patch release before its migration needs are
known. As soon as the release adds an Owner-run data migration or required
cache maintenance, promote it to the next major version before opening the
release pull request or creating hosted evidence. Rename the existing branch;
do not create parallel histories:

```bash
git branch -m next/X.0.0
git mv documentation/releases/A.B.C.md documentation/releases/X.0.0.md
venv/bin/python run.py version set X.0.0
```

Add a prominent **Required post-upgrade maintenance** section to the moved
note. Set each new migration's `introduced_in` value to `X.0`, commit the
complete retargeting change, then publish the renamed branch:

```bash
git push -u origin next/X.0.0
git push origin --delete next/A.B.C
```

Verify the new remote branch before deleting the old one. `version set`
updates package metadata, generated application settings, the lockfile, and
the privacy-notice version, and synchronizes the target release note's title;
it does not rename an existing release note or Git branch. `release-check`
rejects new migration catalog entries without a major increase, matching
`introduced_in`, and the required release-note section.

## Release `next/X.Y.Z` to `main`

### 1. Finish release preparation

- Freeze source changes.
- Verify the selected checkout's local installation settings. Use an authorized
  test installation for rehearsal and hosted validation, and verify GitHub's
  `hosted-e2e` environment matches its setup record. See
  [Hosted testing](TESTING_HOSTED_E2E.md#one-time-setup). Publishing source and
  tags does not deploy to other installations or change their saved modes.
- Finalize version metadata (`run.py version set X.Y.Z` if not already set),
  release notes (`documentation/releases/X.Y.Z.md`), migrations, dependency
  locks, and privacy-notice applicability.
- For a major release, include the owner-run maintenance instructions and
  verify the upgrade command's major-version notice.
- Commit and push any final source, template, or version changes so the
  `Frontend bundle` workflow builds and publishes the matching production ZIP
  to `frontend-staging`. (`package.json`, `package-lock.json`, and
  `lagniappe/web/templates/home/reporting_privacy.html` are frontend bundle
  inputs.)
- Rehearse the installer against a non-personal test installation once the
  matching staging bundle is published:

  ```bash
  ./setup.sh upgrade --branch next/X.Y.Z
  ```

If rehearsal changes source, commit and push those changes before continuing.

### 2. Verify the branch base

```bash
git fetch origin --prune
git status --short
git merge-base --is-ancestor origin/main HEAD
```

Stop for an unexpected dirty tree or failed ancestry check. If `main` advanced,
rebase onto `origin/main`, retain the `next/X.Y.Z` version metadata, and restart
release preparation.

### 3. Pin and commit the exact candidate

Confirm the latest `Frontend bundle` workflow run on `next/X.Y.Z` completed
successfully, then freeze the published ZIP digest:

```bash
gh run list --workflow frontend-bundle.yml --branch next/X.Y.Z --limit 3
venv/bin/python -m runner.frontend_bundle pin
git add config/frontend-release.json
git commit -m "Release Candidate X.Y.Z"
git status --short
```

Review the complete authored tree before committing. Add any intentional new
files explicitly. Reuse the existing pin when `config/frontend-release.json`
already matches the current frontend inputs. Normal deployment also reconciles
selected MCP services, building changed service inputs and activating them
after App Engine; see [Deployment](INFRA_DEPLOYMENT.md#remote-mcp-service).

### 4. Run offline gates (optional early check)

`run.py hosted-e2e create` runs the full offline preflight automatically before
touching GCP (Biome, `tsc`, Ruff, `ty check`, locked MCP environment + `ty
check --project mcp`, `run.py test tooling`, all three contract checks, and
`release-check`). Run any of these directly beforehand when you want fast local
feedback without deploying:

```bash
npm run check
npm run typecheck
venv/bin/python -m ruff check .
venv/bin/python -m ty check
venv/bin/python -m runner.uv_bootstrap install --non-interactive
venv/bin/python -c 'from runner.mcp_environment import prepare_environment; prepare_environment()'
venv/bin/python -m ty check --project mcp
venv/bin/python run.py template-contracts --check --no-report
venv/bin/python run.py style-contracts --check --no-report --no-manifest
venv/bin/python run.py mutation-contracts --check
venv/bin/python run.py release-check --base origin/main
git show --check --oneline HEAD -- . ':(exclude)lagniappe/web/static/**'
```

If a fix changes source, commit and push it; if frontend inputs changed, wait
for `Frontend bundle` to publish the new ZIP and re-pin
`config/frontend-release.json` before continuing.

### 5. Create the hosted candidate and push it

```bash
venv/bin/python run.py hosted-e2e create
git push origin next/X.Y.Z
```

The hosted lifecycle is tied to the exact committed source/build pair. Do not
amend or replace that commit after creation.

### 6. Open the release pull request

```bash
gh pr create --base main --head next/X.Y.Z --title "Release X.Y.Z" --body-file documentation/releases/X.Y.Z.md
gh pr checks next/X.Y.Z --watch
```

Candidate creation runs the offline preflight before deployment. When a
non-draft release pull request is opened, reopened, or marked ready for review,
the protected job executes the complete hosted suite on that candidate and
verifies its Cloud Storage manifest against the candidate commit and frontend
build ID. The unprivileged `Release validation` job then verifies that the pull
request head still matches, exercises Python 3.14 installer bootstrap smoke,
runs Biome, `tsc`, Ruff, both `ty` type checks, all three contract checks, and
`release-check`. The attestation job posts the **Release validation** commit
status directly on the candidate commit without pushing bot commits to the
branch. Manual diagnostic runs (`-f mode=manual`) cannot publish this status.

If the hosted run fails on an open pull request, push your fixes without
triggering premature remote runs, wait for `Frontend bundle` and re-pin if
frontend inputs changed, tear down and recreate the hosted candidate on the new
commit, push, and re-trigger release validation either by toggling draft ->
ready for review or dispatching:

```bash
gh workflow run hosted-e2e.yml --ref next/X.Y.Z -f mode=release
```

A new source commit always needs its own hosted run even when it reuses the same
frontend build.

### 7. Tear down hosted resources

After the current pull-request head is green and its result is secure:

```bash
venv/bin/python run.py hosted-e2e teardown
```

Keep a failed lifecycle available while diagnosing its logs. A failed result
cannot produce the required green status.

For candidate validation alone, leave the green PR open with auto-merge disabled.

### 8. Merge and publish the release

Once the Owner explicitly authorizes merging the verified PR, squash-merge it
(use `--auto --squash` only if enabling merge while checks are still pending):

```bash
gh pr merge next/X.Y.Z --squash
```

After GitHub squash-merges the pull request:

```bash
git switch main
git pull --ff-only origin main
```

Run the shortest critical release-specific smoke from `main`. For remote
releases, dispatch the protected publisher on explicit release approval, supply
the merged PR number, and watch it finish:

```bash
gh workflow run publish-release.yml --ref main -f pull_request=PR_NUMBER
gh run list --workflow publish-release.yml --limit 1
gh run watch RUN_ID --exit-status
gh release view vX.Y.Z
```

The workflow verifies the dispatched `main` commit, version, release notes, and
trusted hosted attestation. It checks any existing tag's type and peeled commit
before completing a partial publication, and deletes the temporary
`frontend-staging` prerelease and tag once no other `next/*` or `hotfix/*`
branch remains open.

An authorized Owner can run the same publisher locally from the verified `main`
checkout. It checks the hosted attestation and attaches the exact tested ZIP:

```bash
venv/bin/python -m runner.publish_release OWNER/REPO "$(git rev-parse HEAD)" PR_NUMBER --publish
```

Fetch the new tag, confirm GitHub deleted `origin/next/X.Y.Z`, and remove the
completed local branch before starting the next release train:

```bash
git fetch origin --prune --tags
git branch -D next/X.Y.Z
```

## Recover or resume a release

- `hosted-e2e create` and `teardown` are resumable. Rerun the same command after
  a transient failure.
- If a fix changes the candidate commit, tear down the old lifecycle, commit and
  push the fix (re-pinning `config/frontend-release.json` after `Frontend
  bundle` finishes if frontend inputs changed), and run `hosted-e2e create`
  before pushing the final candidate.
- If the pull-request branch moves unexpectedly, do not reuse its earlier
  hosted result.
- The hosted workflow records failed evidence for diagnosis, but only passing
  evidence can publish the required status.

## Hotfixes

Create the patch branch from current `main`:

```bash
git switch main
git pull --ff-only origin main
git switch -c hotfix/X.Y.Z
```

Implement the smallest safe fix, set the patch version (`run.py version set
X.Y.Z`), write focused release notes, commit and push so `Frontend bundle`
publishes the matching ZIP, and rehearse with:

```bash
./setup.sh upgrade --branch hotfix/X.Y.Z
```

Then follow the normal pin, hosted candidate, pull request, teardown, merge,
and GitHub Release steps, substituting `hotfix/X.Y.Z` for the branch name.

After publishing, rebase the active next train onto the hotfixed `main`:

```bash
git fetch origin
git switch next/A.B.C
git rebase origin/main
git push --force-with-lease
```

Resolve version conflicts in favor of `A.B.C` and rerun affected tests.

## Repository prerequisites

Verify these only when repository settings or release automation change:

- `main` is the default branch.
- Only squash merging is enabled; auto-merge and automatic head-branch deletion
  are enabled.
- `main` requires a pull request, the **Release validation** status,
  an up-to-date branch, and linear history; force pushes and deletion are
  blocked.
- `next/*` and `hotfix/*` have no rulesets.
- `v*` creation is restricted to the owner and the configured publisher, and existing tags cannot be updated
  or deleted. Use separate creation and update/deletion rulesets so the owner's
  creation bypass cannot move an existing tag.
- To enable the protected publisher, install a private GitHub App on this repository only with **Contents — Read and write**. Add the App to the creation ruleset's bypass list. Keep the update/deletion ruleset independently enforced. Restrict the `release-publisher` environment to the `main` branch and store the App's client ID as `RELEASE_APP_CLIENT_ID` and private key as the environment secret `RELEASE_APP_PRIVATE_KEY`. The workflow mints a short-lived installation token for the publication job. Run a tagged release only when the Owner requests it.
- The default `GITHUB_TOKEN` is read-only. The release workflow receives only
  scoped job permissions: `pull-requests: read` for resolution, `id-token:
  write` for hosted invocation (no `contents: write` or `actions: write`),
  `contents: read` and `pull-requests: read` for `Release validation`, and
  `statuses: write` for attestation.

A direct push to `main` is reserved for a genuine GitHub outage or comparable
incident. Record the reason and recreate the release, validation, and tagging
evidence afterward.
