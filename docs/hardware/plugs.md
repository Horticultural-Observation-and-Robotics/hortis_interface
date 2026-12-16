# Smart plugs

Lights, pumps and fans plug into **TP-Link Kasa or Tapo** smart plugs, which HORTIS switches over
the local network. Each plug becomes a [switch](../guide/switches.md) with a mode, a schedule and a
history.

| | |
|---|---|
| Plugs | TP-Link Kasa and Tapo plugs supported by [python-kasa](https://github.com/python-kasa/python-kasa) |
| Connects to HORTIS | the local network (Wi-Fi), by IP address |
| Account | older Kasa plugs need nothing; **Tapo and newer Kasa** plugs need your TP-Link account e-mail and password |
| HORTIS plugin | [Kasa smart plugs](../plugins/kasa.md) |

!!! photo "Photo to add: the plugs"
    The plugs with what they drive (grow lights, pump), labelled. Save as
    `docs/assets/photos/plugs.jpg`.

## Setting it up

1. Set each plug up with TP-Link's app (Wi-Fi), as usual.
2. Give each plug a **fixed address** in your router (DHCP reservation): HORTIS finds plugs by IP
   address.
3. In HORTIS, enable **Kasa smart plugs**. For Tapo or newer Kasa plugs, enter your TP-Link
   account in the plugin's secrets (they are stored readable only by HORTIS's user).
4. In the plugin's panel, press **Discover plugs** and **Add** each plug.
5. In the plugin's settings, give each plug a **name** and a **kind** (light, pump, fan...). The
   **key** becomes the switch id (`kasa.pump`): keep it once a schedule is set.

Then give the switches schedules on the Switches page. A plug switched with its own button or the
TP-Link app shows *changed outside HORTIS*, and in auto mode is put back to its schedule.

Plugs without fixed addresses that change address show *not answering*: reserve the address,
then correct it in the settings.
