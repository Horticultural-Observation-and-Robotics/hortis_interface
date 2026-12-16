# Storage and backups

The database grows by about 1–2 MB a day at the default logging rates. Images grow by
100–350 MB a day with an hourly scan, and they're what fills the drive. Settings → System →
**Storage** shows what uses the space and how many days are left at the last week's image rate.

For what the data contains and how syncing and archiving work in detail, see the [Data reference](../DATA.md) and [Cloud sync and archiving](cloud-sync.md).

**Disk warnings.** Below **10 GB** free (Settings → System → Storage → *Warn below*) a yellow
banner appears on every page, red below **2 GB** (*Critical below*). It can't be dismissed: it
goes away when there's enough space again. **Recording never stops because of it**, but when the
drive is completely full, writes fail (the banner then says "Recording is failing"). The banner
tells you what to do:

1. Without cloud sync: **Set up cloud sync** with Amazon S3, so images are uploaded.
2. With cloud sync: **Archive images**. On the Data page, each experiment has an
   **Archive images** button. It shows how many of its images are on this drive and how many are
   already uploaded, offers **Download images first (zip)**, and then deletes the local copies of
   uploaded images. Before deleting each file it asks S3 for it and compares sizes; anything not
   confirmed is kept, and so is the calibration metadata. Archived images stay in their captures
   and open from S3 (through 10-minute links) as long as cloud sync is on.
3. Delete old database backups (Settings → System → Database backups) if they share the drive.

**Database backups.** Every day at 03:15 (Settings → System → Database backups) the database is
copied with SQLite's online backup (consistent while HORTIS writes), checked, and stored as
`hortis-YYYYMMDD-HHMM.db`; the last 7 daily copies are kept. If HORTIS was off at that time, the
backup runs when it starts. **Back up now** makes a manual copy (kept until you delete it), and a
copy is made automatically before any database upgrade (`…-before-v3.db`). Each backup can be
downloaded or deleted from the same panel. The default folder is `data/backups/`, which protects
against a deleted or damaged database but not against a dead drive: set the folder to another
drive for that, and use cloud sync (which also uploads a database copy every day) for an
off-site copy.

**Self-check.** At start-up and once a day HORTIS runs SQLite's integrity check, and every
minute it makes a tiny test write. Problems appear in the same banner:

| Banner | What happened | What HORTIS did |
|---|---|---|
| Recording is failing | the database can't be written (drive full, read-only, unplugged) | nothing it can do: free space or reconnect the drive |
| The database file is damaged | the integrity check found errors | kept running on it; restore a backup |
| The database file was replaced | `hortis.db` was deleted while HORTIS ran | created a new, empty database at once so recording continues |
| The database was damaged and has been replaced | `hortis.db` couldn't be opened at start-up | kept it as `hortis.db.damaged-<time>`, started a new, empty one |
| Database backup failed / No recent database backup | see the message (folder missing, no permission, drive full) | keeps trying every day |

The last two kinds can be dismissed once you've dealt with them.

## Restoring a backup

A restore replaces the database with a backup: everything recorded after that backup is not in
it (the image files stay on disk, but captures after the backup are no longer listed).

```bash
sudo systemctl stop hortis
cd ~/repo/hortis_interface/data                 # or your HORTIS_DATA_DIR
mv hortis.db hortis.db.replaced-$(date +%Y%m%d-%H%M)   # keep the current file, just in case
rm -f hortis.db-wal hortis.db-shm
cp backups/hortis-20261216-0315.db hortis.db     # the backup you chose
sudo systemctl start hortis
```

To use a downloaded backup, copy it to the Pi first (e.g. `scp`). A backup from an older HORTIS
version is upgraded automatically when HORTIS starts. To look inside a backup without
restoring it, open it with DB Browser for SQLite or Python's `sqlite3`.
