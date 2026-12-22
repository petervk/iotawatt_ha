# Notes for coding agents

This is a HACS fork of Home Assistant core's IoTaWatt integration. Read `README.md` and `docs/fixes.md` first: together they record what the fork changes, why, and how each change is tested. If a change alters a decision recorded there, update them in the same PR.

Peter maintains the fork but is not a coder. Explain changes in plain words, say up front when something needs his hands, and give exact steps.

## Hard rules

- **Upstream work is drafts only.** Home Assistant's AI policy (https://contributors.home-assistant.io/start/ai-policy) does not allow agent-written PRs, issues or replies to maintainers. Never open, comment on or argue an issue or PR in `home-assistant/core` or `home-assistant-libs/iotawattpy`. Draft text for Peter, who posts it in his own words after reading it.
- **Keep each fix separate** (its own branch and PR, its own module where possible), so it can be proposed to core or the library on its own. Stopgaps that belong upstream (`gentle.py`, `missing.py`) say so at the top of the file; delete them once upstream has the same fix.
- **Required checks:** the `main` ruleset requires CI checks named exactly `tests`, `hassfest` and `hacs`. Never rename those jobs, and don't turn them into a matrix (that changes the check names).
- **Be gentle with the IoTaWatt.** It is a small device that can crash under large or frequent web reads. Never fetch `/iotawatt/iotamsgs.txt` or other large files from a device. Don't add polling or requests without a reason, and keep each request small.
- **No changes to anyone's live system.** Don't change Peter's Home Assistant or IoTaWatt (configuration, entities, restarts) without his OK. Investigate read-only first.
- **Releases:** Peter publishes releases himself. Don't create, edit or delete releases or tags. Only changes that affect users get a release; docs, CI and test-only changes go out with the next one. See `docs/RELEASING.md`.
- **Supported Home Assistant:** the oldest supported version is `homeassistant` in `hacs.json`, and CI tests it as well as the newest. Don't use core APIs that version lacks, or raise it, without Peter's OK.
- **Dependencies:** ask before adding or upgrading a requirement in `manifest.json` or `requirements_test.txt`. Dependabot PRs (GitHub Actions, weekly) are upgrade requests that need Peter's approval before merge.
- **Licence:** Apache-2.0. Code borrowed from other forks must be compatible, credited in the module docstring and in the README's Credits section.
- **Public repo:** don't put personal details, device addresses, MAC addresses or log extracts from a real install in code, tests or docs.

## Build and test

- Python 3.14. `python tools/install_test_requirements.py` (it installs `requirements_test.txt` within the version limits of that Home Assistant release; add a version such as `2027.1.0b1` to test another one), then `python -m pytest -q`. Coverage: `python -m pytest -q --cov` (CI fails below 95%, see `.coveragerc`). Lint: `ruff check .` and `ruff format --check .` (settings in `ruff.toml`, close to core's).
- A test fails if this integration or Home Assistant logs a warning or error it did not expect (`tests/log_check.py`). When a test causes one on purpose, mark it with a regular expression that is searched for in the message: `@pytest.mark.expect_log(r"Ignoring impossible Watts reading")`. Keep the pattern narrow. An unexpected message that points to a real problem gets its own issue, not a mark without explanation.
- CI (`.github/workflows/ci.yml`) runs on every PR: `tests` (newest Home Assistant), `tests (oldest supported Home Assistant)`, `hassfest`, `hacs`, `lint` and `mypy` (strict typing, `mypy.ini`; run `pip install mypy==2.4.1 && mypy` locally). Keep them green.
- Scheduled workflows never change code; they open issues. `core-watch.yml` (weekly) compares the fork with each new stable core release against `.github/core-baseline.txt` and opens "Home Assistant X: review this fork". `beta-watch.yml` (Thursdays) runs the tests against the newest beta and opens "Home Assistant YYYY.M beta: check this fork before the release", including any lines for that month under "Pending upstream changes" below. After the fork is checked or updated for a new core version, update `.github/core-baseline.txt`.
- `docker-ha.yml` (**Docker HA check**, not required) runs the real Home Assistant image against the fake IoTaWatt (`tools/docker_ha_check.py`). Run it by hand before every release and with a beta image tag for a beta; it also runs on PRs that change `manifest.json`. Details in `docs/RELEASING.md`.
- `release-check.yml` runs when a release is published and fails if the tag doesn't match the version in `manifest.json`.

## Cloud sessions (Claude Code on the web)

- The repo may need attaching each session (`add_repo` with push access). Don't pre-check it with curl or `gh repo view`.
- `gh pr create` fails (GraphQL is blocked). Open PRs with `gh api repos/petervk/iotawatt_ha/pulls -f title=... -f head=BRANCH -f base=main -f body=...`.
- PRs are opened as Peter, so GitHub won't request his review. Assign them to him instead: `gh api -X POST repos/petervk/iotawatt_ha/issues/N/assignees -f 'assignees[]=petervk'`.
- After pushing, check `gh api repos/petervk/iotawatt_ha/commits/BRANCH/check-runs` and fix failures before handing over.
- Creating releases through the API is refused (403). Give Peter a prefilled link instead (`docs/RELEASING.md`).
- Repository settings can't be read or written (403). Give Peter the click path instead.
- Branch from `main`, and fetch and merge `main` before opening or updating a PR (from `next` for work that only suits the next Home Assistant release, see "Branches").

## Branches

- `main` is stable: releases are cut from it and users only get what a release contains. Fixes and improvements for current Home Assistant go to `main` first.
- `next` holds work that only suits the next Home Assistant release (for example everything under "Pending upstream changes"), including a raised `homeassistant` in `hacs.json`. PRs for that work target `next`, and CI runs on it like on `main`.
- Never cherry-pick. After anything lands on `main`, `main` is merged into `next` (one direction only) so they stay in step. `sync-next.yml` does this automatically on every push to `main`: it opens or updates a PR "Merge main into next" (a draft titled "CONFLICTS" if main and next touch the same lines; fix those on branch `sync/main-into-next`). Sync PRs are merged with "Create a merge commit" (not squash), so `next` keeps main's ancestry and repeat conflicts stop; compare with `git diff next main` or look for that PR. Never squash a sync PR. Don't open sync PRs by hand unless the workflow is broken.
- When that Home Assistant release is out and Peter has retested, open a PR from `next` to `main` (squash-merged like all PRs), then release as usual. Afterwards delete `next` and make a fresh one from `main` when new next-release work appears.
- `beta-watch.yml` tests `next` when it exists. The scheduled workflows, this file and the "Pending upstream changes" list are read from `main`, so keep them in step on both.
- Never push to `next` directly: everything reaches it by PR. The sync workflow needs the repo secret `SYNC_TOKEN` (setup in `docs/RELEASING.md`); if it fails, tell Peter.

## Code map (`custom_components/iotawatt/`)

- `__init__.py` — setup and unload; runs the library check and unique-ID migration first.
- `coordinator.py` — `IotawattUpdater`, the 30-second update, with one retry before sensors go unavailable.
- `entity.py` — `IotawattEntity`, the base class of every entity: coordinator link, `has_entity_name` and the device (found by MAC address).
- `sensor.py` — sensor entities, `last_reset`, rejecting impossible readings.
- `device_status.py` — reads the device's `/status` page every 5 minutes (one small request) for the diagnostic entities.
- `diagnostic_entities.py` — the diagnostic sensors and the connection and clock battery binary sensors fed by `device_status.py`.
- `binary_sensor.py` — platform file for those binary sensors.
- `unique_id.py` — unique IDs: core's format for inputs, MAC plus name for outputs (the fork's main change).
- `migrate.py` — moves unique IDs from `kuralabs/iotawatt_ha` and other forks to this fork's format.
- `duplicate.py` — stops a second entry for one IoTaWatt and raises a repair notice naming both.
- `missing.py` — keeps sensors that briefly vanish from the device's answer (stopgap for core).
- `gentle.py` — gentler polling and refusing garbled answers (stopgap for the library).
- `unit_change.py` — replaces a sensor whose unit was changed on the device (stopgap for core).
- `limits.py` — the sanity limits for readings (guesses, documented in `docs/fixes.md`).
- `compat.py` — detects an outdated `iotawattpy` left by older forks.
- `config_flow.py` — setup, discovery (DHCP and mDNS), Reconfigure, and asking for a new password (reauth).
- `retired.py` — deletes diagnostic entities folded away after 2.9.x from the entity registry (delete it once nobody upgrades from 2.9.x).
- `button.py` — the restart button (off by default; the only `/command` action offered).
- `diagnostics.py` — the diagnostics download, without MAC addresses.
- `quality_scale.yaml` — the self-assessed quality-scale rules (see "Docs and commits").
- `const.py`, `manifest.json`, `icons.json` (icons by translation key), `translations/`, `brand/` (the integration's icon).

## Pending upstream changes

Planned work that waits for a Home Assistant release. Each line starts with the release month in square brackets. `beta-watch.yml` copies the lines for a beta's month into its issue, and opens that issue even if tests pass. When asked to prepare the fork for a release, do every line for that month. Delete the line once done.

- [2027.1] **Drop `missing.py`.** Core PR #197169 (core issue #197159, closed by a core maintainer) makes core recreate an entity that vanished for one update, and the entity registry gives back its ID, name and history. Core declined delayed removal. Steps: (1) test against the 2027.1 beta that a one-update gap no longer loses the entity, its history or its name, for both inputs and outputs (the fork's outputs have unique IDs; confirm core's fix covers them); (2) if yes, delete `missing.py`, its tests and its use in the coordinator and sensor code; (3) remove the "briefly disappear" bullet in `README.md` and the matching section in `docs/fixes.md`, and drop `missing.py` from the code map above; (4) say in the PR that users get a change, so a release is due; (5) raise `homeassistant` in `hacs.json` to 2027.1 only with Peter's OK, otherwise keep `missing.py` for older versions and only skip it on 2027.1 and newer. Until then **keep `missing.py`: 2026.12 and older still need it.** Peter retests on his own system once 2027.1 is out and he has updated.

## Test-driven development

Use for every feature and bug fix that can be tested automatically. Peter can't review the code line by line, so the tests are what prove a change works.

- One slice at a time: one failing test, then just enough code to pass it.
- Red must be an assertion failure for the expected reason, not an import error. In cloud sessions, push the test first (with stubs if needed), confirm CI fails, then push the fix.
- Test behaviour through Home Assistant (`pytest-homeassistant`: config entries, entity registry, states, the real recorder where statistics matter), not internal details.
- Expected values are literals or come from `docs/fixes.md`, never recomputed the way the code does it.
- Fake only the device or the library's HTTP answers, not this integration's own classes.
- `tests/fake_iotawatt/` is a fake IoTaWatt that serves the device's HTTP API (digest login, `/status`, `/query`, `/command?restart`) with a `Fault` list for known failure modes. Use the `fake_iotawatt` fixture and `tests/test_fake_device.py` for end-to-end checks where the real library runs. `tests/test_random_garbage.py` damages its answers at random (seeded; `IOTAWATT_FUZZ_SEEDS=3000` for a long local run); a known bug ends that case as expected through `known_bug`, and `tests/test_garbage_bugs.py` holds each as a fixed test to unmark when fixed. Keep its answers in step with the firmware source (`Firmware/IotaWatt/webServer.cpp`, `CSVquery.cpp`); its data is made up, and any real recording must have the MAC, network name, IP and device name removed first. `FakeIotawatt.from_recording()` (fixture `fake_recorded_iotawatt`) answers like a real 14-circuit device recorded on 2026-12-12 (`tests/fake_iotawatt/recordings/`, firmware 02_08_03, names and addresses replaced). To record another device, run the read-only requests listed at the top of `tools/scrub_capture.py` (never `iotamsgs.txt`), then `py tools/scrub_capture.py RAW_DIR OUT_DIR`, which stops if anything real is left; `tests/test_recordings.py` also checks the recordings. `tools/docker_ha_check.py` reuses the recording for the Docker HA check; its judging step is tested in `tests/test_docker_check.py`.
- Each fix in `docs/fixes.md` says how it is tested; keep that line true.

## Bugs

- Find the root cause before changing code. Reproduce the bug with a failing test first, then fix it. Don't stack guesses: if a fix doesn't work, go back and find out why.
- Before saying something works or is fixed, run the tests (or check CI) and report what they showed.

## Keeping changes small

- Stay close to core's code. Don't refactor, rename or restyle code that the fork shares with core: it makes fixes harder to send upstream and the weekly core-watch comparison harder to read.
- No cleanups mixed into a fix PR. A cleanup that is worth doing gets its own PR, and only in the fork's own modules. Ruff handles style.

## Plans and tools

- Put plans and design notes in the PR description, not in the repo. Don't add folders such as `docs/superpowers/` or planning files such as `task_plan.md`.
- The repo is small: don't use subagents or git worktrees for work here.
- Peter is often away while work runs. Start on the most likely reading of a request and say which one you chose. Ask design questions in one message, and only when the request is unclear.

## Docs and commits

- `custom_components/iotawatt/quality_scale.yaml` tracks every Home Assistant quality-scale rule as `done`, `todo` or `exempt` (with a reason). When a change meets, breaks or exempts a rule, update that file in the same PR; `tests/test_quality_scale.py` checks it stays complete. The README's tier claim and badge (Platinum today) are added only after Peter closes that tier's "Validate" issue, and always say "self-assessed".
- When behaviour changes, update `README.md`, `docs/fixes.md` and, if an entity is added, removed or changes unit, default or interval, `docs/entities.md` (and this file, if a rule or the code map changes) in the same PR.
- Don't change `version` in `manifest.json` in a feature, fix or docs PR. Peter decides the number when he is about to publish, and release prep sets it (see `docs/RELEASING.md`). Say in the PR description whether users get a change, so release prep knows a release is due and whether it is a patch, minor or major.
- **Closing issues:** GitHub only closes an issue from a PR merged into `main`, and only for a keyword written right before the issue number. Start the PR description with `Closes #N` for every issue the PR finishes (one keyword per issue: `Closes #80, closes #81`, not `Closes #80, #81`). Use `Part of #N` for a parent issue that has other children still open; that does not close it. Close a parent by hand, with a comment linking the PRs, once its last child is done. PRs into `next` never auto-close: close those issues by hand after merging. After merging, check the issues you meant to finish are closed.
- Comments and docstrings: PEP 257 docstrings on every public module, class and function (ruff's `D` rules enforce it, as in core). Code the fork shares with core keeps core's wording; mark fork differences with a short `# Fork change:` comment that points to `docs/fixes.md`. Fork-only modules explain at the top what they do, why, and when to delete them. Say plainly when a number is a guess.
- Plain-English commit messages: a short summary line, then what changed and why.
- **Credit on GitHub:** GitHub's Contributors list ignores merge commits and any author email not linked to a GitHub account. Author every commit as `Peter Vander Klippe <peter.vk@gmail.com>` (`git -c user.name=... -c user.email=...`), and keep Claude as a `Co-Authored-By` line. Commits left with the default `Claude <noreply@anthropic.com>` author are credited to the `claude` account instead of Peter, and merge commits count for no one. Never rewrite history to fix old commits (it breaks tags and releases).
- **Say the merge method in every PR body**, in one line: "Merge: squash", or "Merge: merge commit" for a "Merge main into next" sync PR. Peter merges from the PR page and shouldn't have to look it up.
- **Merging:** PRs are squash-merged, so the commit that lands on `main` is a normal one credited to the author. The one exception is the "Merge main into next" sync PR, which goes into `next` (not `main`) with a merge commit.
