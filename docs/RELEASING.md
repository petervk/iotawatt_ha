# Releasing

Peter publishes every release himself. Agents prepare everything up to the **Publish** button.

## When to release

Only when something changes for users (a fix, a feature, a new supported Home Assistant version). Docs, CI and test-only changes don't get a release of their own; they go out with the next one, so users aren't asked to update for nothing.

## Before releasing

1. Set the `version` in `custom_components/iotawatt/manifest.json` in a small release-prep PR, and merge it before publishing. Feature and fix PRs leave it alone, so it only changes when Peter is about to release. Plain SemVer: a major number only when the minimum Home Assistant in `hacs.json` is raised, a minor number for new features, ports and removed entities, a patch number for fixes only. The **Release check** workflow fails if the tag and this version differ, so a forgotten bump is caught.
2. Remove any "not released yet" note from `README.md` or `docs/`.
3. List every PR merged since the last release tag (`git log <last tag>..main`). The notes must cover all of them.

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
