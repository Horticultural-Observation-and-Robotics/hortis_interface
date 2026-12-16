# Logbook

The logbook records what the sensors can't: **what people did and saw**. Topped up the tank,
replaced a probe, noticed tip burn on row 3, the pump failed overnight. Entries sit next to the
data, so a jump in a graph can be read together with its cause.

## Writing an entry

Press **Add note** in the header of any page, or **Add note about this capture** in a capture's
details.

![Adding a logbook entry](../assets/screenshots/note-dialog.png){ .screenshot }

| | |
|---|---|
| **Category** | **Observation** (something noticed), **Intervention** (something done to the crop: dosing, harvest, pruning), **Maintenance** (work on the platform), **Incident** (something went wrong) |
| **What happened** | in your own words |
| **When** | defaults to now. Set it earlier for things written down later ("the pump stopped around 3 am") |
| **Experiment** | the active one by default |
| **About** | optional: a switch, sensor node, camera or the gantry (suggested as you type), or anything else |
| **By** | optional: your name. Your browser remembers it |
| **Photos** | optional: up to 10 at a time, 25 MB each. On a phone, this can open the camera |

## Reading the logbook

The **Data** page lists the entries of the experiment shown, newest first, with:

- category filters, and a search across text, subject and author;
- **Edit**: entries can be corrected, and every earlier version is kept (*Edited once*, open it to
  see what it said before);
- **Delete**: hides the entry; **Show deleted** and **Restore** bring it back;
- **CSV** and **CSV + photos (zip)** exports.

![The logbook](../assets/screenshots/logbook.png){ .screenshot }

## Entries HORTIS writes itself

Marked **System**, by *HORTIS*, for events worth seeing next to the data:

- an E-STOP, and the motion controller's alarms (limit switch, failed homing, watchdog stop);
- the data drive getting full (warning, then critical);
- database problems: a failed write or integrity check, the file disappearing or being replaced.

The same message is written at most once every 10 minutes. Filter them out with the category
buttons.

## In the data

The logbook is part of the database (`logbook` and `logbook_photos` tables) and of every database
download. With cloud sync, entries become InfluxDB points, shown as **annotations on Grafana
graphs**, and photos are uploaded to S3. Details: [Data reference → The logbook](../DATA.md#the-logbook).
