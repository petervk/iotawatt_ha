# Releasing

Peter publishes every release himself. Agents prepare everything up to the **Publish** button.

## When to release

Only when something changes for users (a fix, a feature, a new supported Home Assistant version). Docs, CI and test-only changes don't get a release of their own; they go out with the next one, so users aren't asked to update for nothing.

## Before releasing

1. Set the `version` in `custom_components/iotawatt/manifest.json` in a small release-prep PR, and merge it before publishing. Feature and fix PRs leave it alone, so it only changes when Peter is about to release. Plain SemVer: a major number only when the minimum Home Assistant in `hacs.json` is raised, a minor number for new features, ports and removed entities, a patch number for fixes only. The **Release check** workflow fails if the tag and this version differ, so a forgotten bump is caught.
2. Remove any "not released yet" note from `README.md` or `docs/`.
3. List every PR merged since the last release tag (`git log <last tag>..main`). The notes must cover all of them.
4. Check the "Merge main into next" PR (if `next` exists) is open or merged, so `next` follows `main`. Say in the release-prep PR body that it is squash-merged.
5. Run the **Docker HA check** and see it green before publishing (see below).

## Docker HA check

The **Docker HA check** workflow (`.github/workflows/docker-ha.yml`, `tools/docker_ha_check.py`) starts the real Home Assistant container, mounts the integration, adds it through the setup flow against the fake IoTaWatt (the recorded 14-circuit device), and checks that every input and output became a sensor with a sensible state. It takes 3 to 5 minutes. It is not a required check, so it never blocks a merge.

- **Before every release:** Actions tab → **Docker HA check** → **Run workflow** → leave the image tag at `stable` → run. Publish only when it is green. It also runs by itself on a release-prep PR (any PR that changes `manifest.json`), so a green check on that PR counts.
- **When a Home Assistant beta appears (Thursday beta-watch):** run it with the image tag `beta`, or a version such as `2027.1.0b3`, to see the fork work in the real beta.
- A red run: open it and read the "PROBLEM" lines and the Home Assistant log lines at the end. Voltage sensors have no state because they are disabled by default; that is expected.

## The release

- **Tag:** the version without a "v" (for example `2.5.0`), targeting `main`.
- **Title:** `X.Y.Z: <short summary>`.
- **Notes:** start with `## X.Y.Z`, then the line `**Requires Home Assistant <version> or newer**` (the `homeassistant` value in `hacs.json`, with "(unchanged)" when it didn't change), then what changed for users, in plain words.

Claude sessions can't create releases (GitHub answers 403). They give Peter a prefilled link instead, and he only checks it and presses **Publish release**:

```
https://github.com/petervk/iotawatt_ha/releases/new?tag=X.Y.Z&target=main&title=...&body=...
```

(URL-encode the title and body.)

## After publishing

The **Release check** workflow compares the tag with the `manifest.json` version. If it fails, fix the version in a PR and publish the next patch version. A ruleset protects release tags, so don't try to move or reuse one.

## Keeping `next` in step with `main` (one-time setup)

`sync-next.yml` opens a "Merge main into next" PR after every push to `main`. It needs a token, because PRs opened with GitHub's built-in token don't start the required checks. Peter does this once (about five minutes):

1. GitHub → profile picture → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained tokens** → **Generate new token**.
2. Name: `iotawatt_ha sync`. Expiration: 1 year (put a reminder in the calendar; the workflow fails with a clear error when it expires). Resource owner: `petervk`.
3. **Repository access** → **Only select repositories** → `iotawatt_ha`.
4. **Repository permissions**: **Contents** Read and write, **Pull requests** Read and write, **Workflows** Read and write (needed when main changes a workflow file). **Metadata** stays Read-only. Everything else stays "No access".
5. **Generate token** and copy it. Never paste it into a chat.
6. In the repo: **Settings** → **Secrets and variables** → **Actions** → **New repository secret**. Name `SYNC_TOKEN`, value: the token. **Add secret**.
7. Repo **Settings** → **Actions** → **General** → **Workflow permissions** → tick **Allow GitHub Actions to create and approve pull requests** → **Save**.
8. **Actions** tab → **Sync next** → **Run workflow** to try it.

The PR it opens is the one exception to squash-merging: merge it with **Create a merge commit** (pick it in the green button's drop-down), after CI is green. That records that main's changes are already in `next`, so the next sync doesn't hit the same conflicts again. Every other PR stays Squash and merge. If it is titled "CONFLICTS", main and next changed the same lines: ask a Claude session to resolve it on the branch `sync/main-into-next`.
