# Hardware

The devices of a HORTIS platform and how they connect to HORTIS. Each page covers what the device
is, what it needs, how to set it up for HORTIS, and where its own documentation is.

| Device | Connects by | Page | Plugin |
|---|---|---|---|
| The computer running HORTIS | | [Supported platforms](../getting-started/platforms.md) | |
| Environment sensor node (atmino) | Wi-Fi, MQTT | [Atmino](atmino.md) | `atmino` |
| Nutrient tank node (nutrino) | Wi-Fi, MQTT | [Nutrino](nutrino.md) | `nutrino` |
| Gantry with the kiichigo controller | USB | [Motion platform](gantry.md) | `motion` |
| Camera Pi with campi | network (HTTP) | [Cameras](cameras.md) | `camera` |
| Smart plugs for lights, pumps, fans | network | [Smart plugs](plugs.md) | `kasa` |
| MQTT broker (software) | network | [MQTT broker](mqtt-broker.md) | (system) |

```mermaid
flowchart LR
    atmino["atmino nodes"] -- Wi-Fi --> broker(("MQTT broker"))
    nutrino["nutrino nodes"] -- Wi-Fi --> broker
    broker --> hortis["HORTIS Pi"]
    plugs["Kasa / Tapo plugs"] <-- LAN --> hortis
    gantry["kiichigo controller"] <-- USB --> hortis
    campi["camera Pi (campi)"] <-- LAN --> hortis
```

Everything is on the same local network as the HORTIS Pi, except the gantry, which is plugged into
it by USB. Give the plugs, camera Pis and sensor nodes **fixed addresses** in your router (DHCP
reservations), so they keep the address HORTIS knows them by.

!!! photo "Photo to add: the whole platform"
    The complete HORTIS platform, with the grow area, gantry, nodes and the HORTIS Pi labelled.
    Save it as `docs/assets/photos/platform.jpg` and put it here:
    `![The HORTIS platform](../assets/photos/platform.jpg)`.
