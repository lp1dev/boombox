# hardware.py -- Boombox I/O layer, driven entirely by config.json
#
# The same firmware runs every box. config.json describes the hardware:
#   - "inputs": "mcp"  -> switches/buttons/cables hang off an MCP23017
#     "inputs": "gpio" -> they are wired straight to the ESP32 (no expander)
#   - pin/bit maps and counts for every control
# Swap config.json and nothing else changes.

from machine import Pin, I2C, ADC
import json

DEFAULT_CONFIG = {           # used only if config.json is missing (v1 layout)
    "version": "v1", "inputs": "mcp",
    "i2c": {"sda": 8, "scl": 3}, "mcp_addr": 0x20,
    "lcd": {"sda": 17, "scl": 18, "addr": 0x27}, "buzzer": 16,
    "pots": [1, 2, 4, 5, 6, 7], "leds": [12, 13, 14],
    "switches": {"bits": [4, 2, 3, 1, 0, 5]},
    "buttons": {"bits": [8, 9, 11, 12], "names": ["BLUE", "RED", "YELLOW", "BLACK"]},
    "cables": {"bits": [13, 7, 14, 6, 15], "names": ["GREEN", "YELLOW", "RED", "BLUE", "BLACK"]},
}

def load_config(path="config.json"):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception as e:
        print("config.json not found (%s); using v1 default" % e)
        return DEFAULT_CONFIG

# ---- MCP23017 registers (IOCON.BANK = 0) ------------------------------
IODIRA, GPPUA, GPIOA = 0x00, 0x0C, 0x12


class MCP23017:
    def __init__(self, i2c, addr):
        self.i2c, self.addr = i2c, addr

    def all_inputs_pullup(self):
        self.i2c.writeto_mem(self.addr, IODIRA, b'\xff\xff')   # both ports input
        self.i2c.writeto_mem(self.addr, GPPUA,  b'\xff\xff')   # both ports pulled up

    def read16(self):
        d = self.i2c.readfrom_mem(self.addr, GPIOA, 2)
        return d[0] | (d[1] << 8)


class Inputs:
    """Reads every control and lights the LEDs. Shape comes from config.json."""

    def __init__(self, config=None):
        cfg = config or load_config()
        self.cfg = cfg
        self.version = cfg.get("version", "?")
        self.mode = cfg.get("inputs", "mcp")
        self.button_names = cfg["buttons"].get("names", [])

        # --- LCD (its own I2C bus) ---
        lcd = cfg["lcd"]
        self.lcd = None
        try:
            from i2c_lcd import I2cLcd
            lcd_i2c = I2C(1, sda=Pin(lcd["sda"]), scl=Pin(lcd["scl"]), freq=400_000)
            self.lcd = I2cLcd(lcd_i2c, lcd["addr"], 2, 16)
        except Exception as e:
            print("LCD init failed:", e)       # keep booting even with no screen

        # --- inputs: MCP-backed or straight GPIO ---
        self.inp = None
        self.switch_pins = self.button_pins = None
        if self.mode == "mcp":
            self.i2c = I2C(0, sda=Pin(cfg["i2c"]["sda"]), scl=Pin(cfg["i2c"]["scl"]), freq=400_000)
            self.switch_bits = cfg["switches"]["bits"]
            self.button_bits = cfg["buttons"]["bits"]
            self.cable_bits  = cfg["cables"]["bits"] if cfg.get("cables") else []
            if self._present(self.i2c, cfg["mcp_addr"]):
                try:
                    self.inp = MCP23017(self.i2c, cfg["mcp_addr"])
                    self.inp.all_inputs_pullup()
                except OSError:
                    self.inp = None
            print("I2C found:", "inputs" if self.inp else "-")
        else:  # gpio: one pin per switch/button, pulled up; no cables on v2
            self.switch_pins = [Pin(p, Pin.IN, Pin.PULL_UP) for p in cfg["switches"]["pins"]]
            self.button_pins = [Pin(p, Pin.IN, Pin.PULL_UP) for p in cfg["buttons"]["pins"]]

        # --- pots (always native ADC), LEDs, buzzer ---
        self.adc = [ADC(Pin(p)) for p in cfg["pots"]]
        for a in self.adc:
            a.atten(ADC.ATTN_11DB)
        # optional per-pot inversion (reversed wiring); default all False
        inv = cfg.get("pots_invert") or []
        self.pot_invert = [bool(inv[i]) if i < len(inv) else False
                           for i in range(len(self.adc))]
        # optional per-pot range calibration: a pot that only reads mn..mx is
        # stretched back to 0..127. Defaults 0/127 (no change).
        pmin = cfg.get("pots_min") or []
        pmax = cfg.get("pots_max") or []
        self.pot_min = [pmin[i] if i < len(pmin) else 0 for i in range(len(self.adc))]
        self.pot_max = [pmax[i] if i < len(pmax) else 127 for i in range(len(self.adc))]
        self.leds = [Pin(p, Pin.OUT) for p in cfg["leds"]]
        self.buzzer = Pin(cfg["buzzer"], Pin.OUT)
        self.buzzer.value(0)
        self._pot_out = [0] * len(self.adc)

        self.n_pots = len(self.adc)
        self.n_switches = len(cfg["switches"].get("bits") or cfg["switches"].get("pins"))
        self.n_buttons = len(self.button_names)
        self.n_cables = len(cfg["cables"]["bits"]) if cfg.get("cables") else 0
        self.has_cables = self.n_cables > 0

    @staticmethod
    def _present(i2c, addr):
        try:
            return addr in i2c.scan()
        except Exception:
            return False

    def _read_word(self):
        if self.inp is None:
            return None
        try:
            return self.inp.read16()
        except OSError:
            return None

    # -- pots: 0..127 each, deadbanded so a resting knob stays steady --------
    def pots(self):
        for i, a in enumerate(self.adc):
            v = a.read_u16() * 127 // 65535
            if self.pot_invert[i]:
                v = 127 - v
            mn = self.pot_min[i]
            mx = self.pot_max[i]
            if mx > mn:                       # stretch a pot's real range back to 0..127
                v = (v - mn) * 127 // (mx - mn)
                v = 0 if v < 0 else (127 if v > 127 else v)
            if abs(v - self._pot_out[i]) >= 4 or v in (0, 127):
                self._pot_out[i] = v
        return list(self._pot_out)

    # -- switches: True = up -------------------------------------------------
    def switches(self, word=None):
        if self.mode == "gpio":
            return [p.value() == 1 for p in self.switch_pins]   # pull-up: up = high
        if word is None:
            word = self._read_word()
        if word is None:
            return [False] * self.n_switches
        return [bool((word >> b) & 1) for b in self.switch_bits]

    # -- buttons: True = pressed ---------------------------------------------
    def buttons(self, word=None):
        if self.mode == "gpio":
            return [p.value() == 0 for p in self.button_pins]   # pressed = low
        if word is None:
            word = self._read_word()
        if word is None:
            return [False] * self.n_buttons
        return [not (word >> b) & 1 for b in self.button_bits]

    # -- cables: True = plugged (empty list when the box has none) ------------
    def cable_states(self, word=None):
        if not self.has_cables:
            return []
        if word is None:
            word = self._read_word()
        if word is None:
            return [False] * self.n_cables
        return [not (word >> b) & 1 for b in self.cable_bits]

    # -- LEDs ----------------------------------------------------------------
    def set_led(self, index, on):
        if 0 <= index < len(self.leds):
            self.leds[index].value(1 if on else 0)

    def set_leds(self, mask):
        for i in range(len(self.leds)):
            self.leds[i].value((mask >> i) & 1)

    # -- buzzer --------------------------------------------------------------
    def beep(self, on=True):
        self.buzzer.value(1 if on else 0)

    # -- LCD -----------------------------------------------------------------
    def show(self, line1="", line2=""):
        if self.lcd is None:
            return
        self.lcd.clear()
        self.lcd.putstr(line1[:16])
        if line2:
            self.lcd.move_to(0, 1)
            self.lcd.putstr(line2[:16])

    def write_lines(self, line1="", line2=""):
        # Overwrite both rows in place, each padded to 16 chars so leftovers
        # are cleared WITHOUT a full clear(). No flicker, so it is safe to call
        # every frame for scrolling / animated text.
        if self.lcd is None:
            return
        try:
            self.lcd.move_to(0, 0)
            self.lcd.putstr((line1 + "                ")[:16])
            self.lcd.move_to(0, 1)
            self.lcd.putstr((line2 + "                ")[:16])
        except Exception:
            pass
