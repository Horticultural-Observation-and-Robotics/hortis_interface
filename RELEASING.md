# Releasing and maintaining

For maintainers of hortis_interface. To install or update HORTIS, see
the [installation guide](https://horticultural-observation-and-robotics.github.io/hortis_interface/latest/getting-started/install/).

**Contents:** [Versions](#versions) · [Versions of the other projects](#versions-of-the-other-projects) · [Automatic tests](#automatic-tests) ·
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

## Versions of the other projects

HORTIS works with four projects that have their own releases. Each HORTIS release states which
versions it works with, in the [Compatible versions](https://horticultural-observation-and-robotics.github.io/hortis_interface/latest/getting-started/platforms/#compatible-versions)
table (`docs/getting-started/platforms.md`), and its release notes repeat it.

| Project | How HORTIS depends on it | Where its version is set |
|---|---|---|
| **kiichigo** | HORTIS installs its Python library | `hortis/plugins/motion/KIICHIGO_VERSION`: install.sh, the Install / update button and the CI install that tag (`v` + the version). The motion panel warns about another major version. |
| **campi** | its HTTP API, over the network | `CAMPI_MAJOR` in `hortis/plugins/camera/__init__.py`: the cameras panel warns about another major version. |
| **atmino**, **nutrino** | their MQTT topics and messages | nothing to pin: the plugins read every message layout since 0.2.0. |

**When kiichigo releases a new version:**

- **Same major version** (2.0.0 → 2.1.0): nothing has to change, HORTIS keeps working. To make new
  installs use it, write the new version in `KIICHIGO_VERSION` and in the table, and push: the
  tests then run against it on every push. Say so in CHANGES.md ("installs kiichigo 2.1.0").
- **New major version** (3.0.0): its library API or protocol changed. Update the motion plugin
  (and `tests/fake_kiichigo.py`, the fake controller the tests use) for it, then move
  `KIICHIGO_VERSION` and the table, in a new minor or major HORTIS version. Users must then flash
  the new firmware too: say so in CHANGES.md.

`tests/test_dependencies.py` checks that `KIICHIGO_VERSION`, the docs table and the warnings
agree, so the two can't drift apart.

**When campi or the sensor firmware change their API or messages:** update the plugin, the
table and the release notes' "Works with" line (in `.github/workflows/release.yml`) together.

## Automatic tests

Every push to `main` and every pull request runs [`.github/workflows/tests.yml`](https://github.com/Horticultural-Observation-and-Robotics/hortis_interface/blob/main/.github/workflows/tests.yml):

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

1. Change `__version__` in `hortis/__init__.py`. Check the
   [versions of the other projects](#versions-of-the-other-projects): the table and
   `KIICHIGO_VERSION` should name the versions you tested this release with.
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
5. Update one Pi to it ([Updating](https://horticultural-observation-and-robotics.github.io/hortis_interface/latest/getting-started/updating/)) and check the header shows the new version.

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

**release.yml** runs when a `v*` tag is pushed (or by hand) and has four jobs in a row:

1. **check**: the tag must look like `v1.2.3` and match `__version__`;
2. **tests**: runs tests.yml on the tagged code (the same four jobs);
3. **release**: takes the version's section of `CHANGES.md`, adds the update commands, and
   creates the GitHub release with GitHub's own token. Nothing is attached: HORTIS is installed
   from the repository, and GitHub adds the source archives itself;
4. **docs**: publishes this version's documentation (see below). Skipped for pre-releases.

Neither needs secrets. The ARM machines (`ubuntu-24.04-arm`) are free for public repositories; for
a private one, GitHub charges for them or they need a paid plan. Remove the `arm64` line from the
matrix if they aren't available.

## Documentation site

The documentation at
<https://horticultural-observation-and-robotics.github.io/hortis_interface/> is built from
`docs/` and `mkdocs.yml` on `main`, with [Material for MkDocs](https://squidfunk.github.io/mkdocs-material/),
and versioned with [mike](https://github.com/jimporter/mike). Nobody edits the `gh-pages`
branch: the workflows write it, one folder per version.

| Version in the site's menu | What it is | Updated by |
|---|---|---|
| `1.0`, `1.1`, … | the docs as they were at that release (patch releases update their `X.Y`) | release.yml, **docs** job |
| `latest` | an alias for the newest release; the site's address opens it | release.yml, **docs** job |
| `dev` | `main` as it is now, including changes not released yet | docs.yml, every push to `main` |

**docs.yml** runs on every pull request and every push to `main`. It installs HORTIS and
`docs/requirements.txt`, checks that the generated plugin pages are up to date
(`scripts/gen_plugin_docs.py --check`) and builds the site with `mkdocs build --strict`, so a
broken link or a missing image fails the check. On `main` it then publishes `dev`. Run it by hand
(**Actions → Docs → Run workflow**) with a version, such as `1.0`, to publish the docs of an
existing tag: for example a release made before the site existed, or after fixing its docs.

### Turning the site on (once)

1. Push `main` with the docs, and let docs.yml run once: it creates the `gh-pages` branch.
2. In the repository, **Settings → Pages**: Source **Deploy from a branch**, branch
   **gh-pages**, folder **/ (root)**. Save. The site appears a minute later.
3. Publish the current release: **Actions → Docs → Run workflow**, ref `v1.0.0`, version
   `1.0`, latest ticked. This makes `latest` point to it, and the site's address open it. If the
   `v1.0.0` tag was pushed before the docs were added, it has no `mkdocs.yml`: use ref `main`
   instead. From the next release on, release.yml does this by itself.

Until a release is published, the address opens nothing: open `…/hortis_interface/dev/`.

### Previewing and checking locally

```bash
venv/bin/pip install -r docs/requirements.txt
venv/bin/python scripts/gen_plugin_docs.py           # rewrite the plugin pages
NO_MKDOCS_2_WARNING=1 venv/bin/mkdocs serve          # http://127.0.0.1:8000
NO_MKDOCS_2_WARNING=1 venv/bin/mkdocs build --strict # what the check runs
```

Writing the pages:

- Files outside `docs/` (`CHANGES.md`, `RELEASING.md`) are included with `--8<--`, so they are
  written once. Their links must work both on GitHub and on the site: link to files outside
  `docs/` with a full GitHub URL.
- `docs/INSTALL.md` only says where each section moved, so old links keep working. Don't add to it.
- Screenshots are in `docs/assets/screenshots/`, taken at 1280 × 820 from a demo setup.
  Photos go in `docs/assets/photos/`; each `!!! photo` box names the file it is waiting for.
  When you add the photo, replace the box with `![…](../assets/photos/name.jpg)`.
- `NO_MKDOCS_2_WARNING=1` hides a notice Material prints about MkDocs 2.

### Keeping the site maintainable

Material for MkDocs is in maintenance mode (security and bug fixes until May 2027). Its
authors' successor, [Zensical](https://zensical.org/), reads the same `mkdocs.yml` and has a
version of mike. So the site uses only Material's own features and the `pymdownx` extensions: no
extra MkDocs plugins and no hooks. When moving to Zensical, change `docs/requirements.txt` and
the build commands in docs.yml and release.yml; the pages should not need to change.
