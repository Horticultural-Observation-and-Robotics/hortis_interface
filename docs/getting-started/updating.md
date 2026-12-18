# Updating

Each version is a [release](https://github.com/Horticultural-Observation-and-Robotics/hortis_interface/releases)
with notes on what changed. Read them before updating: they say when something else must be
updated too, such as the motion controller's firmware. Which versions of kiichigo, campi and
the sensor firmware go with each HORTIS: [Compatible versions](platforms.md#compatible-versions).
To move the Pi to a release:

```bash
cd ~/repo/hortis_interface
git fetch --tags
git checkout v1.1.0                  # the release you want
sudo bash scripts/install.sh         # updates the packages and kiichigo, restarts the service
```

`git describe --tags` shows which release the Pi is on. Going back works the same way: check out
the older tag and run the install script. So far, database upgrades only add tables and columns,
which an older version ignores, so it still opens the database; the release notes will say if a
version ever changes that. The `-before-vN` backup made at each upgrade is the way back to the
database exactly as it was (see [Restoring a backup](../guide/storage.md#restoring-a-backup)).

To follow the development version instead (the newest changes, before they are released):

```bash
git checkout main && git pull && sudo bash scripts/install.sh
```

Settings and data are kept. A plugin whose settings changed shape keeps working: stored values
that no longer fit are replaced by defaults and a note is shown in Settings → Plugins.
