# Cameras

Cameras are served by **campi**, a camera server that runs on its own Raspberry Pi with a USB
webcam or a Luxonis OAK camera. HORTIS asks each campi server for images at every capture event,
and shows their live views. Setting up the hardware: [Cameras (campi)](../hardware/cameras.md).

## Adding a camera

In **Settings → Plugins → Cameras (campi) → Settings**, add a row per camera server:

| Column | |
|---|---|
| **Key** | a short id, e.g. `top`. Images are named after it (`top_rgb.png`) and it is the capture provider's name (`camera.top`): keep it once you have data |
| **Name** | shown on the page, e.g. "Top camera" |
| **campi URL** | e.g. `http://192.168.1.241:5000` |
| **Streams** | what each capture saves: empty for campi's default, or e.g. `rgb,depth` for an OAK camera's colour and depth |
| **Live view stream** | the stream shown live (empty: the default) |

The dashboard panel then shows each camera's live view (straight from campi, so it doesn't load
the HORTIS Pi) and whether it is reachable.

## What a capture saves

For each camera, a capture asks campi for the chosen streams **from the same moment** and saves
them in the capture's folder:

| File | Content |
|---|---|
| `<camera>_<stream>.png` | colour: 8-bit PNG. **Depth: 16-bit PNG in millimetres** (0 = no data) |
| `<camera>_metadata.json` | campi's metadata: times, camera, and the **lens calibration** |

The calibration is saved with every capture, so each image carries the calibration that applied
when it was taken. Images open from the capture on the Data page. Reading them in Python without
losing the 16 bits: [Data reference → Image files](../DATA.md#image-files).

If campi is reconnecting to its camera, HORTIS retries a few times (**Retries**, **Retry delay**),
then records the error for that camera; the rest of the capture is kept.
