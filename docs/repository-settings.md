# Repository settings

The GitHub settings are part of the project baseline and should match this
document.

## Project name and description

- Display name: **Bosch/Buderus Home Comfort**, formerly Bosch/Buderus Heating.
- Repository: `SoftwareSchmied/ha-bosch-buderus-heating`.
- Home Assistant domain and component folder: `bosch_buderus_heating`.
- HACS archive: `bosch_buderus_heating.zip`.
- GitHub description:

  > Home Assistant integration for Bosch, Buderus, IVT, Junkers, Nefit, Worcester, e.l.m. leblanc and Vulcano heat pumps, boilers and hot water – cloud (MyBuderus, HomeCom Easy, IVT Anywhere II) and local. K30/K40/K40RF, MX300/MX400, KM200/KM100/KM50, IP inside, MB LAN 2, TC100.2, CT200. COP, defrosts, schedules, holidays.

- GitHub topics: `bosch`, `buderus`, `ct200`, `easycontrol`, `elm-leblanc`, `hacs`, `hacs-integration`, `heat-pump`, `heating`, `home-assistant`, `home-assistant-integration`, `homeassistant`, `ivt`, `junkers`, `k40`, `km200`, `mx400`, `nefit`, `vulcano`, `worcester`.

The description and the topics are updated directly in GitHub; this list
shows their state on 2026-12-08. From 0.9.3 on the description carries no
status label for the project and names the cloud and the local access (see
the
[wording amendment](adr/0001-project-identity-and-license.md#wording-amendment-2026-11-30)).
The display-name change
is included in stable 0.8.2, following its introduction in Beta.7. The repository,
URLs, domain and archive name remain unchanged. See
[Project identity](adr/0001-project-identity-and-license.md#display-name-amendment-2026-10-25).

## Main branch

- Changes go through pull requests.
- Required checks: `frontend`, `quality`, `compatibility`, `minimum-version`,
  `dependency-audit`, `hassfest`, `hacs`, and `analyze`. These are all CI and
  CodeQL jobs, including the browser tests and both older Home Assistant
  versions.
- Independently of these settings, the tag-triggered release workflow runs
  the browser tests, both older Home Assistant versions and the source checks
  again, and publishes only when all of them pass. These jobs run in parallel.
  Each full test suite runs in four parts side by side (`pytest --shard 1/4`
  to `4/4`), each part with `pytest-xdist` (`-n auto`), and one job
  combines the coverage of the parts and applies the threshold.
- In CI, the job named after each required check judges the parts of its
  suite. When a change touches only documentation (including the
  documentation site and the README banner below `website/`), GitHub forms
  or test files that check documentation alone (listed in
  `scripts/ci_changes.py`), the full suites do not run; the tests that read
  documentation run instead, with formatting and lint, and the required
  checks pass with them. A change of any other test file, of the
  integration, of a workflow, of `pyproject.toml` or of the change check
  itself runs the full suites. A pull request compares with its target
  branch. A push to `main` always runs the full suites. A push to a work
  branch compares with the last commit of that branch whose CI run passed,
  so a push of documentation alone after a cancelled or failed run still
  tests the code before it; without such a commit, or when GitHub cannot
  be asked, the full checks of the work branch run. A push to a work branch runs the quality
  checks; the older Home Assistant versions and the browser tests run for
  the pull request and on `main`.
- Branches must be current before merging.
- Review conversations must be resolved.
- Force pushes and branch deletion are disabled.
- Linear history is required.

## Scheduled checks

- Once a week the specification watch (`.github/workflows/spec-watch.yml`)
  compares the pinned API specifications (`scripts/api_spec/PIN.json`) with
  the published ones and opens an issue when a file differs, is missing or
  cannot be read. An open issue gets a comment only for a published state it
  does not name yet; a failed download or comparison fails the run. It only
  reads the repository and is no required check.

## Pull requests

- Squash merge is the only enabled merge method.
- Head branches are deleted after merge.
- CODEOWNERS assigns the repository to `@SoftwareSchmied`.

## Security

- Secret scanning and push protection are enabled.
- Dependabot alerts and security updates are enabled.
- CodeQL and `pip-audit` run in CI.
- Private vulnerability reporting is enabled.
- Third-party actions are pinned to full commit hashes and updated by
  Dependabot.
