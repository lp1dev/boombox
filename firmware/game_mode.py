# game_mode.py -- the Boombox as the bomb game
#
# Brings up the "Boombox" Wi-Fi AP and serves the manual to any phone or
# laptop that joins, through a captive-portal redirect. The actual game loop
# (serial, modules, strikes, timer) is scaffolded here and marked TODO.

import time
import network
import socket
import uasyncio as asyncio

import game_logic                        # the game engine + shared switch polarity

AP_SSID = "Boombox"
MANUAL_FILE = "manual.html"
CONFIG_FILE = "config.json"
HTTP_PORT = 80
DNS_PORT = 53

# pre-game difficulty levels live in game_logic (name, clock, lives, module mix)
DIFFICULTIES = game_logic.DIFFICULTIES


def start_ap():
    ap = network.WLAN(network.AP_IF)
    ap.active(True)
    ap.config(essid=AP_SSID, authmode=network.AUTH_OPEN)
    while not ap.active():
        pass
    print("AP up:", ap.ifconfig())
    return ap


async def serve_manual(reader, writer):
    try:
        req = await reader.readline()           # e.g. b"GET /config.json HTTP/1.1"
        while True:                             # drain the headers
            line = await reader.readline()
            if line == b"\r\n" or not line:
                break
        parts = req.split(b" ")
        path = parts[1] if len(parts) > 1 else b"/"
        if path.startswith(b"/config.json"):    # the manual fetches this to adapt
            fname, ctype = CONFIG_FILE, b"application/json"
        else:
            fname, ctype = MANUAL_FILE, b"text/html; charset=utf-8"
        writer.write(b"HTTP/1.0 200 OK\r\nContent-Type: " + ctype +
                     b"\r\nAccess-Control-Allow-Origin: *\r\n\r\n")
        with open(fname) as f:                  # stream the file in chunks
            while True:
                chunk = f.read(1024)
                if not chunk:
                    break
                writer.write(chunk)
                await writer.drain()
    except Exception as e:
        print("serve error:", e)
    finally:
        await writer.wait_closed()


async def dns_redirect(ap_ip):
    # Minimal captive-portal DNS: point every lookup at our own IP so the
    # phone's "sign in to network" page opens the manual.
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    sock.bind(("0.0.0.0", DNS_PORT))
    ip_bytes = bytes(int(x) for x in ap_ip.split("."))
    while True:
        try:
            query, addr = sock.recvfrom(256)
        except OSError:
            await asyncio.sleep_ms(20)
            continue
        # header: copy id, set "response + no error", one question, one answer
        resp = query[:2] + b"\x81\x80" + query[4:6] + query[4:6]
        resp += b"\x00\x00\x00\x00" + query[12:]          # echo the question
        resp += b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04" + ip_bytes
        sock.sendto(resp, addr)
        await asyncio.sleep_ms(0)


LCD_W = 16
MARQUEE_MS = 280          # how often the scrolling text advances one character


def _marquee(msg, phase):
    # Return a 16-char window of msg. Short messages are centred and still;
    # long ones scroll, looping with a gap so they read cleanly.
    if len(msg) <= LCD_W:
        pad = (LCD_W - len(msg)) // 2
        return (" " * pad + msg + " " * LCD_W)[:LCD_W]
    track = msg + "   -   "                   # gap + separator before it repeats
    phase %= len(track)
    return (track + track)[phase:phase + LCD_W]


def _diff_line(d):
    # e.g. "EASY 5:00 x3" (kept short so the "> " marker still fits 16 cols)
    return "%s %d:%02d x%d" % (d["name"], d["secs"] // 60, d["secs"] % 60, d["lives"])


async def choose_difficulty(io):
    # Pick the difficulty, then arm. Buttons are matched BY NAME so this works
    # on either box:
    #   YELLOW = previous   BLACK = next   RED = start
    # RED only starts once the bomb is armed: every switch down (reads 1) AND,
    # on a box with cables, every cable plugged in. The bottom line scrolls a
    # plain-language status so there is no cryptic shorthand to decode.
    names = io.button_names

    def idx(name):
        return names.index(name) if name in names else -1

    prev_btn, next_btn, start_btn = idx("YELLOW"), idx("BLACK"), idx("RED")
    n = len(DIFFICULTIES)
    sel = 0
    last_b = io.buttons()
    shown = None

    while True:
        b = io.buttons()

        def edge(i):                              # rising edge on button i
            return 0 <= i < len(b) and b[i] and not last_b[i]

        if edge(next_btn):
            sel = (sel + 1) % n
        if edge(prev_btn):
            sel = (sel - 1) % n

        sws = io.switches()
        cables = io.cable_states()
        switches_down = all(game_logic._down(s) for s in sws) if sws else True
        cables_in = (not io.has_cables) or all(cables)    # every cable plugged
        ready = switches_down and cables_in

        if edge(start_btn) and ready:
            return DIFFICULTIES[sel]
        last_b = b

        if ready:
            msg = "ARMED  -  press the RED button to start"
        elif not switches_down and not cables_in:
            msg = "Flip every switch DOWN and plug in all the cables"
        elif not switches_down:
            msg = "Flip every switch DOWN to arm the bomb"
        else:
            msg = "Plug in every cable to arm the bomb"

        phase = time.ticks_ms() // MARQUEE_MS
        line1 = "> " + _diff_line(DIFFICULTIES[sel])      # "> EASY   5:00  x3"
        line2 = _marquee(msg, phase)

        frame = (line1, line2)
        if frame != shown:                        # only redraw when something moved
            io.write_lines(line1, line2)
            shown = frame
        await asyncio.sleep_ms(40)


async def game_loop(io):
    # One round: pick a difficulty / arm the bomb, then hand off to the engine,
    # which generates the serial, drives the lights, runs the modules and the
    # clock, and reacts to the controls. Returns when the round ends.
    diff = await choose_difficulty(io)
    name = diff["name"]
    print("Armed:", name)
    io.show("Armed - " + name, "good luck")
    await asyncio.sleep_ms(800)
    await game_logic.play(io, diff)


BTN_NAMES = ("BLUE", "RED", "YELLOW", "BLACK")
POT_NAMES = ("D1 cutoff", "D2 tempo", "D3 reverb", "D4 delay", "D5 drive", "D6 vol")
ECHO_MS = 3000          # how long a readout stays before the join screen
POT_STEP = 3            # ignore ADC jitter below this (on the 0..127 scale)


async def input_echo(io, idle1, idle2):
    # Bring-up helper: flash whatever just moved (a pot value, or the switch
    # states + pressed buttons), then fall back to the join screen.
    last_b = [False] * 4
    last_s = [False] * 6
    shown_p = io.pots()
    revert_at = 0
    while True:
        word = io._read_word()                    # one read covers switches + buttons
        btns = io.buttons(word)
        sws = io.switches(word)
        pots = io.pots()
        moved = -1
        for i in range(len(pots)):
            if abs(pots[i] - shown_p[i]) >= POT_STEP:
                moved = i
        if moved >= 0:
            io.show(POT_NAMES[moved], "value {}".format(pots[moved]))
            shown_p = pots
            revert_at = time.ticks_add(time.ticks_ms(), ECHO_MS)
        elif btns != last_b or sws != last_s:
            held = [BTN_NAMES[i] for i, p in enumerate(btns) if p]
            bits = "".join("1" if s else "0" for s in sws)
            io.show("SW " + bits, " ".join(held) if held else "(no btn)")
            revert_at = time.ticks_add(time.ticks_ms(), ECHO_MS)
            last_b, last_s = btns, sws
        elif revert_at and time.ticks_diff(revert_at, time.ticks_ms()) <= 0:
            io.show(idle1, idle2)
            revert_at = 0
        await asyncio.sleep_ms(30)


async def _main(io):
    ap = start_ap()
    ap_ip = ap.ifconfig()[0]
    asyncio.create_task(asyncio.start_server(serve_manual, "0.0.0.0", HTTP_PORT))
    asyncio.create_task(dns_redirect(ap_ip))
    io.show("Join: " + AP_SSID, ap_ip)        # a moment to connect a phone for the manual
    await asyncio.sleep_ms(5000)
    while True:                          # the AP/HTTP/DNS tasks stay up across rounds
        await game_loop(io)


def run(io):
    asyncio.run(_main(io))
