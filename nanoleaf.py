#!/usr/bin/env python3
"""Control a Nanoleaf PC Screen Mirror Lightstrip (USB 37fa:8202) on Linux and Windows.

Speaks Nanoleaf's published USB TLV protocol:
  message  = [type:1][length:2 big-endian][payload]; responses use type 0x80|request
  messages are split across 64-byte HID reports (no report IDs)
  colours go on the wire in G,R,B order (the docs say RGB, the hardware disagrees)
  zone 0 is the end nearest the USB plug

Backends:
  Linux   - talks to /dev/hidrawN directly, standard library only
  Windows - uses the `hidapi` package (pip install hidapi); no driver install needed
  Set NANOLEAF_BACKEND=hidapi to force hidapi on Linux too.
"""
import argparse, colorsys, glob, math, os, sys, time

VID, PID = 0x37FA, 0x8202
REPORT = 64

CMD_SET_RGB, CMD_GET_ZONES = 0x02, 0x03
CMD_GET_POWER, CMD_SET_POWER = 0x06, 0x07
CMD_GET_BRIGHT, CMD_SET_BRIGHT = 0x08, 0x09
CMD_GET_FW, CMD_GET_MODEL = 0x0A, 0x0C
EVT_BUTTON = 0x85


# ---------------------------------------------------------------- transports
# Each transport: write(report: 64 bytes), read(timeout_s or None) -> bytes | None, close()

class HidrawTransport:
    """Linux /dev/hidrawN, no dependencies."""

    def __init__(self, path):
        self.name = path
        try:
            self.fd = os.open(path, os.O_RDWR)
        except PermissionError:
            sys.exit(f"No permission for {path}. Install the udev rule: see README.md.")

    @staticmethod
    def find():
        for dev in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
            try:
                with open(f"{dev}/device/uevent") as f:
                    if f"HID_ID=0003:{VID:08X}:{PID:08X}" in f.read():
                        return "/dev/" + os.path.basename(dev)
            except OSError:
                pass
        return None

    def write(self, report):
        os.write(self.fd, b"\0" + report)  # leading 0 = "no report ID"

    def read(self, timeout):
        import select
        r, _, _ = select.select([self.fd], [], [], timeout)
        return os.read(self.fd, REPORT) if r else None

    def close(self):
        os.close(self.fd)


class HidapiTransport:
    """Cross-platform via the `hidapi` package (Windows, macOS, Linux)."""

    def __init__(self):
        try:
            if sys.platform.startswith("linux"):
                import hidraw as hid  # hidapi's hidraw build; its default `hid` uses libusb on Linux
            else:
                import hid
        except ImportError:
            sys.exit("Missing dependency. Run:  pip install hidapi")
        devs = hid.enumerate(VID, PID)
        if not devs:
            sys.exit("Nanoleaf strip (37fa:8202) not found. Is it plugged in?")
        self.dev = hid.device()
        try:
            self.dev.open_path(devs[0]["path"])
        except OSError as e:
            sys.exit(f"Could not open the strip ({e}). Is the Nanoleaf app running? Quit it and retry.")
        self.name = devs[0]["path"].decode(errors="replace")

    def write(self, report):
        self.dev.write(b"\0" + report)

    def read(self, timeout):
        if timeout is None:            # block, but wake regularly so Ctrl-C works on Windows
            while True:
                data = self.dev.read(REPORT, 500)
                if data:
                    return bytes(data)
        data = self.dev.read(REPORT, max(1, int(timeout * 1000)))
        return bytes(data) if data else None

    def close(self):
        self.dev.close()


def open_transport(path=None):
    if path:
        return HidrawTransport(path)
    if sys.platform.startswith("linux") and os.environ.get("NANOLEAF_BACKEND") != "hidapi":
        found = HidrawTransport.find()
        if not found:
            sys.exit("Nanoleaf strip (37fa:8202) not found. Is it plugged in?")
        return HidrawTransport(found)
    return HidapiTransport()


# ---------------------------------------------------------------- protocol

class Strip:
    def __init__(self, path=None):
        self.t = open_transport(path)
        self.path = self.t.name
        self._zones = None

    def close(self):
        self.t.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _send(self, mtype, payload=b""):
        msg = bytes([mtype]) + len(payload).to_bytes(2, "big") + bytes(payload)
        for i in range(0, len(msg), REPORT):
            self.t.write(msg[i:i + REPORT].ljust(REPORT, b"\0"))

    def _read(self, timeout=1.0):
        data = self.t.read(timeout)
        if not data:
            return None
        mtype, length = data[0], int.from_bytes(data[1:3], "big")
        return mtype, data[3:3 + length]

    def request(self, mtype, payload=b"", timeout=1.0):
        self._send(mtype, payload)
        deadline = time.time() + timeout
        while (left := deadline - time.time()) > 0:
            resp = self._read(left)
            if resp is None:
                break
            if resp[0] == (0x80 | mtype):
                if resp[1] and resp[1][0] != 0:
                    raise RuntimeError(f"device returned error for cmd 0x{mtype:02x}")
                return resp[1][1:]
            # ignore unrelated messages (e.g. button events)
        raise TimeoutError(f"no response to cmd 0x{mtype:02x}")

    # --- queries ---
    def zones(self):
        if self._zones is None:
            self._zones = self.request(CMD_GET_ZONES)[0]
        return self._zones

    def power(self):        return bool(self.request(CMD_GET_POWER)[0])
    def brightness(self):   return self.request(CMD_GET_BRIGHT)[0]
    def model(self):        return self.request(CMD_GET_MODEL).decode(errors="replace")

    def firmware(self):
        v = self.request(CMD_GET_FW)[0]
        return f"{v >> 4}.{v & 0xF}"

    # --- setters ---
    def set_power(self, on):        self.request(CMD_SET_POWER, [1 if on else 0])
    def set_brightness(self, b):    self.request(CMD_SET_BRIGHT, [max(0, min(255, int(b)))])

    def set_colors(self, colors, wait=True):
        """colors: list of (r, g, b), one per zone, zone 0 nearest the plug."""
        payload = bytes(max(0, min(255, int(c))) for (r, g, b) in colors for c in (g, r, b))
        if wait:
            self.request(CMD_SET_RGB, payload)
        else:
            self._send(CMD_SET_RGB, payload)
            while self._read(0.001) is not None:  # drain responses
                pass

    def fill(self, rgb):
        self.set_colors([rgb] * self.zones())


# ---------------------------------------------------------------- helpers & effects

NAMED = {"red": "ff0000", "green": "00ff00", "blue": "0000ff", "white": "ffffff",
         "warm": "ff9a3c", "purple": "8000ff", "orange": "ff4000", "cyan": "00ffff",
         "magenta": "ff00ff", "yellow": "ffc000", "pink": "ff4080", "off": "000000"}


def parse_color(s):
    s = s.lstrip("#")
    if "," in s:
        return tuple(int(x) for x in s.split(","))
    s = NAMED.get(s.lower(), s)
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


def hsv(h, s=1.0, v=1.0):
    return tuple(int(c * 255) for c in colorsys.hsv_to_rgb(h % 1.0, s, v))


def hold(strip, frame_fn, fps):
    """Keep streaming frames (also keeps the strip out of offline mode). Ctrl-C to stop."""
    n, t0 = strip.zones(), time.time()
    try:
        while True:
            strip.set_colors(frame_fn(time.time() - t0, n), wait=False)
            time.sleep(1 / fps)
    except KeyboardInterrupt:
        print()


EFFECTS = {
    "rainbow": lambda t, n: [hsv(i / n + t * 0.2) for i in range(n)],
    "cycle":   lambda t, n: [hsv(t * 0.1)] * n,
    "breathe": lambda t, n: [hsv(0.75, 1, 0.1 + 0.9 * (0.5 - 0.5 * math.cos(t * 2)))] * n,
    "chase":   lambda t, n: [hsv(0.55, 1, max(0.0, 1 - abs(i - (t * 15) % n) / 4)) for i in range(n)],
    "fire":    lambda t, n: [(255, int(60 + 60 * math.sin(t * 7 + i * 1.3) * math.sin(t * 3.1 + i)), 0)
                             for i in range(n)],
}


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dev", help="Linux hidraw path (auto-detected by default)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="show model, firmware, zone count, power, brightness")
    sub.add_parser("on")
    sub.add_parser("off")
    p = sub.add_parser("brightness"); p.add_argument("value", type=int, help="0-255")
    p = sub.add_parser("color", help="solid colour: name, hex (ff8800) or r,g,b")
    p.add_argument("color")
    p.add_argument("--hold", action="store_true", help="keep resending so it stays set")
    p = sub.add_parser("zones", help="one colour per zone, repeated to fill the strip")
    p.add_argument("colors", nargs="+")
    p = sub.add_parser("effect", help="run an animation until Ctrl-C")
    p.add_argument("name", choices=EFFECTS)
    p.add_argument("--fps", type=float, default=30)
    sub.add_parser("buttons", help="print button press events")
    args = ap.parse_args()

    with Strip(args.dev) as s:
        if args.cmd == "info":
            print(f"device:     {s.path}")
            print(f"model:      {s.model()}")
            print(f"firmware:   {s.firmware()}")
            print(f"zones:      {s.zones()}")
            print(f"power:      {'on' if s.power() else 'off'}")
            print(f"brightness: {s.brightness()}/255")
        elif args.cmd in ("on", "off"):
            s.set_power(args.cmd == "on")
        elif args.cmd == "brightness":
            s.set_brightness(args.value)
        elif args.cmd == "color":
            rgb = parse_color(args.color)
            if args.hold:
                hold(s, lambda t, n: [rgb] * n, fps=2)
            else:
                s.fill(rgb)
        elif args.cmd == "zones":
            cols = [parse_color(c) for c in args.colors]
            s.set_colors([cols[i % len(cols)] for i in range(s.zones())])
        elif args.cmd == "effect":
            hold(s, EFFECTS[args.name], args.fps)
        elif args.cmd == "buttons":
            names, gestures = {1: "power", 2: "scene"}, {0: "-", 1: "single", 2: "double", 3: "long"}
            print("Press buttons on the strip (Ctrl-C to quit)...")
            try:
                while True:
                    m = s._read(timeout=None)
                    if m and m[0] == EVT_BUTTON:
                        p = m[1]
                        for i in range(0, len(p) - 1, 2):
                            if p[i + 1]:
                                print(f"{names.get(p[i], p[i])}: {gestures.get(p[i + 1], p[i + 1])}")
                    elif m:
                        print(f"msg 0x{m[0]:02x}: {m[1].hex()}")
            except KeyboardInterrupt:
                print()


if __name__ == "__main__":
    main()
