# game_logic.py -- the bomb game (simple edition).
#
# Design goals from play-testing:
#   - the rules are simple and read straight off the SERIAL (3 letters+3 digits)
#   - modules run IN PARALLEL on their own controls, so you solve them in any
#     order; the LCD just names which ones are still live (how-to is in the book)
#   - the three LEDs belong to the DIALS module (two dials per light)
#   - a strike and a solved module each get an obvious LED + buzzer + LCD burst
#   - the game restarts on its own after a win or a boom
#
# Switch wiring: a switch flicked DOWN reads SWITCH_DOWN_VALUE. This constant is
# used by BOTH the arming check and the game, so flipping it visibly changes
# behaviour everywhere.

import time
import random
import uasyncio as asyncio

LCD_W = 16
MARQUEE_MS = 280
FOCUS_MS = 2500                 # how long the LCD sticks on the module you touched

SWITCH_DOWN_VALUE = False       # a DOWN switch reads this

COLOURS = ("BLUE", "RED", "YELLOW", "BLACK")     # canonical order (matches manual)

# dials: two pots per light, tune both into the window and the light holds
DIAL_TOL = 22                   # within +/- this of target = in the window (0..127 scale)
DIAL_NEAR = 45                  # closer than this = fast blink
DIAL_MOVE = 8                   # a pot must be turned at least this far to "engage"
DIAL_TMIN = 30
DIAL_TMAX = 97


def _down(s):
    return bool(s) == SWITCH_DOWN_VALUE


def _up(s):
    return not _down(s)


def _marquee(msg, phase):
    if len(msg) <= LCD_W:
        pad = (LCD_W - len(msg)) // 2
        return (" " * pad + msg + " " * LCD_W)[:LCD_W]
    track = msg + "   "
    phase %= len(track)
    return (track + track)[phase:phase + LCD_W]


def make_serial():
    letters = "ABCDEFGHJKLMNPRSTUVWXYZ"
    head = "".join(random.choice(letters) for _ in range(3))
    return head + "".join(str(random.randint(0, 9)) for _ in range(3))


# ---------------------------------------------------------------- game state

class Game:
    def __init__(self, io, serial, seconds, lives, n_leds):
        self.io = io
        self.serial = serial
        self.digits = [int(c) for c in serial[3:6]]      # d1, d2, d3
        self.seconds = seconds
        self.left = seconds
        self.lives = [lives]
        self.modules = []
        self.leds_desired = ["off"] * n_leds             # dials sets these
        self.effect = False                               # an effect owns LCD/LED/buzzer
        self.dead = False
        self.defused = False
        self.over = False
        self.focus_label = ""
        self.focus_until = 0
        self._buzz_off = 0

    def pulse(self, ms=50):
        # fire-and-forget buzzer blip; the engine turns it off later
        if self.effect:
            return
        self.io.beep(True)
        self._buzz_off = time.ticks_add(time.ticks_ms(), ms)

    def note_touch(self, label):
        self.focus_label = label
        self.focus_until = time.ticks_add(time.ticks_ms(), FOCUS_MS)


# ----------------------------------------------------------------- modules

STATE_COLOUR = {1: "BLUE", 2: "RED", 3: "YELLOW"}   # a lit light's blink -> colour
# Buttons: the colour a blink means depends on the parity of the serial digit
# sum. Add the digits; even picks the left column, odd the right.
PARITY_COLOUR = {
    0: {1: "BLUE", 2: "RED",    3: "YELLOW"},       # sum even
    1: {1: "RED",  2: "YELLOW", 3: "BLUE"},         # sum odd
}
LED_STATES = ("off", "slow", "fast", "solid")       # light value 0..3 -> render


def _shuffle(lst):                                   # MicroPython random lacks shuffle
    for i in range(len(lst) - 1, 0, -1):
        j = random.randint(0, i)
        lst[i], lst[j] = lst[j], lst[i]
    return lst


def _sample(n, k):                                   # k distinct indices from range(n)
    idx = list(range(n))
    _shuffle(idx)
    return idx[:k]


class ButtonsModule:
    # Dead until the dials are done. Then the lights take a random pattern and
    # become the puzzle: press one button per LIT light, its blink giving the
    # colour (slow=blue, fast=red, steady=yellow), in light order. Expert lights
    # all three and orders them by the serial, then adds a fourth press.
    label = "Buttons"

    def __init__(self, g, n_lit, expert=False):
        self.g = g
        self.n_lit = n_lit
        self.expert = expert
        self.dials = None
        self.activated = False
        self.pattern = []
        self.seq = []
        self.ptr = 0
        self.solved = False
        self._last = g.io.buttons()

    def _locked(self):
        return self.dials is not None and not self.dials.solved

    def _activate(self):
        g = self.g
        n = len(g.leds_desired)
        names = g.io.button_names
        parity = sum(g.digits) % 2                       # add every serial digit, odd/even
        cmap = PARITY_COLOUR[parity]                      # chooses the colour column
        pat = [0] * n
        if self.expert:
            for i in range(n):
                pat[i] = random.randint(1, 3)            # all three lit
            order = sorted(range(n), key=lambda i: (g.digits[i % len(g.digits)], i))
            colours = [cmap[pat[i]] for i in order]
            colours.append(COLOURS[g.digits[0] % 4])     # fourth press from the serial
        else:
            lit = random.randint(1, self.n_lit)
            for i in _sample(n, lit):
                pat[i] = random.randint(1, 3)
            colours = [cmap[pat[i]] for i in range(n) if pat[i] >= 1]
        self.pattern = pat
        self.seq = [names.index(c) if c in names else 0 for c in colours]
        self.ptr = 0
        self.activated = True
        print("buttons answer:", colours, "parity", parity, "pattern", pat)

    def _show_pattern(self):
        for i, v in enumerate(self.pattern):
            if i < len(self.g.leds_desired):
                self.g.leds_desired[i] = LED_STATES[v]

    def update(self):
        io = self.g.io
        if self._locked():
            self._last = io.buttons()
            return None
        if not self.activated:
            self._activate()
        self._show_pattern()
        b = io.buttons()
        ev = None
        for i in range(len(b)):
            if b[i] and not self._last[i]:
                self.g.note_touch(self.label)
                if i == self.seq[self.ptr]:
                    self.ptr += 1
                    self.g.pulse(45)
                    if self.ptr >= len(self.seq):
                        ev = "solved"
                        for k in range(len(self.g.leds_desired)):
                            self.g.leds_desired[k] = "solid"   # dials + buttons done: lights hold, no more blinking
                else:
                    self.ptr = 0
                    ev = "strike"
                break
        self._last = b
        return ev


class SwitchesModule:
    # Start all down. PROBE to find the anchor switch(es) that hold in silence -
    # a wrong probe just buzzes (free). Once every anchor is up, raise the rest
    # in order, stepping +1 if the serial's last digit is odd, -1 if even. Easy
    # to hard have one anchor; expert has four.
    label = "Switches"

    def __init__(self, g, anchors=1):
        self.g = g
        n = g.io.n_switches
        anchors = max(1, min(anchors, n - 1))
        self.anchor_set = set(_sample(n, anchors))
        step = 1 if g.digits[-1] % 2 == 1 else -1
        order = []
        i = min(self.anchor_set)
        for _ in range(n):
            i = (i + step) % n
            if i not in self.anchor_set:
                order.append(i)
        self.order = order
        self.phase = 0
        self.progress = 0
        self.struck = False
        self.warned = False
        self.solved = False
        self._last = g.io.switches()
        print("switches answer: anchors", sorted(self.anchor_set), "order", self.order)

    def update(self):
        io = self.g.io
        s = io.switches()
        if s != self._last:
            self.g.note_touch(self.label)
            self._last = s
        up = set(i for i, x in enumerate(s) if _up(x))

        if self.phase == 0:                              # finding the anchor(s)
            if up == self.anchor_set:
                self.phase = 1
                self.warned = False
            elif up <= self.anchor_set:                  # raising anchors: silent
                self.warned = False
            elif not self.warned:
                self.warned = True
                self.g.pulse(160)                        # a wrong probe buzzes (free)
            return None

        k = -1                                           # raising the rest in order
        for kk in range(len(self.order), -1, -1):
            if up == self.anchor_set | set(self.order[:kk]):
                k = kk
                break
        if k < 0:
            if not self.struck:
                self.struck = True
                return "strike"
            return None
        self.struck = False
        self.progress = k
        return "solved" if k >= len(self.order) else None


class CablesModule:
    # Each of the serial's numbers names a cable (count up that many from the top,
    # wrapping). Cut the cables the first N numbers name, N by difficulty; repeats
    # count once. Expert also cuts the cable named by all the numbers added up.
    label = "Cables"

    def __init__(self, g, n_cables=1, expert=False):
        self.g = g
        d = g.digits

        def cable(x):
            return (x - 1) % 5

        tset = []
        for j in range(min(n_cables, len(d))):
            c = cable(d[j])
            if c not in tset:
                tset.append(c)
        if expert:
            c = cable(sum(d))
            if c not in tset:
                tset.append(c)
        self.target_set = set(tset)
        self.solved = False
        self.struck = False
        self._last = g.io.cable_states()
        print("cables answer: cut", sorted(self.target_set))

    def update(self):
        c = self.g.io.cable_states()
        if c != self._last:
            self.g.note_touch(self.label)
            self._last = c
        pulled = set(i for i in range(len(c)) if not c[i])
        if pulled == self.target_set:
            return "solved"
        if pulled - self.target_set:                     # a wrong cable is out
            if not self.struck:
                self.struck = True
                return "strike"
        else:
            self.struck = False
        return None


class DialsModule:
    label = "Dials"

    def __init__(self, g, n_pairs, random_assign=False):
        self.g = g
        n = g.io.n_pots
        idxs = list(range(n))
        if random_assign:
            _shuffle(idxs)                               # expert: pots -> random lights
        self.pairs = []                                  # per LED: (led_index, [potA, potB])
        for li in range(n_pairs):
            pots = []
            a = 2 * li
            if a < len(idxs):
                pots.append(idxs[a])
            if a + 1 < len(idxs):
                pots.append(idxs[a + 1])
            if pots:
                self.pairs.append((li, pots))
        self.targets = [random.randint(DIAL_TMIN, DIAL_TMAX) for _ in range(n)]
        self.cur = 0                                     # LED currently being tuned
        self.step = 0                                    # 0 = tuning potA (fast), 1 = tuning potB (slow)
        self.solved = False
        self._prev = g.io.pots()
        self.moved = [False] * n                         # the active pot must be turned during its own step
        print("dials answer: pairs", self.pairs, "targets", self.targets)

    def update(self):
        p = self.g.io.pots()
        if p != self._prev:
            self.g.note_touch(self.label)
        for i in range(len(p)):
            if abs(p[i] - self._prev[i]) >= 2:
                self.moved[i] = True
        self._prev = p

        # paint the whole row: finished LEDs solid, upcoming LEDs off, the one
        # in play fast (tuning potA) then slow (tuning potB)
        for k, (li, pots) in enumerate(self.pairs):
            if k < self.cur:
                self.g.leds_desired[li] = "solid"
            elif k > self.cur:
                self.g.leds_desired[li] = "off"
            else:
                self.g.leds_desired[li] = "fast" if self.step == 0 else "slow"

        # advance the current LED one pot at a time
        if self.cur < len(self.pairs):
            li, pots = self.pairs[self.cur]
            active = pots[self.step] if self.step < len(pots) else pots[-1]
            in_window = abs(p[active] - self.targets[active]) <= DIAL_TOL
            if self.moved[active] and in_window:
                if self.step == 0 and len(pots) > 1:
                    self.step = 1                        # potA set -> slow blink, now potB
                    self.g.leds_desired[li] = "slow"
                    self.moved[pots[1]] = False          # force the player to turn potB
                else:
                    self.g.leds_desired[li] = "solid"    # potB set -> LED locks on
                    self.cur += 1
                    self.step = 0
                    if self.cur < len(self.pairs):
                        self.moved[self.pairs[self.cur][1][0]] = False

        if self.cur >= len(self.pairs):
            self.solved = True
            return "solved"
        return None


# name, seconds, lives, dial-lights, cables to cut, max lit buttons, random pots, anchors
DIFFICULTIES = [
    {"name": "EASY",   "secs": 300, "lives": 3, "dials": 1, "cables": 1, "buttons": 1, "dials_random": False, "anchors": 1},
    {"name": "MEDIUM", "secs": 240, "lives": 3, "dials": 2, "cables": 2, "buttons": 2, "dials_random": False, "anchors": 1},
    {"name": "HARD",   "secs": 180, "lives": 2, "dials": 3, "cables": 3, "buttons": 3, "dials_random": False, "anchors": 1},
    {"name": "EXPERT", "secs": 150, "lives": 2, "dials": 3, "cables": 4, "buttons": 4, "dials_random": True,  "anchors": 4},
]


def build_modules(g, diff, n_leds):
    io = g.io
    expert = diff["name"] == "EXPERT"
    mods = [ButtonsModule(g, diff["buttons"], expert=expert),
            SwitchesModule(g, anchors=diff["anchors"]),
            DialsModule(g, min(diff["dials"], n_leds), random_assign=diff["dials_random"])]
    if io.has_cables:
        mods.append(CablesModule(g, diff["cables"], expert=expert))
    dials = None                                         # buttons stay locked until dials done
    for m in mods:
        if isinstance(m, DialsModule):
            dials = m
    for m in mods:
        if isinstance(m, ButtonsModule):
            m.dials = dials
    return mods


# ----------------------------------------------------------------- effects

async def strike_effect(g):
    io = g.io
    g.effect = True
    g.lives[0] -= 1
    print("STRIKE - lives", g.lives[0])
    io.write_lines("*** STRIKE ***", "lives left: %d" % max(g.lives[0], 0))
    n = len(g.leds_desired)
    for _ in range(3):                                   # three hard flashes + buzz
        io.set_leds((1 << n) - 1)
        io.beep(True)
        await asyncio.sleep_ms(140)
        io.set_leds(0)
        io.beep(False)
        await asyncio.sleep_ms(110)
    await asyncio.sleep_ms(500)
    if g.lives[0] <= 0:
        g.dead = True
        g.over = True
    g.effect = False


async def solved_effect(g, label):
    io = g.io
    g.effect = True
    print("MODULE DISARMED:", label)
    io.write_lines(label + " down!", "nice")
    n = len(g.leds_desired)
    for i in range(n):                                   # happy upward sweep + rising blips
        io.set_leds(1 << i)
        io.beep(True)
        await asyncio.sleep_ms(90)
        io.beep(False)
        await asyncio.sleep_ms(50)
    io.set_leds(0)
    await asyncio.sleep_ms(500)
    g.effect = False


async def boom_effect(g):
    io = g.io
    g.effect = True
    n = len(g.leds_desired)
    io.write_lines("*** BOOM ***", "serial " + g.serial)
    io.beep(True)
    for _ in range(10):
        io.set_leds((1 << n) - 1)
        await asyncio.sleep_ms(90)
        io.set_leds(0)
        await asyncio.sleep_ms(90)
    io.beep(False)
    await asyncio.sleep_ms(400)
    g.effect = False


async def win_effect(g):
    io = g.io
    g.effect = True
    n = len(g.leds_desired)
    io.write_lines("** DEFUSED **", "time left %d:%02d" % (g.left // 60, g.left % 60))
    for _ in range(3):                                   # celebratory sweeps
        for i in range(n):
            io.set_leds(1 << i)
            io.beep(True)
            await asyncio.sleep_ms(70)
            io.beep(False)
            await asyncio.sleep_ms(30)
    io.set_leds(0)
    await asyncio.sleep_ms(600)
    g.effect = False


# ----------------------------------------------------------------- loops

async def hud_task(g):
    io = g.io
    cycle_at = 0
    ci = 0
    while not g.over:
        if g.effect:
            await asyncio.sleep_ms(60)
            continue
        now = time.ticks_ms()
        line1 = "%s %d:%02d L%d" % (g.serial, g.left // 60, g.left % 60, g.lives[0])
        remaining = [m.label for m in g.modules if not m.solved]
        if time.ticks_diff(g.focus_until, now) > 0 and g.focus_label in remaining:
            line2 = _marquee("NOW: " + g.focus_label, 0)
        elif remaining:
            if time.ticks_diff(cycle_at, now) <= 0:
                ci = (ci + 1) % len(remaining)
                cycle_at = time.ticks_add(now, 1400)
            ci %= len(remaining)
            line2 = _marquee("DISARM: " + remaining[ci], 0)
        else:
            line2 = _marquee("all clear", 0)
        io.write_lines(line1, line2)
        await asyncio.sleep_ms(80)


async def led_task(g):
    io = g.io
    while not g.over:
        if not g.effect:
            t = time.ticks_ms()
            for i, st in enumerate(g.leds_desired):
                if st == "solid":
                    on = True
                elif st == "fast":
                    on = (t // 130) % 2 == 0
                elif st == "slow":
                    on = (t // 500) % 2 == 0
                else:
                    on = False
                io.set_led(i, on)
        await asyncio.sleep_ms(40)
    io.set_leds(0)


async def timer_task(g):
    # The beep gets steadily more insistent: every 2 s early, then once a second
    # under a minute, twice a second under 30 s, three times a second under 10 s.
    end = time.ticks_add(time.ticks_ms(), g.seconds * 1000)
    next_beep = time.ticks_ms()
    while not g.over:
        now = time.ticks_ms()
        left_ms = time.ticks_diff(end, now)
        if left_ms < 0:
            left_ms = 0
        g.left = left_ms // 1000
        if left_ms <= 0:
            g.dead = True
            g.over = True
            return
        if not g.effect and time.ticks_diff(now, next_beep) >= 0:
            g.pulse(30)
            if left_ms <= 10000:
                interval = 333
            elif left_ms <= 30000:
                interval = 500
            elif left_ms <= 60000:
                interval = 1000
            else:
                interval = 2000
            next_beep = time.ticks_add(now, interval)
        await asyncio.sleep_ms(30)


async def engine(g):
    io = g.io
    while not g.over:
        if g.effect:
            await asyncio.sleep_ms(20)
            continue
        now = time.ticks_ms()
        if g._buzz_off and time.ticks_diff(g._buzz_off, now) <= 0:
            io.beep(False)
            g._buzz_off = 0
        for m in g.modules:
            if m.solved:
                continue
            ev = m.update()
            if ev == "solved":
                m.solved = True
                await solved_effect(g, m.label)
            elif ev == "strike":
                await strike_effect(g)
            if g.dead:
                break
        if not g.dead and all(m.solved for m in g.modules):
            g.defused = True
            g.over = True
        await asyncio.sleep_ms(25)


# ----------------------------------------------------------------- entry

async def play(io, difficulty):
    name = difficulty["name"]
    seconds = difficulty["secs"]
    lives = difficulty["lives"]
    random.seed(time.ticks_us())
    serial = make_serial()
    n_leds = len(io.cfg.get("leds") or [])
    g = Game(io, serial, seconds, lives, n_leds)
    g.modules = build_modules(g, difficulty, n_leds)
    print("=== GAME:", name, "serial", serial, "modules",
          [m.label for m in g.modules], "===")

    tasks = [asyncio.create_task(hud_task(g)),
             asyncio.create_task(led_task(g)),
             asyncio.create_task(timer_task(g))]
    try:
        await engine(g)
    finally:
        await asyncio.sleep_ms(60)
        for t in tasks:
            t.cancel()

    if g.defused:
        await win_effect(g)
        io.set_leds(0)
        io.show("Defused! %d:%02d left" % (g.left // 60, g.left % 60), "re-arming...")
    else:
        await boom_effect(g)
        io.set_leds(0)
        io.show("Boom", "re-arming...")
    await asyncio.sleep_ms(2200)
    # returns to game_mode, which loops back to the difficulty / arming screen
