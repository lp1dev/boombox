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

# What each pot does on the web synth (CC 20..25). Shown on the LCD so you see
# the effect, not a pot number. Extra pots fall back to "Pot N".
POT_FX = ("Cutoff", "Tempo", "Reverb", "Delay", "Drive", "Volume")

POT_STEP  = 4
MIDI_CHANNEL = 0


def _bits(states):
    return "".join("1" if s else "0" for s in states)


def _pot_label(i):
    return POT_FX[i] if i < len(POT_FX) else "Pot %d" % (i + 1)


def _announce(io, midi, word):
    """Send every control's CURRENT physical state once, so the synth matches
    the box the instant MIDI mode starts -- a switch left down (or up) at boot
    is reflected immediately instead of only after you toggle it."""
    for i, up in enumerate(io.switches(word)):
        if up:
            midi.note_on(MIDI_CHANNEL, NOTE_SW_BASE + 2 * i, 100)
        else:
            midi.note_off(MIDI_CHANNEL, NOTE_SW_BASE + 2 * i, 0)
    for i, plugged in enumerate(io.cable_states(word)):
        midi.control_change(MIDI_CHANNEL, CC_CABLE_BASE + i, 127 if plugged else 0)
    for i, v in enumerate(io.pots()):
        midi.control_change(MIDI_CHANNEL, CC_POT_BASE + i, v)


def run(io, midi):
    """io is the hardware.Inputs object; midi is an already-open MIDIInterface."""
    npot, nbtn = io.n_pots, io.n_buttons
    nsw, ncab = io.n_switches, io.n_cables
    names = io.button_names

    btn_note = [NOTE_BTN_BASE + 2 * COLOUR_NOTE.get(names[i], i) for i in range(nbtn)]
    n_leds = len(io.cfg.get("leds") or [])
    if n_leds:
        io.set_leds((1 << n_leds) - 1)        # LEDs simply stay on in MIDI mode

    # push the real starting state to the host, then seed from it so the loop
    # only reports changes from here on
    word = io._read_word()
    _announce(io, midi, word)
    last_pot   = io.pots()
    last_btn   = list(io.buttons(word))
    last_sw    = list(io.switches(word))
    last_cable = list(io.cable_states(word))
    shown_pot  = list(last_pot)

    status = "ready"
    shown_frame = None
    io.show("MIDI SW " + _bits(last_sw), status)

    while True:
        word = io._read_word()            # one read covers switches / buttons / cables

        # pots -> CC on change (name the one that moved, for the LCD)
        pot_vals = io.pots()
        for i, value in enumerate(pot_vals):
            if value != last_pot[i]:
                midi.control_change(MIDI_CHANNEL, CC_POT_BASE + i, value)
                last_pot[i] = value
            if abs(value - shown_pot[i]) >= POT_STEP:
                status = "%s %d" % (_pot_label(i), value)
                shown_pot[i] = value

        # cables -> CC (plugged = 127); empty on a box with no cables
        cables = io.cable_states(word)
        for i, plugged in enumerate(cables):
            if plugged != last_cable[i]:
                midi.control_change(MIDI_CHANNEL, CC_CABLE_BASE + i, 127 if plugged else 0)
                last_cable[i] = plugged
                status = "Cable%d %s" % (i + 1, "IN" if plugged else "OUT")

        # switches -> sustained notes (held on while the switch is up)
        sws = io.switches(word)
        for i, up in enumerate(sws):
            if up != last_sw[i]:
                if up:
                    midi.note_on(MIDI_CHANNEL, NOTE_SW_BASE + 2 * i, 100)
                else:
                    midi.note_off(MIDI_CHANNEL, NOTE_SW_BASE + 2 * i, 0)
                last_sw[i] = up
                status = "SW%d %s" % (i + 1, "UP" if up else "DOWN")

        # buttons -> note on / note off (colour-stable notes)
        btns = io.buttons(word)
        for i, pressed in enumerate(btns):
            if pressed != last_btn[i]:
                if pressed:
                    midi.note_on(MIDI_CHANNEL, btn_note[i], 100)
                    if i < len(names):
                        status = names[i]
                else:
                    midi.note_off(MIDI_CHANNEL, btn_note[i], 0)
                last_btn[i] = pressed

        # LCD: switch bitfield on top (live), last thing you touched below
        frame = ("MIDI SW " + _bits(sws), status)
        if frame != shown_frame:
            io.show(frame[0], frame[1])
            shown_frame = frame

        time.sleep_ms(5)
