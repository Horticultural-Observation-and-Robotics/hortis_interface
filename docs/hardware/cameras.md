# Cameras (campi)

Each camera is served by **[campi](https://github.com/mohas95/campi_server)**, a camera server
that turns a Raspberry Pi and a camera into a reliable, scriptable camera on the network: a live
view, settings in a web page, and a data API that returns synchronised captures with metadata and
lens calibration. HORTIS uses that API at every capture event.

| | |
|---|---|
| Computer | a Raspberry Pi (or any Debian-based Linux computer) per camera |
| Cameras | USB webcams (V4L2), and Luxonis OAK cameras (DepthAI v3) with pipelines such as colour + aligned depth in millimetres (`rgbd`) |
| Connects to HORTIS | the network: HORTIS calls `GET /capture?format=zip&streams=...` |
| Version | **campi 1.x** (the Cameras panel warns about another major version): see [Compatible versions](../getting-started/platforms.md#compatible-versions) |
| Documentation | the [campi documentation](https://mohas95.github.io/campi_server/) (install, cameras, API) |
| HORTIS plugin | [Cameras (campi)](../plugins/camera.md) |

!!! photo "Photo to add: a camera on the gantry"
    The camera Pi and camera mounted on the gantry, looking down at the crop. Save as
    `docs/assets/photos/camera.jpg`.

## Setting it up

1. Install campi on the camera's Pi (see its README); it starts on boot and serves on port 5000.
2. Open `http://<camera pi>:5000`, pick the camera and its pipeline (e.g. `rgbd` for an OAK
   camera), and press **Configure**.
3. In HORTIS, add the camera to the Cameras plugin's settings: its **key** (`top`), **campi URL**
   (`http://192.168.1.241:5000`) and **streams** (`rgb,depth`, or empty for campi's default). See
   [Cameras (guide)](../guide/cameras.md).

Give the camera Pi a fixed address in your router. Its live view on the HORTIS dashboard comes
straight from campi, so it doesn't load the HORTIS Pi.
