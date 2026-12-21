# midi_mode.py -- the Boombox as a USB-MIDI instrument
#
# Buttons + switches play notes; pots + cables send control change. The counts
# come from the hardware (config-driven), so this works for any box layout.

import time

CC_POT_BASE   = 20       # pots      -> CC 20, 21, 22, ...
CC_CABLE_BASE = 40       # cables    -> CC 40, 41, ...  (plugged = 127)
NOTE_BTN_BASE = 60       # buttons   -> colour-stable notes (see COLOUR_NOTE)
NOTE_SW_BASE  = 72       # switches  -> notes 72, 74, ...  held while switch is up

# Buttons send a note by COLOUR, not by position, so the mapping is the same on
# both boxes: blue 60, red 62, yellow 64, black 66.
COLOUR_NOTE = {"BLUE": 0, "RED": 1, "YELLOW": 2, "BLACK": 3}
POT_STEP  = 4
ECHO_MS   = 3000
MIDI_CHANNEL = 0


def run(io, midi):
    """io is the hardware.Inputs object; midi is an already-open MIDIInterface."""
    npot, nbtn = io.n_pots, io.n_buttons
    nsw, ncab = io.n_switches, io.n_cables
    names = io.button_names

    btn_note = [NOTE_BTN_BASE + 2 * COLOUR_NOTE.get(names[i], i) for i in range(nbtn)]
    n_leds = len(io.cfg.get("leds") or [])
    if n_leds:
        io.set_leds((1 << n_leds) - 1)        # LEDs simply stay on in MIDI mode

    last_pot   = [-1] * npot
    last_btn   = [False] * nbtn
    last_sw    = [False] * nsw
    last_cable = [None] * ncab
    shown_pot  = io.pots()
    revert_at  = 0

    while True:
        word = io._read_word()            # one read covers switches / buttons / cables

        # pots -> CC on change (track the one that moved, for the LCD)
        pot_vals = io.pots()
        pot_moved = -1
        for i, value in enumerate(pot_vals):
            if value != last_pot[i]:
                midi.control_change(MIDI_CHANNEL, CC_POT_BASE + i, value)
                last_pot[i] = value
            if abs(value - shown_pot[i]) >= POT_STEP:
                pot_moved = i

        # buttons -> note on / note off (whole-tone scale from NOTE_BTN_BASE)
        btns = io.buttons(word)
        changed = False
        for i, pressed in enumerate(btns):
            if pressed and not last_btn[i]:
                midi.note_on(MIDI_CHANNEL, btn_note[i], 100)
            elif not pressed and last_btn[i]:
                midi.note_off(MIDI_CHANNEL, btn_note[i], 0)
            if pressed != last_btn[i]:
                changed = True
            last_btn[i] = pressed

        # switches -> sustained notes (held on while the switch is up)
        sws = io.switches(word)
        for i, up in enumerate(sws):
            if up and not last_sw[i]:
                midi.note_on(MIDI_CHANNEL, NOTE_SW_BASE + 2 * i, 100)
            elif not up and last_sw[i]:
                midi.note_off(MIDI_CHANNEL, NOTE_SW_BASE + 2 * i, 0)
        if sws != last_sw:
            changed = True
            last_sw = sws

        # cables -> CC (plugged = 127); empty on a box with no cables
        cables = io.cable_states(word)
        for i, plugged in enumerate(cables):
            if plugged != last_cable[i]:
                midi.control_change(MIDI_CHANNEL, CC_CABLE_BASE + i, 127 if plugged else 0)
                last_cable[i] = plugged

        # LCD: a turning pot wins, else switches + held buttons, then idle
        if pot_moved >= 0:
            io.show("Pot %d" % (pot_moved + 1), "value %d" % pot_vals[pot_moved])
            shown_pot = pot_vals
            revert_at = time.ticks_add(time.ticks_ms(), ECHO_MS)
        elif changed:
            held = [names[i] for i, p in enumerate(btns) if p and i < len(names)]
            bits = "".join("1" if s else "0" for s in sws)
            io.show("MIDI SW " + bits, " ".join(held) if held else "(ready)")
            revert_at = time.ticks_add(time.ticks_ms(), ECHO_MS)
        elif revert_at and time.ticks_diff(revert_at, time.ticks_ms()) <= 0:
            io.show("Boombox", "MIDI mode")
            revert_at = 0

        time.sleep_ms(5)
