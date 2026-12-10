# custom_plugins

Your own HORTIS plugins go here: a folder with an `__init__.py`, or a single `.py` file, that
defines `PLUGIN = PluginDefinition(...)`. This folder is git-ignored (except this file), so
plugins for one platform don't end up in the shared repository.

After adding one, open Settings → Plugins and press **Look for new plugins**. See
[docs/PLUGINS.md](../docs/PLUGINS.md).
