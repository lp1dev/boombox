# main.py -- Boombox boot: pick a mode, then run it
#
#   hold YELLOW button -> TEST MODE  (hardware monitor, see test_mode.py)
#   hold BLACK  button -> GAME mode  (forced, keeps the REPL free for updates)
#   power bank on USB   -> no host enumerates us -> GAME mode (Wi-Fi + manual)
#   computer on USB     -> host configures us    -> MIDI mode (USB instrument)
#
# Buttons are matched BY NAME from config.json, so the same main.py works on
# both boxes even though their button order differs.

import time
from hardware import Inputs

HOST_WAIT_MS = 2000      # how long to wait for a USB host before giving up


def _held(buttons, names, name):
    """True if the named button is pressed in the given button reading."""
    if name in names:
        i = names.index(name)
        return i < len(buttons) and buttons[i]
    return False


def run_game(io):
    import game_mode
    game_mode.run(io)


def boot_animation(io):
    # A quick startup flourish: a light sweeps back and forth with ticks, then
    # the whole bank flashes. Tolerant of a missing LCD / odd LED counts.
    n = len(io.cfg.get("leds") or [])
    io.show("BOOMBOX " + io.version, "booting...")
    if n == 0:
        return
    order = list(range(n)) + list(range(n - 2, 0, -1))   # e.g. 0,1,2,1 (bounce)
    for _ in range(2):
        for i in order:
            io.set_leds(1 << i)
            io.beep(True)
            time.sleep_ms(45)
            io.beep(False)
            time.sleep_ms(35)
    for _ in range(3):                                   # three all-on flashes
        io.set_leds((1 << n) - 1)
        io.beep(True)
        time.sleep_ms(70)
        io.set_leds(0)
        io.beep(False)
        time.sleep_ms(70)
    io.set_leds(0)


def main():
    io = Inputs()
    io.set_leds(0)
    boot_animation(io)
    io.show("Boombox", "starting...")

    names = io.button_names
    b = io.buttons()

    # 1) hold YELLOW at power-on -> hardware TEST MODE (independent of game/midi)
    if _held(b, names, "YELLOW"):
        print("Yellow held -> TEST MODE")
        io.show("Boombox", "TEST MODE")
        import test_mode
        test_mode.run(io)
        return

    # 2) hold BLACK at power-on -> forced GAME mode
    if _held(b, names, "BLACK"):
        print("Black held -> GAME mode")
        run_game(io)
        return

    # 3) auto-detect: open the MIDI device and see if a host configures it
    try:
        import usb.device
        from usb.device.midi import MIDIInterface
        midi = MIDIInterface()
        usb.device.get().init(midi, builtin_driver=True)
    except Exception as e:
        print("USB init failed, falling back to GAME:", e)
        run_game(io)
        return

    deadline = time.ticks_add(time.ticks_ms(), HOST_WAIT_MS)
    while time.ticks_diff(deadline, time.ticks_ms()) > 0:
        if midi.is_open():               # a real host answered -> MIDI mode
            print("USB host found -> MIDI mode")
            io.show("Boombox", "MIDI mode")
            import midi_mode
            midi_mode.run(io, midi)
            return
        time.sleep_ms(50)

    # 4) nothing enumerated us -> it's just power, so play the game
    print("No USB host -> GAME mode")
    run_game(io)


main()
