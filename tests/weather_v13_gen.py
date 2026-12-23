#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Gate N1: examples/weather.py on the V1.3 with the companion, its network code unchanged.
# Writes tests/_gen/weather_v13.py: weather.py with two non-network changes, so that nothing is
# written to the V1.3's card (weather.py would store its settings there, WiFi password in clear):
#   - settings in /ram/weather.json, pre-filled (place, style; the WiFi is already up through
#     the companion, so weather.py never calls connect() and the stored credentials stay);
#   - mount_sd() reports no card.
# Run: tests/board_run.py tests/_gen/weather_v13.py
import json
import os
import sys

# weather.py of copper-and-code-mcu-boards: the path given, or that repository next to this one
HERE = os.path.dirname(os.path.abspath(__file__))
src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    HERE, "..", "..", "copper-and-code-mcu-boards", "main", "examples", "weather.py")
s = open(src).read()
old_files = 'FILES = ("/sd/weather.json", "/weather.json")'
old_mount = '        if "sd" not in os.listdir("/"):\n            os.mount(machine.SDCard(**SD_PINS), "/sd")\n        sd_ok = True'
assert old_files in s and old_mount in s, "weather.py changed: update this generator"
s = s.replace(old_files, 'FILES = ("/ram/weather.json",)  # gate N1 on the V1.3: not on the card')
s = s.replace(old_mount, '        raise OSError("gate N1 on the V1.3: the card is not used")')
cfg = {"ssid": "(companion)", "password": "", "place": "Roma", "lat": 41.89, "lon": 12.49,
       "theme": 0, "unit": 0, "wind": 0, "refresh": 0, "lang": 0}
pre = "with open('/ram/weather.json', 'w') as _f:\n    _f.write(%r)\n" % json.dumps(cfg)
out = os.path.join(HERE, "_gen", "weather_v13.py")
os.makedirs(os.path.dirname(out), exist_ok=True)
open(out, "w").write(pre + s)
print(out)
