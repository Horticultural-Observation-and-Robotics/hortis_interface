# Cloud sync and archiving

The **Cloud sync** plugin copies what HORTIS records off the Pi, to two optional targets:

| Target | Gets | For |
|---|---|---|
| **InfluxDB 3** | sensor readings, switch changes, one point per capture, logbook entries | Grafana dashboards, watching the farm remotely, logbook annotations on graphs |
| **Amazon S3** | images and their metadata, logbook photos, a copy of the database every day | an off-site copy, sharing images, freeing space on the Pi |

The local database stays the source of truth: sync only copies. It is incremental: each round
sends what is new since the last one, so after a network outage or a reboot it continues where it
stopped, a batch at a time.

## Setting it up

1. Install its packages: the plugin card's **Install / update** (or `install.sh --with-cloud`).
2. In its settings:
   - **InfluxDB:** turn on **Send readings to InfluxDB**, and set the database name, the
     InfluxDB URL and a token that can write to it.
   - **Amazon S3:** turn on **Upload images to S3**, and set the bucket, a folder in it (prefix),
     the region, and an access key. An IAM user allowed only `s3:PutObject` and `s3:GetObject`
     on the bucket is enough (add `s3:ListBucket` for clearer archiving reports).
3. Enable the plugin. Its card shows what is waiting to be sent, and any error.

Keys are stored as secrets (readable only by HORTIS's user) and never shown again.

## In InfluxDB

| Measurement | One point per | Tags |
|---|---|---|
| `environment`, `nutrient_solution`, `pose` | reading | `device_id` (the node's hostname), `source`, `experiment_id` |
| `switch` | switch change | `switch_id`, `source`, `experiment_id` |
| `capture` | finished capture: its id, image paths, and the values taken with it | `experiment_id`, `trigger`, `status`, `run_id`, `waypoint` |
| `logbook` | logbook entry (for Grafana annotations; filter on `deleted = 0`) | `entry_id`, `category`, `source`, `experiment_id` |

Each capture point carries its `capture_id` and image paths, which lead to the images on S3 or on
the Pi. Field names, example queries and how edits of logbook entries are handled:
[Data reference → Cloud sync](../DATA.md#cloud-sync).

## Archiving images

Images are what fills the drive. Once they are on S3, **Archive images** (on an experiment's row,
Data page) deletes their local copies:

1. It shows how many of the experiment's images are on the Pi, and how many are already uploaded.
2. **Download images first (zip)** if you also want a copy outside S3.
3. **Delete N local copies**: before deleting each file, HORTIS asks S3 for it and compares the
   size. Anything not confirmed is kept, and so is the calibration metadata.

Archived images stay listed in their captures and open from S3 (through short-lived links) as
long as cloud sync is on. Images not uploaded yet are kept: archive again later. Details:
[Data reference → Archiving images](../DATA.md#archiving-images).
