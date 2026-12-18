"""
HORTIS interface: the control and data hub of the HORTIS platform
(Horticulture Observation and Robotics Testbed for Intelligent Systems).

A Flask web application with a plugin system. Plugins connect the hardware (smart plugs, MQTT
sensor nodes, the kiichigo motion controller, the campi camera server, ...) to a small set of
shared core services:

    switches     lights, pumps, fans: manual control, weekly schedules, logging
    capture      synchronised data capture (sensors + images + pose) into one capture event
    database     SQLite store for experiments, readings, switch events, captures and images
    mqtt         one shared broker connection for every plugin
    events       live updates to the web page (Socket.IO)

See README.md for an overview and docs/ARCHITECTURE.md for how the parts fit together.
"""

__version__ = "1.1.1"
