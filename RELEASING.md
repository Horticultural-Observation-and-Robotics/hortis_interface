# Releasing and maintaining

For maintainers of hortis_interface. To install or update HORTIS, see
[docs/INSTALL.md](docs/INSTALL.md).

**Contents:** [Versions](#versions) · [Automatic tests](#automatic-tests) ·
[Releasing a new version](#releasing-a-new-version) · [When a release fails](#when-a-release-fails) ·
[Publishing an existing tag](#publishing-an-existing-tag) · [How the workflows work](#how-the-workflows-work)

## Versions

The version is set in one place, `__version__` in `hortis/__init__.py`. The page header shows it,
and `pyproject.toml` reads it from there.

Use [semantic versioning](https://semver.org/):

| Change | Example | Bump |
|---|---|---|
| Something outside HORTIS has to change too: a plugin written for the old plugin API, sensor firmware, a script using a removed endpoint, a supported OS or Python dropped | `ctx` methods renamed; firmware 2.0 needed | major: 1.4.2 → 2.0.0 |
| A new feature; older plugins, firmware and scripts keep working | the logbook; a new endpoint | minor: 1.4.2 → 1.5.0 |
| A fix with nothing new to learn | a race in the switch service | patch: 1.4.2 → 1.4.3 |

A database upgrade alone isn't a major change: it happens on the first start, after a backup.
Say in `CHANGES.md` if a version adds one.

The plugin API has its own number, `API_VERSION` in `hortis/plugin_api.py`. Raise it only when
plugins written for the old one would break, and that is a major HORTIS version too.

## Automatic tests

Every push to `main` and every pull request runs [`.github/workflows/tests.yml`](.github/workflows/tests.yml):

- **Lint**: pyflakes on the Python, shellcheck on the install scripts (warnings and errors), and
  a syntax check of the JavaScript.
- **Tests**: the whole pytest suite, four times: Python 3.11 and 3.13, on 64-bit ARM (the
  processor family of a Raspberry Pi 4 / 5) and on x86. HORTIS is set up as `install.sh` does it,
  with a venv and then each plugin's own install script (kasa, motion, cloud_sync), so a broken
  install script fails too, and no test is skipped for a missing dependency.

The results appear as a ✓ or ✗ next to each commit and pull request, and in the **Actions** tab.
A red ✗ means: don't pull that commit onto a Pi. Open the run to see which check failed. **Run
workflow** in the Actions tab runs it on any branch by hand.

The 3.11 jobs check the oldest Python HORTIS supports (Raspberry Pi OS Bookworm's); when the
supported range changes, change the `python` list in the workflow and `requires-python` in
`pyproject.toml` together.

## Releasing a new version

1. Change `__version__` in `hortis/__init__.py`.
2. Add a section at the top of `CHANGES.md`, headed `## x.y.z (YYYY-MM-DD)`, for the changes since
   the last release (rename `## Unreleased` if you collected them there). It becomes the release
   notes, so write it for the people who run HORTIS, including anything they must do when
   updating. Write file names in backticks, not as links: relative links break on the release
   page.
3. Commit, tag and push:
   ```bash
   git commit -am "Release vX.Y.Z"
   git tag -a vX.Y.Z -m "vX.Y.Z"
   git push && git push --tags
   ```
4. Follow the **Release** run in the Actions tab. It checks the version, runs the full tests,
   then publishes the release under **Releases**, titled "HORTIS X.Y.Z", with the CHANGES.md section
   and update instructions.
5. Update one Pi to it (docs/INSTALL.md, Updating) and check the header shows the new version.

A tag with a suffix (`v1.1.0-rc1`) makes a **pre-release** of that version, for trying it on a Pi
first. It isn't shown as the latest release. `__version__` stays `1.1.0`.

The release notes are read from `CHANGES.md` on `main` (or from the tag, if `main` has no section
for the version), so a typo fixed on `main` after tagging still reaches the release if it is
published later. Once published, edit the text on GitHub directly.

## When a release fails

The Release workflow stops, and publishes nothing, when:

- the tag doesn't match `__version__` (tag `v1.0.1`, `__version__` `1.0.0`);
- the tests fail (on any Python or processor);
- `CHANGES.md` has no `## x.y.z` section for the version.

The run in the Actions tab shows which. Fix the cause on `main`, then move the tag to the fixed
commit, which starts the release again:

```bash
git tag -fa vX.Y.Z -m "vX.Y.Z"
git push --force origin vX.Y.Z
```

Only move a tag that has no published release yet. Once a Pi may have been updated to a version,
release a new patch version instead.

If everything passes but publishing fails with a permission error, check **Settings → Actions →
General → Workflow permissions**, in the repository and the organisation: the release job asks
for `contents: write`, which an organisation policy can forbid. Then re-run the failed job.

## Publishing an existing tag

A tag pushed before the workflow existed (like `v1.0.0`), or one whose release was deleted, can
be published by hand: **Actions → Release → Run workflow**, enter the tag and run. It checks and
tests the code at that tag. For a tag that already has a release, it changes nothing.

## How the workflows work

**tests.yml** has two jobs. **lint** runs once. **test** runs four times side by side (the
"matrix": Python 3.11 / 3.13 × ARM / x86) on GitHub's machines, each starting from nothing:

1. check out the code, and install the Python version;
2. create `venv/` and install `requirements.txt`, as `install.sh` does;
3. run `hortis/plugins/kasa/install.sh`, `motion/install.sh` (clones kiichigoMotion into
   `vendor/` and installs its Python library) and `cloud_sync/install.sh`;
4. run `pytest`, listing any skipped test.

**release.yml** runs when a `v*` tag is pushed (or by hand) and has three jobs in a row:

1. **check**: the tag must look like `v1.2.3` and match `__version__`;
2. **tests**: runs tests.yml on the tagged code (the same four jobs);
3. **release**: takes the version's section of `CHANGES.md`, adds the update commands, and
   creates the GitHub release with GitHub's own token. Nothing is attached: HORTIS is installed
   from the repository, and GitHub adds the source archives itself.

Neither needs secrets. The ARM machines (`ubuntu-24.04-arm`) are free for public repositories; for
a private one, GitHub charges for them or they need a paid plan. Remove the `arm64` line from the
matrix if they aren't available.
