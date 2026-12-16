# Developers

For extending or changing HORTIS.

| Page | Read it to |
|---|---|
| [Writing plugins](../PLUGINS.md) | add support for new hardware or features, with a complete example |
| [HTTP API](../API.md) | script the platform over HTTP, or build another client |
| [Data reference](../DATA.md) | know every table, file and sync format, with analysis recipes |
| [Architecture](../ARCHITECTURE.md) | understand how the parts fit together before changing the code |
| [Moving from chip_interface](../MIGRATION.md) | migrate an installation of the previous interface |
| [Releasing](releasing.md) | publish a new version (maintainers) |

## Running the tests

On the Pi (or any development machine with HORTIS installed):

```bash
cd ~/repo/hortis_interface
venv/bin/pip install pytest
venv/bin/python -m pytest
```

The suite runs the real plugin manager, switch engine, capture service and web API in temporary
folders. The motion plugin is tested through the real `kiichigo.Controller` against a fake
controller; the motion and cloud sync tests are skipped unless those plugins' packages are
installed. On GitHub, every push and pull request runs the whole suite on 64-bit ARM and x86 with
Python 3.11 and 3.13 (see [Releasing](releasing.md#automatic-tests)).

## The documentation

This site is built from the repository's `docs/` folder with
[Material for MkDocs](https://squidfunk.github.io/mkdocs-material/). To preview a change:

```bash
venv/bin/pip install -r docs/requirements.txt
venv/bin/python scripts/gen_plugin_docs.py     # the plugin pages, generated from the plugins
venv/bin/mkdocs serve                          # http://127.0.0.1:8000, reloads as you edit
```

The plugin pages under `docs/plugins/` (except `index.md`) are generated: change the plugin's
settings or description instead, and run the script. A pull request fails if they are out of date.
Publishing is automatic (see [Releasing](releasing.md#documentation-site)).
