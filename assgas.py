#!/usr/bin/env python3
"""
ASS-GAS  -  a compound-name brainstormer for the terminal.

Two random dictionary words slide in from opposite edges and meet in the
middle. Keep the good ones, skip the rest, and get your shortlist on exit.

Keys
  k            keep / un-keep the current compound
  space  →  n  next pair
  p  ←         previous pair
  q  Q  Esc    quit and print everything you kept

Usage
  python3 assgas.py [--dict PATH] [--min N] [--max N] [--seed N]
"""
import argparse
import curses
import os
import random
import sys

# Make Esc respond instantly instead of waiting ~1s for an escape sequence.
os.environ.setdefault("ESCDELAY", "25")

DICT_PATHS = [
    "/usr/share/dict/words",
    "/usr/dict/words",
    "/usr/share/dict/american-english",
    "/usr/share/dict/british-english",
]

# Used when no system dictionary exists (e.g. Windows, slim containers).
FALLBACK_WORDS = """
acorn alpine amber anchor angle apex arch arrow ash aspen atlas aura axis
badger bamboo banner barn basil beacon beam bear bee bell birch bird blade
blaze bloom blue bolt bone book boost bough box branch brave breeze brick
bridge bright brook buck bud bunny burrow butter cabin cactus canyon cape
cargo cedar chalk charm cherry chime cider cinder circle citrus clay cliff
cloud clover coast cobalt comet copper coral cove crane crate creek crest
crow crown crystal cub cypress dawn deer delta den dew dock dove drift drum
dune dusk eagle echo ember fable falcon fern field fig finch fir flame flare
flint flock flow foam fog forge fort fox frost fruit gale garnet gate gem
ginger glade glass glen glow gold goose grain granite grove gull harbor hare
hatch haven hawk hazel heart hearth heron hill hive hollow honey hook horn
husk ink iris iron island ivy jade jay jet jolly juniper kelp kettle key kite
knot lake lamp lantern lark leaf ledge lemon light lilac lily lime linen lion
lodge loop lotus lunar lynx maple marble marsh meadow mesa mint mist moon
moss moth nest nimble north nova nugget oak oasis ocean olive onyx opal orbit
orchid otter owl paddle palm panda paper peach peak pearl pebble pepper pike
pine pixel plum pocket pond poppy prism pulse quail quartz quest quill rabbit
rain raven reed reef ridge ripple river robin rocket root rose ruby rune
saddle saffron sage salt sand scout sea seed shadow shell shore silk silver
sky slate snow sol spark sparrow spire spring sprout spruce star stone storm
stream summit sun swan swift tide tiger timber torch trail tree tulip tundra
umber vale valley velvet vine violet wave willow wind wing winter wolf wren
yarrow zephyr zest
""".split()

# Nobody remembers what it stands for, so it gets a new meaning every launch.
BACKRONYMS = [
    "Automatic Syllable Smasher - Generator of App Sobriquets",
    "Arbitrary String Splicer - Get A Startup",
    "Assorted Silly Syllables - Gloriously Assembled Swiftly",
    "Another Startup Suggestion - Guaranteed Almost Sellable",
    "Absurd Semantic Squisher - Great At Startups",
    "Amalgamated Semi-Sensible Suggestions - Good Ones Are Scarce",
]

KEY_ESC = 27


def load_words(path, min_len, max_len):
    """Load lowercase alphabetic words from a dictionary file (skips proper nouns)."""
    candidates = [path] if path else DICT_PATHS
    for p in candidates:
        try:
            with open(p, encoding="utf-8", errors="ignore") as f:
                words = {
                    w for w in (line.strip() for line in f)
                    # plain a-z only: skips proper nouns, accents, apostrophes
                    # (str.isascii() would be neater but needs Python 3.7+)
                    if min_len <= len(w) <= max_len
                    and all("a" <= c <= "z" for c in w)
                }
            if len(words) >= 50:
                return sorted(words), p
        except OSError:
            continue
    if path:
        print(f"Couldn't use dictionary '{path}', falling back to built-in words.",
              file=sys.stderr)
    words = [w for w in FALLBACK_WORDS if min_len <= len(w) <= max_len] or FALLBACK_WORDS
    return words, "built-in list"


class App:
    def __init__(self, scr, words, source, rng):
        self.scr = scr
        self.words = words
        self.source = source
        self.rng = rng
        self.backronym = rng.choice(BACKRONYMS)
        self.history = []   # list of (word1, word2)
        self.idx = -1
        self.saved = []     # kept (word1, word2) pairs, in the order they were kept

        try:
            curses.curs_set(0)
        except curses.error:
            pass
        scr.keypad(True)
        self.colors = {}
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
                bg = -1
            except curses.error:
                bg = curses.COLOR_BLACK
            for i, fg in enumerate(
                [curses.COLOR_MAGENTA, curses.COLOR_CYAN, curses.COLOR_YELLOW,
                 curses.COLOR_GREEN, curses.COLOR_WHITE], start=1):
                curses.init_pair(i, fg, bg)
            self.colors = {
                "title": curses.color_pair(1) | curses.A_BOLD,
                "w1": curses.color_pair(2) | curses.A_BOLD,
                "w2": curses.color_pair(3) | curses.A_BOLD,
                "kept": curses.color_pair(4) | curses.A_BOLD,
                "dim": curses.color_pair(5) | curses.A_DIM,
            }

    # ---------- helpers ----------
    def attr(self, name):
        return self.colors.get(name, curses.A_BOLD if name != "dim" else curses.A_DIM)

    def put(self, y, x, text, attr=0):
        """addstr that clips to the screen instead of crashing."""
        h, w = self.scr.getmaxyx()
        if not (0 <= y < h) or not text:
            return
        if x < 0:
            text, x = text[-x:], 0
        text = text[: max(0, w - x - (1 if y == h - 1 else 0))]
        if text and x < w:
            try:
                self.scr.addstr(y, x, text, attr)
            except curses.error:
                pass

    def read_key(self):
        """getch() that also decodes raw arrow sequences (ESC [ D / ESC O D).

        Some terminals send these even when curses expects the keypad form,
        and without this a left-arrow would look like a lone Esc and quit.
        """
        ch = self.scr.getch()
        if ch != KEY_ESC:
            return ch
        self.scr.nodelay(True)
        try:
            seq = []
            for _ in range(2):
                nxt = self.scr.getch()
                if nxt == -1:
                    break
                seq.append(nxt)
        finally:
            self.scr.nodelay(False)
        if len(seq) == 2 and seq[0] in (ord("["), ord("O")):
            return {ord("D"): curses.KEY_LEFT, ord("C"): curses.KEY_RIGHT}.get(seq[1], -1)
        if seq:            # Alt+key or unknown sequence: ignore rather than quit
            return -1
        return KEY_ESC     # a real, lone Esc press

    def center(self, y, text, attr=0):
        w = self.scr.getmaxyx()[1]
        self.put(y, max(0, (w - len(text)) // 2), text, attr)

    def random_pair(self):
        a, b = self.rng.sample(self.words, 2)
        return a, b

    @property
    def pair(self):
        return self.history[self.idx]

    def compound(self, pair=None):
        a, b = pair or self.pair
        return a + b

    def final_positions(self):
        w = self.scr.getmaxyx()[1]
        a, b = self.pair
        start = max(0, (w - len(a) - len(b)) // 2)
        return start, start + len(a)

    # ---------- drawing ----------
    def render(self, positions, done):
        s = self.scr
        s.erase()
        h, w = s.getmaxyx()
        a, b = self.pair
        mid = h // 2

        self.center(0, " A S S - G A S ", self.attr("title") | curses.A_REVERSE)
        self.center(1, self.backronym, self.attr("dim"))

        x1, x2 = positions
        self.put(mid, x1, a, self.attr("w1"))
        self.put(mid, x2, b, self.attr("w2"))

        if done:
            kept = self.pair in self.saved
            camel = a.capitalize() + b.capitalize()
            self.center(mid + 2, camel, self.attr("dim"))
            if kept:
                self.center(mid - 2, "* KEPT *", self.attr("kept"))

        self.center(h - 2, "[k] keep   [space/→] next   [p/←] back   [q/esc] quit",
                    self.attr("dim"))
        status = (f"pair {self.idx + 1}/{len(self.history)}   "
                  f"kept: {len(self.saved)}   words: {len(self.words):,} ({self.source})")
        self.center(h - 1, status, self.attr("dim"))
        s.refresh()

    def animate(self, frames=18, duration=0.42):
        """Slide the two words in from the edges; any keypress skips to the end."""
        w = self.scr.getmaxyx()[1]
        a, _ = self.pair
        end1, end2 = self.final_positions()
        beg1, beg2 = -len(a), w
        self.scr.timeout(max(1, int(duration / frames * 1000)))
        try:
            for i in range(1, frames + 1):
                t = i / frames
                e = 1 - (1 - t) ** 3  # ease-out cubic: fast start, gentle landing
                x1 = round(beg1 + (end1 - beg1) * e)
                x2 = round(beg2 + (end2 - beg2) * e)
                self.render((x1, x2), done=False)
                ch = self.scr.getch()
                if ch != -1:
                    curses.ungetch(ch)  # handle the key in the main loop
                    break
        finally:
            self.scr.timeout(-1)

    # ---------- actions ----------
    def go_next(self):
        if self.idx == len(self.history) - 1:
            self.history.append(self.random_pair())
        self.idx += 1
        self.animate()

    def go_prev(self):
        if self.idx > 0:
            self.idx -= 1
            self.animate()
        else:
            curses.flash()

    def toggle_keep(self):
        if self.pair in self.saved:
            self.saved.remove(self.pair)
        else:
            self.saved.append(self.pair)

    def run(self):
        self.go_next()
        while True:
            self.render(self.final_positions(), done=True)
            ch = self.read_key()
            if ch in (ord("q"), ord("Q"), KEY_ESC):
                return self.saved
            elif ch in (ord("k"), ord("K")):
                self.toggle_keep()
            elif ch in (ord(" "), ord("n"), ord("N"), curses.KEY_RIGHT):
                self.go_next()
            elif ch in (ord("p"), ord("P"), curses.KEY_LEFT):
                self.go_prev()
            # KEY_RESIZE and anything else: just redraw


def print_saved(saved):
    print()
    if not saved:
        print("  ASS-GAS: nothing kept. The world remains unnamed.")
        print()
        return
    print(f"  ASS-GAS: {len(saved)} name{'s' if len(saved) != 1 else ''} kept\n")
    width = max(len(a + b) for a, b in saved)
    for i, (a, b) in enumerate(saved, 1):
        print(f"  {i:>3}. {a + b:<{width}}   {a.capitalize()}{b.capitalize()}")
    print()


def main():
    ap = argparse.ArgumentParser(description="ASS-GAS: compound app-name brainstormer.")
    ap.add_argument("--dict", help="path to a word list (one word per line)")
    ap.add_argument("--min", type=int, default=3, help="minimum word length (default 3)")
    ap.add_argument("--max", type=int, default=7, help="maximum word length (default 7)")
    ap.add_argument("--seed", type=int, help="random seed for reproducible runs")
    args = ap.parse_args()

    words, source = load_words(args.dict, args.min, args.max)
    rng = random.Random(args.seed)

    holder = {}

    def session(scr):
        app = holder["app"] = App(scr, words, source, rng)
        return app.run()

    try:
        curses.wrapper(session)
    except KeyboardInterrupt:
        pass  # Ctrl-C still prints whatever was kept
    print_saved(holder["app"].saved if "app" in holder else [])


if __name__ == "__main__":
    main()

