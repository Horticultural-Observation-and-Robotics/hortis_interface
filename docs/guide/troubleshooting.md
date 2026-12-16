# Troubleshooting

| Symptom | Check |
|---|---|
| Page loads but nothing updates live; "Reconnecting" in the header | The browser lost the Socket.IO connection: network, or the server restarted. It reconnects by itself. |
| MQTT shows "connecting" forever | Broker address and port in Settings → System; `mosquitto_sub -h <broker> -t '#'` from the Pi; Mosquitto's `listener` line. |
| A sensor panel says "stale" | The node stopped publishing: power, Wi-Fi, or its broker address. Its USB console prints the JSON every second. |
| A switch says "not answering" | The plug's IP changed (reserve it in the router), it's unplugged, or it needs TP-Link credentials. |
| Motion: "no INFO reply" | Wrong port, firmware not running, or another program (a kiichigo example, a serial monitor) has the port open. |
| Motion: "not homed" / `NOT_HOMED` | Home first. Disabling the motors forgets homing (the axes can be pushed by hand). |
| Camera: "camera server not reachable" | campi's URL, and that campi is running (`systemctl status campi` on the camera Pi). |
| A plugin shows an error | Settings → Plugins shows it, Settings → Log has the traceback. Fix the setting and press Restart. |
| A yellow or red banner on every page | Read it: it says what's wrong and has buttons for the fix (see [Storage and backups](storage.md)). |
| A plugin can't be enabled: "... is missing" | Press its **Install / update** button and read the output under it. |
| Install buttons are greyed out | Another plugin's install is running, the plugin is enabled (Uninstall), or the script needs root without passwordless sudo (the card says which and shows the command). |
