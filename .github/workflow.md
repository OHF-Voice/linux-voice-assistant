# GitHub Actions Workflows

This project uses three separate Docker build workflows that automatically build and publish Docker images to GitHub Container Registry (ghcr.io).

## Workflows Overview

| Workflow | Trigger | Image Tag(s) |
|----------|---------|--------------|
| [docker-build-release.yml](.github/workflows/docker-build-release.yml) | Tags: `v1.2.0`, `v1.2.0-alpha1` | `1.2.0`, `1.2`, `latest` |
| [docker-build-nightly.yml](.github/workflows/docker-build-nightly.yml) | Push to `main` | `nightly` |
| [docker-build-pr.yml](.github/workflows/docker-build-pr.yml) | Pull requests from this repository | `<pr-number>` in the `-pr` image |

The image workflows are joined by [e2e-tests.yml](.github/workflows/e2e-tests.yml) (E2E-Tests), which builds no image. It runs in the same cases as the image builds: on push to `main` (nightly), on pull requests (pr, on `pull_request`: read-only token and no secrets, so it needs no approval beyond the one GitHub asks for first-time contributors) and on version tags (release), and not for changes that only touch `**.md` or `docs/**`. It has two jobs, each with its own job summary (annotations for failed tests) and artifact with the LVA log and JUnit XML: **LVA** runs `tests/e2e` without `tests/e2e/peripheral_api` (artifact `e2e-results`), **LVA-Peripheral-API-V1** runs `tests/e2e/peripheral_api` only (artifact `e2e-peripheral-results`). See `tests/e2e/README.md`.

[docker-compose-test.yml](.github/workflows/docker-compose-test.yml) (Docker-Compose-Test) runs on pull requests only (not on push to `main` or on version tags), and not for changes that only touch `**.md` or `docs/**`. It builds the image of the commit for amd64 only, without pushing it (so it also runs on `pull_request` without a token that may write), and runs `.github/scripts/compose_smoke_test.sh` with it: the script validates `docker-compose.yml` and `docker-compose.dev.yml` with `docker compose config`, starts a private PulseAudio server with a virtual speaker and microphone, writes an env file from `.env.example` with the paths of that server and the runner's user, and starts `docker-compose.yml`. It passes when `fix-permissions` exited with 0 and LVA records from the sound server and answers an ESPHome Hello on its port within 120 s, without a restart. The Compose log is uploaded as the artifact `compose-results`. Locally it is only needed when a change touches `docker-compose.yml`, `docker-compose.dev.yml` or `docker-entrypoint.sh`, otherwise the pull request run is enough: `LVA_IMAGE=<image> LVA_IMAGE_TAG=<tag> .github/scripts/compose_smoke_test.sh` (set `COMPOSE_TEST_PORT`/`COMPOSE_TEST_PERIPHERAL_PORT` when an LVA already runs on the machine).

The unit test workflow ([unit-tests.yml](.github/workflows/unit-tests.yml)) publishes its result the same way: `./script/tests --junitxml=<file>` writes a JUnit XML, `.github/scripts/junit_summary.py` turns it into the job summary and failure annotations (a long test list is collapsed), and the XML is uploaded as the artifact `unit-results`.

## Package version

The image builds check out the full Git history with tags (`fetch-depth: 0`) and run `.github/scripts/package_version.sh`, which derives the version of the `linux-voice-assistant` package from the Git tags with setuptools-scm (pinned in the script), the same way a local installation does. The Docker build context has no `.git`, so the version is passed to the build as the build argument `VERSION`; the `Dockerfile` hands it to setuptools-scm for this package only. Release: `2.1.1`, nightly: `2.1.2.dev11+g572dec1`, pull request: `2.1.2.dev3+gabc1234.pr319`. A build without `VERSION` (for example the Docker-Compose-Test) gets `0+unknown`. See [Version](../docs/behavior.md#version).

## Detailed Description

### Release Workflow (`docker-build-release.yml`)

Publishes versioned images for new releases.

**Triggers:**
- Tags matching `v[0-9]+.[0-9]+.[0-9]+` (e.g., `v1.0.0`)
- Tags matching `v[0-9]+.[0-9]+.[0-9]+-[a-zA-Z0-9]+` (e.g., `v1.0.0-alpha1`)

**Image Tags:**
```
ghcr.io/ohf-voice/linux-voice-assistant:1.0.0
ghcr.io/ohf-voice/linux-voice-assistant:1.0
ghcr.io/ohf-voice/linux-voice-assistant:1
ghcr.io/ohf-voice/linux-voice-assistant:latest
```

### Nightly Workflow (`docker-build-nightly.yml`)

Automatically builds nightly images from the main branch.

**Triggers:**
- Push to `main` branch

**Concurrency:** A new push to `main` cancels a run of this workflow that is still in progress, including all its jobs (`build-and-push-64`, `build-and-push-32`, `merge-32`). Only the newest commit is built, and an outdated run can no longer move the `nightly` tag back to an older image. A cancelled run shows as "cancelled", not as failed.

**Image Tag:**
```
ghcr.io/ohf-voice/linux-voice-assistant:nightly
```

### PR Workflow (`docker-build-pr.yml`)

Builds images for pull requests from this repository using the PR number as tag. It runs on `pull_request`, not on `pull_request_target`, which GitHub blocks by default in public repositories.

**Pull requests from a fork are not built.** `pull_request` gives them only a read-only token, and the build needs the right to write packages, which code of a fork never gets. To test a fork's change on a device, push its branch to this repository (a pull request from that branch is then built) or build it locally. The jobs are skipped for a fork.

**Triggers:**
- Pull request from this repository opened, synchronized, or reopened

**Concurrency:** A new commit on a pull request cancels the image build of the previous commit that is still running.

**Image Tag:**
```
ghcr.io/ohf-voice/linux-voice-assistant-pr:<pr-number>
```

## Issue labels

[issue-labels.yaml](.github/workflows/issue-labels.yaml) runs when an issue is opened or edited. Both issue templates (`.github/ISSUE_TEMPLATE/`: "Report a bug" and "Submit a finished feature") start with a "Type of issue" list, with the box of the template already ticked. The workflow sets the label of the ticked box (`bug`, `new-feature` or `enhancement`) and removes the other two. With no box or several boxes ticked it leaves the labels alone. Feature ideas and questions go to the Discussions, see `config.yml`.

## Breaking change log

Migration notes for breaking changes are collected in `breaking_change.md` (never edited by hand). The helper is `.github/scripts/breaking_change.py`.

| Workflow | Trigger | What it does |
|----------|---------|--------------|
| [pr-labels.yaml](.github/workflows/pr-labels.yaml) | PR opened/edited (`pull_request`) | Fails the check unless exactly one box of "Types of changes" is ticked in the PR description (a box may be wrapped onto indented continuation lines, as when a description is written in an editor with a line length limit), and, for "Breaking change", unless the "Breaking change migration" section has text. Stores the ticked type in the artifact `pr-type`. It sets no label itself (read-only token). |
| [pr-label-apply.yml](.github/workflows/pr-label-apply.yml) | "PR Labels" finished (`workflow_run`) | Sets the label of the ticked type and removes the other type labels (only the nine types, other labels stay). It reads the type from the artifact and accepts only a known type, and the PR must still have the commit that was checked. It runs code of `main` only. The job uses the environment `pr-label`: with required reviewers, a maintainer approves each run, otherwise it runs at once. A change to this workflow takes effect after it is merged. |
| [breaking-change-log.yml](.github/workflows/breaking-change-log.yml) | Push to `main` | Looks up the merged PRs of the latest 30 commits. For every PR with the `breaking-change` label or the ticked "Breaking change" type, adds `#<number> <title>` and the migration text at the top of the `## Unreleased` section and pushes to `main`. A PR that is already listed is not added twice, so a run that was replaced in the concurrency group loses nothing. A breaking change without migration text is only reported as a warning. |
| [gen_changelog.yml](.github/workflows/gen_changelog.yml) | Release published as a full release, or a prerelease turned into a release (not while it is a prerelease); can also be started by hand with the tag of a published release | Renames `## Unreleased` to `## <tag> (<date>)`, appends the entries as `## Breaking change migration` to the release notes (before `CHANGELOG.md` is generated from them) and pushes the file to `main`. |

## Multi-Architecture Support

All workflows build for multiple architectures:
- `linux/amd64` (x86_64)
- `linux/aarch64` (ARM 64-bit, e.g., Raspberry Pi 4)
- `linux/arm/v7` (ARM 32-bit)

Each workflow has three jobs. The slow armv7 build does not delay the 64-bit platforms:

1. `build-and-push-64` builds amd64 + arm64 and publishes the tag.
2. `build-and-push-32` builds armv7 in parallel and pushes it by digest only (no tag).
3. `merge-32` runs after both and adds the armv7 image to the already published tags, so the same tag contains all three architectures.

amd64/arm64 can be used as soon as job 1 is done. Until `merge-32` has finished, the tag has no armv7 variant. If `build-and-push-32` fails, the tag stays at amd64 + arm64.

## Setup Requirements

**No additional setup needed!** The workflows use `GITHUB_TOKEN` which is automatically provided by GitHub Actions.

## Creating a Release

```bash
git tag v1.0.0
git push origin v1.0.0
```

This creates images with the following tags:
- `ghcr.io/ohf-voice/linux-voice-assistant:1.0.0`
- `ghcr.io/ohf-voice/linux-voice-assistant:1.0`
- `ghcr.io/ohf-voice/linux-voice-assistant:1`
- `ghcr.io/ohf-voice/linux-voice-assistant:latest`
