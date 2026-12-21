# test_mode.py - hardware bring-up / diagnostic monitor.
#
# Entered by holding the YELLOW button at power-on (see main.py). It talks
# ONLY to hardware.Inputs, so it is completely independent of the game and
# MIDI code: if the box stops working after a firmware change, this still
# runs and shows exactly what each control reports. Nothing in the loop can
# crash it - every read is guarded.
#
# On entry it walks the LEDs one by one (so you can confirm LED wiring),
# then prints and shows every input change:
#   - buttons : name + index, with a short buzzer blip on press
#   - switches: number + up/down (first few also mirror onto the LEDs)
#   - pots    : number + value
#   - cables  : name + index + in/out
import time


def _show(io, a, b=""):
    try:
        io.show(a, b)
    except Exception:
        pass


def _led_walk(io, n_leds):
    for i in range(n_leds):
        try:
            io.set_leds(0)
            io.set_led(i, True)
            time.sleep_ms(200)
        except Exception:
            pass
    try:
        io.set_leds(0)
    except Exception:
        pass


def run(io):
    names = io.button_names
    n_leds = len(io.cfg.get("leds") or [])
    cab = io.cfg.get("cables")
    cnames = cab.get("names", []) if isinstance(cab, dict) else []

    print("=== TEST MODE ===")
    print("version:", io.version, "| pots:", io.n_pots, "switches:", io.n_switches,
          "| buttons:", io.n_buttons, "| cables:", io.n_cables)
    print("buttons:", names)
    _show(io, "TEST MODE " + io.version, "move a control")
    _led_walk(io, n_leds)

    prev_b = io.buttons()
    prev_s = io.switches()
    prev_c = io.cable_states()
    prev_p = io.pots()

    while True:
        try:
            b = io.buttons()
            for i in range(len(b)):
                if b[i] != prev_b[i]:
                    label = names[i] if i < len(names) else "BTN%d" % i
                    print("button %s (idx %d) = %d" % (label, i, 1 if b[i] else 0))
                    _show(io, "Btn %s" % label, "pressed" if b[i] else "released")
                    if b[i]:
                        io.beep(True)
                        time.sleep_ms(60)
                        io.beep(False)
            prev_b = b

            s = io.switches()
            for i in range(len(s)):
                if s[i] != prev_s[i]:
                    print("switch %d = %d" % (i + 1, 1 if s[i] else 0))
                    _show(io, "SW%d" % (i + 1), "up" if s[i] else "down")
                if i < n_leds:
                    try:
                        io.set_led(i, s[i])      # mirror switch -> LED to test LEDs
                    except Exception:
                        pass
            prev_s = s

            c = io.cable_states()
            for i in range(len(c)):
                if c[i] != prev_c[i]:
                    label = cnames[i] if i < len(cnames) else "C%d" % (i + 1)
                    print("cable %s (idx %d) = %d" % (label, i, 1 if c[i] else 0))
                    _show(io, "Cable %s" % label, "in" if c[i] else "out")
            prev_c = c

            p = io.pots()
            for i in range(len(p)):
                if p[i] != prev_p[i]:
                    print("pot %d = %d" % (i + 1, p[i]))
                    _show(io, "Pot %d" % (i + 1), "val %d" % p[i])
            prev_p = p

        except Exception as e:
            print("test loop error (ignored):", e)
        time.sleep_ms(40)
