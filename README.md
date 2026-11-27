# nanoleaf-usb

Control a **Nanoleaf PC Screen Mirror Lightstrip** (model NL82K2, USB `37fa:8202`)
from the command line or from Python. It works on Windows and Linux without the Nanoleaf app.

It uses Nanoleaf's [published USB protocol](https://nanoleaf.atlassian.net/wiki/spaces/nlapid/pages/2615574530/Nanoleaf+USB+Lightstrip+Communication+Protocol),
with one correction: the strip expects colours in **G,R,B** order, not RGB.

## Install

### Windows

1. Install Python from <https://www.python.org/downloads/>. On the first installer screen,
   tick **"Add python.exe to PATH"**.
2. **Quit the Nanoleaf Desktop app.** Right-click its tray icon and choose Quit. If both
   programs drive the strip at once, they fight over it.
3. Open **Command Prompt** and run:

   ```
   pip install https://github.com/The-Doolittle/nanoleaf-usb/archive/refs/heads/main.zip
   ```

   To update later, run the same command with `--upgrade` added.

### Linux

```
git clone https://github.com/The-Doolittle/nanoleaf-usb
cd nanoleaf-usb
sudo cp linux/99-nanoleaf.rules /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger --action=add --subsystem-match=hidraw
./nanoleaf.py info
```

This needs nothing beyond the Python standard library. Alternatively, run `pip install .` to get a `nanoleaf` command.

## Usage

```
nanoleaf info                    # model, firmware, zone count, power, brightness
nanoleaf on | off
nanoleaf brightness 128          # 0-255
nanoleaf color warm              # name, hex (ff8800) or r,g,b (255,136,0)
nanoleaf color blue --hold       # keep resending so the strip doesn't revert
nanoleaf zones red white blue    # pattern repeated along the strip
nanoleaf effect rainbow          # rainbow | cycle | breathe | chase | fire  (Ctrl-C stops)
nanoleaf buttons                 # show presses of the strip's physical buttons
```

Colour names: red, green, blue, white, warm, purple, orange, cyan, magenta, yellow, pink, off.

On Linux, run `./nanoleaf.py` from the repo in place of `nanoleaf`.

## From Python

```python
import nanoleaf

with nanoleaf.Strip() as s:
    n = s.zones()                       # 75 on the NL82K2
    leds = [(0, 0, 0)] * n
    leds[0] = (255, 255, 255)           # zone 0 = the end nearest the USB plug
    leds[n - 1] = (0, 0, 255)           # far end
    s.set_colors(leds)
```

Every update sends all zones at once, and the strip handles dozens of updates a second.
Each zone can be a different colour.

## Notes

- If the PC stops sending anything, the strip falls back to its built-in scenes after a
  while. Its power and scene buttons work normally then.
- `effect` and `color --hold` keep the strip under PC control by streaming continuously.
- Only one program should drive the strip at a time.

## License

MIT
