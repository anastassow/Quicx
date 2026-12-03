"""The Quicx brand for the demo windows.

Colours are the tokens of quicx.dev (client/src/app/globals.css): one teal-ink
ground, a darker well for instruments, hairline rules, and Quicx orange as the
single accent. Type uses the site's three voices of Archivo (the condensed
display, the semi-condensed caps label, the reading text) and JetBrains Mono,
as static instances in fonts/ made from the variable fonts (SIL OFL).
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.join(HERE, "fonts")
ASSETS = os.path.join(HERE, "assets")


def hexc(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, t):
    """a colour between a and b, t from 0 to 1"""
    t = max(0.0, min(1.0, t))
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


# surfaces
BG = hexc("#0a171d")
BG2 = hexc("#0e1e25")
BG3 = hexc("#132730")
WELL = hexc("#061015")
LINE = mix(BG, (190, 222, 236), 0.085)          # hairline, as drawn over the ground
LINE_STRONG = mix(BG, (190, 222, 236), 0.16)
GRID = mix(BG2, (190, 222, 236), 0.07)

# text
TEXT = hexc("#edf2f5")
BODY = hexc("#c3ced5")
MUTED = hexc("#a1b0b9")
DIM = hexc("#7f909a")

# accent
ORANGE = hexc("#ff5700")
ORANGE_BRIGHT = hexc("#ff7a33")
ORANGE_DEEP = hexc("#c94401")
ON_ORANGE = hexc("#0a171d")
RED = hexc("#f26b5b")                            # the site's destructive colour: lost work
OTHER = MUTED                                    # the queue Quicx is compared with
WHITE = (255, 255, 255)

# value levels 0..15, cool to hot; 15 (critical) is almost white
_LEVEL_STOPS = [(0, hexc("#1c3540")), (6, hexc("#4a3a33")), (10, ORANGE_DEEP), (13, ORANGE), (15, hexc("#ffc9a8"))]


def _level(level):
    for (l0, c0), (l1, c1) in zip(_LEVEL_STOPS, _LEVEL_STOPS[1:]):
        if level <= l1:
            return mix(c0, c1, (level - l0) / (l1 - l0))
    return _LEVEL_STOPS[-1][1]


LEVELS = [_level(k) for k in range(16)]


def level_color(level):
    return LEVELS[max(0, min(15, int(level)))]


class Theme:
    """Fonts, the logo and the drawing helpers, for one pygame display."""

    SIZES = {
        "d56": ("Archivo-Display.ttf", 56), "d44": ("Archivo-Display.ttf", 44), "d34": ("Archivo-Display.ttf", 34),
        "d28": ("Archivo-Display.ttf", 28), "d22": ("Archivo-Display.ttf", 22),
        "l13": ("Archivo-Label.ttf", 13), "l12": ("Archivo-Label.ttf", 12), "l11": ("Archivo-Label.ttf", 11),
        "b17": ("Archivo-Regular.ttf", 17), "b15": ("Archivo-Regular.ttf", 15), "b14": ("Archivo-Regular.ttf", 14),
        "b13": ("Archivo-Regular.ttf", 13), "bm15": ("Archivo-Medium.ttf", 15), "bm14": ("Archivo-Medium.ttf", 14),
        "m15": ("JetBrainsMono-Regular.ttf", 15), "m13": ("JetBrainsMono-Regular.ttf", 13),
        "m12": ("JetBrainsMono-Regular.ttf", 12), "m11": ("JetBrainsMono-Regular.ttf", 11),
        "mm13": ("JetBrainsMono-Medium.ttf", 13), "mm22": ("JetBrainsMono-Medium.ttf", 22),
    }

    def __init__(self, pygame):
        self.pg = pygame
        self.f = {k: pygame.font.Font(os.path.join(FONTS, name), size) for k, (name, size) in self.SIZES.items()}
        self._cache = {}
        logo = pygame.image.load(os.path.join(ASSETS, "quicx-logo.png"))
        self.logo = logo.convert_alpha() if pygame.display.get_surface() else logo

    # ------------------------------------------------------------ text
    def render(self, s, font, color, tracking=0.0):
        key = (s, font, color, tracking)
        img = self._cache.get(key)
        if img is None:
            f = self.f[font]
            if tracking:
                # letter-spacing, as the site's caps labels have (0.07em)
                gap = tracking * f.get_height()
                glyphs = [f.render(ch, True, color) for ch in s]
                w = int(sum(g.get_width() for g in glyphs) + gap * max(0, len(glyphs) - 1)) + 1
                img = self.pg.Surface((max(1, w), f.get_height()), self.pg.SRCALPHA)
                x = 0.0
                for g in glyphs:
                    img.blit(g, (int(x), 0))
                    x += g.get_width() + gap
            else:
                img = f.render(s, True, color)
            if len(self._cache) > 4000:
                self._cache.clear()
            self._cache[key] = img
        return img

    def text(self, surf, s, font, color, pos, anchor="topleft", alpha=255):
        img = self.render(s, font, color)
        r = img.get_rect(**{anchor: pos})
        if alpha < 255:
            img = img.copy()
            img.set_alpha(alpha)
        surf.blit(img, r)
        return r

    def wrap(self, surf, s, font, color, pos, width, line_h=None):
        """text broken into lines no wider than width; returns the y below it"""
        f = self.f[font]
        line_h = line_h or f.get_linesize()
        x, y = pos
        line = ""
        for word in s.split():
            test = f"{line} {word}".strip()
            if line and f.size(test)[0] > width:
                self.text(surf, line, font, color, (x, y))
                y += line_h
                line = word
            else:
                line = test
        if line:
            self.text(surf, line, font, color, (x, y))
            y += line_h
        return y

    def caps(self, surf, s, color, pos, anchor="topleft", font="l12"):
        """the site's caps label: semi-condensed, semibold, tracked, uppercase"""
        img = self.render(s.upper(), font, color, 0.07)
        r = img.get_rect(**{anchor: pos})
        surf.blit(img, r)
        return r

    def display(self, surf, s, font, color, pos, anchor="topleft"):
        """the headline voice: condensed, black, uppercase"""
        return self.text(surf, s.upper(), font, color, pos, anchor)

    # ------------------------------------------------------------ shapes
    def panel(self, surf, rect, fill=BG2, border=LINE, radius=4):
        pg = self.pg
        pg.draw.rect(surf, fill, rect, border_radius=radius)
        if border:
            pg.draw.rect(surf, border, rect, 1, border_radius=radius)

    def glass(self, surf, rect, alpha=200, radius=4, border=True):
        pg = self.pg
        rect = pg.Rect(rect)
        ov = pg.Surface(rect.size, pg.SRCALPHA)
        pg.draw.rect(ov, (*WELL, alpha), ov.get_rect(), border_radius=radius)
        if border:
            pg.draw.rect(ov, (*LINE_STRONG, 255), ov.get_rect(), 1, border_radius=radius)
        surf.blit(ov, rect)

    def pill(self, surf, s, pos, fill=ORANGE, color=ON_ORANGE, anchor="topleft", font="l11", pad=(8, 3)):
        img = self.render(s.upper(), font, color, 0.07)
        r = img.get_rect()
        box = self.pg.Rect(0, 0, r.w + 2 * pad[0], r.h + 2 * pad[1])
        setattr(box, anchor, pos)
        self.pg.draw.rect(surf, fill, box, border_radius=3)
        surf.blit(img, (box.x + pad[0], box.y + pad[1]))
        return box

    def logo_at(self, surf, pos, height):
        w = int(self.logo.get_width() * height / self.logo.get_height())
        key = ("logo", height)
        img = self._cache.get(key)
        if img is None:
            img = self._cache[key] = self.pg.transform.smoothscale(self.logo, (w, height))
        surf.blit(img, pos)
        return self.pg.Rect(pos, (w, height))

    def bar(self, surf, rect, frac, color, back=LINE_STRONG):
        pg = self.pg
        rect = pg.Rect(rect)
        pg.draw.rect(surf, back, rect, border_radius=2)
        w = int(max(0.0, min(1.0, frac)) * rect.w)
        if w > 0:
            pg.draw.rect(surf, color, (rect.x, rect.y, w, rect.h), border_radius=2)

    def fit(self, window, screen, w, h):
        """draw the fixed-size screen centred and scaled into the window"""
        ww, wh = window.get_size()
        k = min(ww / w, wh / h)
        size = (int(w * k), int(h * k))
        img = screen if size == (w, h) else self.pg.transform.smoothscale(screen, size)
        window.fill(BG)
        window.blit(img, ((ww - size[0]) // 2, (wh - size[1]) // 2))


class Chart:
    """A small time chart drawn at twice the size and scaled down, so its lines
    are smooth; redrawn a few times a second, not every frame."""

    SS = 2

    def __init__(self, theme, rect, title, note="", every=0.25):
        pg = theme.pg
        self.t, self.rect, self.title, self.note, self.every = theme, pg.Rect(rect), title, note, every
        self.plot = pg.Rect(self.rect.x + 52, self.rect.y + 34, self.rect.w - 70, self.rect.h - 58)
        self.img = None
        self.at = -1e9
        self.labels = []            # (text, font, colour, pos, anchor) drawn crisp over the scaled lines

    def begin(self, now):
        if self.img is not None and now - self.at < self.every:
            return None
        self.at = now
        pg = self.t.pg
        self.labels = []
        s = pg.Surface((self.plot.w * self.SS, self.plot.h * self.SS), pg.SRCALPHA)
        return s

    def end(self, s):
        self.img = self.t.pg.transform.smoothscale(s, self.plot.size)

    def X(self, frac):
        return frac * self.plot.w * self.SS

    def Y(self, frac):
        return (1 - frac) * self.plot.h * self.SS

    def hline(self, s, frac, label, color=GRID):
        y = self.Y(frac)
        self.t.pg.draw.line(s, color, (0, y), (s.get_width(), y), self.SS)
        if label is not None:
            self.labels.append((label, "m11", DIM, (self.plot.x - 8, self.plot.y + y / self.SS), "midright"))

    def line(self, s, pts, color, width=2.5):
        pts = [(x, y) for x, y in pts]
        if len(pts) > 1:
            self.t.pg.draw.lines(s, color, False, pts, int(width * self.SS))
        if pts:
            self.t.pg.draw.circle(s, color, pts[-1], int(3.5 * self.SS))

    def label(self, text, font, color, pos_ss, anchor="bottomright"):
        x, y = pos_ss
        y = max(y, 18 * self.SS)          # never above the plot, where the title row is
        self.labels.append((text, font, color, (self.plot.x + x / self.SS, self.plot.y + y / self.SS), anchor))

    def end_labels(self, items, font="mm13", gap=17):
        """labels at the ends of several lines, pushed apart when they would overlap:
        items are (text, colour, (x, y) in the 2x surface)"""
        items = sorted(items, key=lambda it: it[2][1])
        ys = [it[2][1] for it in items]
        for k in range(1, len(ys)):
            if ys[k] - ys[k - 1] < gap * self.SS:
                ys[k] = ys[k - 1] + gap * self.SS
        for (text, color, (x, _)), y in zip(items, ys):
            self.label(text, font, color, (x - 10 * self.SS, y - 6 * self.SS))

    def draw(self, surf):
        t = self.t
        t.panel(surf, self.rect)
        t.caps(surf, self.title, MUTED, (self.rect.x + 16, self.rect.y + 13), font="l11")
        if self.note:
            t.caps(surf, self.note, DIM, (self.rect.right - 16, self.rect.y + 13), "topright", font="l11")
        if self.img is not None:
            surf.blit(self.img, self.plot)
        for text, font, color, pos, anchor in self.labels:
            t.text(surf, text, font, color, pos, anchor)
