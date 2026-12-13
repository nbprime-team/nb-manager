# -*- coding: utf-8 -*-
"""
main.py -- nbmanager, the file manager with a native ELF UI runtime.

Run it from the calculator's Python app:

    import main

The native fmui.elf (same directory) gets loaded through the debug device and
owns the framebuffer/text rendering; this file owns the file manager logic,
layout and input.  The interface follows the original Python file manager:
two panes, pixel touch scrolling and a non-wrapping viewer with a draggable
scrollbar.

Keys are PPL GETKEY / hpprime.keyboard() bit numbers (see HP_Prime_GETKEY.md).
Touch uses hpprime.mouse(); a drag is detected from position changes while the
finger is down, so it also works on the Python side without a native hook.
"""

import sys

# Prefer the directory containing this main.py.  A stale module with the old
# fmloader/hpfs name in the Python app cwd must not shadow ours.
try:
    _here = __file__
except NameError:
    _here = None
if _here:
    _cut = _here.rfind("\\")
    if _cut > 0:
        _dir = _here[:_cut]
        if _dir and _dir not in sys.path:
            sys.path.insert(0, _dir)

try:
    import hpprime
except Exception:
    hpprime = None

from nbmanager_fmloader import PrimeDebug, MemUtils, NativeRuntime, text_width
from nbmanager_hpfs import HPFileSystem

try:
    from nbmanager_build import BUILD_DATE
except Exception:
    BUILD_DATE = "unknown"

try:
    from nbmanager_log import BootLog
    BOOT = BootLog("main")
except Exception:
    class _Boot:
        def write(self, msg):
            pass
        def flush(self):
            pass
    BOOT = _Boot()

# ---------------------------------------------------------------------------
# geometry / colours (the original palette)
# ---------------------------------------------------------------------------
SCREEN_W = 320
SCREEN_H = 240
HEADER_H = 19
STATUS_H = 19
LIST_TOP = HEADER_H
LIST_BOTTOM = SCREEN_H - STATUS_H
ROW_H = 18
NROWS = (LIST_BOTTOM - LIST_TOP) // ROW_H       # 11
PANE_W = (SCREEN_W - 2) // 2                    # 159
PANE_GAP = 2
ICON_W = 15
PANE_SCROLL_W = 3
VIEW_LINE_H = 18
VIEW_SCROLL_W = 9
VIEW_SCROLL_MIN = 20
VIEW_TEXT_MAX = 65536
HEX_CHUNK = 4096

BG = 0xFFFFFF
HEAD = 0xDBEAFE
HEAD_TX = 0x111827
HEAD_IDLE = 0xF3F4F6
SEL = 0xBFDBFE
SEL_IDLE = 0xE0F2FE
TX = 0x111827
DIR = 0x1D4ED8
SZ = 0x6B7280
FOOT = 0xEFF6FF
DIV = 0xE5E7EB
FOLDER = 0x60A5FA
FOLDER_TAB = 0x3B82F6
FILE_EDGE = 0x9CA3AF
SCROLL = 0x93C5FD
SCROLL_THUMB = 0x2563EB
DLGB = 0x93C5FD
DLG = 0xFFFFFF
RED = 0xDC2626

LIGHT = {
    "BG": BG, "HEAD": HEAD, "HEAD_TX": HEAD_TX, "HEAD_IDLE": HEAD_IDLE,
    "SEL": SEL, "SEL_IDLE": SEL_IDLE, "TX": TX, "DIR": DIR, "SZ": SZ,
    "FOOT": FOOT, "DIV": DIV, "FOLDER": FOLDER, "FOLDER_TAB": FOLDER_TAB,
    "FILE_EDGE": FILE_EDGE, "SCROLL": SCROLL, "SCROLL_THUMB": SCROLL_THUMB,
    "DLGB": DLGB, "DLG": DLG, "RED": RED,
}
DARK = {
    "BG": 0x0F172A, "HEAD": 0x1E293B, "HEAD_TX": 0xE5E7EB,
    "HEAD_IDLE": 0x111827, "SEL": 0x1E40AF, "SEL_IDLE": 0x1E3A8A,
    "TX": 0xE5E7EB, "DIR": 0x60A5FA, "SZ": 0x94A3B8,
    "FOOT": 0x111827, "DIV": 0x334155, "FOLDER": 0x3B82F6,
    "FOLDER_TAB": 0x2563EB, "FILE_EDGE": 0x94A3B8,
    "SCROLL": 0x1E3A8A, "SCROLL_THUMB": 0x60A5FA,
    "DLGB": 0x334155, "DLG": 0x1E293B, "RED": 0xF87171,
}

# ---------------------------------------------------------------------------
# PPL GETKEY / keyboard() codes
# ---------------------------------------------------------------------------
K_UP, K_DOWN, K_LEFT, K_RIGHT = 2, 12, 7, 8
K_ENTER, K_ESC, K_BS, K_SPACE = 30, 4, 19, 49
K_A, K_B, K_C, K_D, K_E = 14, 15, 16, 17, 18
K_F, K_G, K_H, K_I, K_J, K_K = 20, 21, 22, 23, 24, 25
K_L, K_M, K_N, K_O = 26, 27, 28, 29
K_P, K_Q, K_R, K_S, K_T = 31, 32, 33, 34, 35
K_U, K_V, K_W, K_X = 37, 38, 39, 40
K_Y, K_Z = 42, 43


class KeyReader:
    """Edge detection + long-press repeat, same model as filebrowser."""

    REPEAT_DELAY = 18
    REPEAT_RATE = 4

    def __init__(self, hp):
        self.hp = hp
        self.prev = 0
        self.held = {}

    def poll(self):
        try:
            k = self.hp.keyboard()
        except Exception:
            k = 0
        acts = []
        for key in range(64):
            bit = 1 << key
            down = (k & bit) != 0
            was = (self.prev & bit) != 0
            if down and not was:
                self.held[key] = 0
                acts.append((key, False))
            elif down:
                h = self.held.get(key, 0) + 1
                self.held[key] = h
                if h >= KeyReader.REPEAT_DELAY and \
                        (h - KeyReader.REPEAT_DELAY) % KeyReader.REPEAT_RATE == 0:
                    acts.append((key, True))
            else:
                self.held[key] = 0
        self.prev = k
        return acts


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def human_size(n):
    if n < 1024:
        return "%dB" % n
    if n < 1024 * 1024:
        return "%.1fK" % (n / 1024.0)
    return "%.1fM" % (n / (1024.0 * 1024.0))


def attr_str(attr):
    return "%s%s%s%s%s" % (
        "D" if attr & 0x10 else "-",
        "R" if attr & 0x01 else "-",
        "H" if attr & 0x02 else "-",
        "S" if attr & 0x04 else "-",
        "A" if attr & 0x20 else "-")


def fit(s, max_w, gb=False):
    """Truncate a str/bytes to max_w pixels, appending ~."""
    if text_width(s, gb) <= max_w:
        return s
    suffix = "~" if isinstance(s, str) else b"~"
    if isinstance(s, str):
        while s and text_width(s + "~", gb) > max_w:
            s = s[:-1]
        return s + "~"
    data = bytes(s)
    cut = len(data)
    while cut > 0 and text_width(data[:cut] + b"~", gb) > max_w:
        cut -= 1
    return data[:cut] + b"~"


def fit_tail(s, max_w):
    """Keep the tail of a path, prefixing ~ (the directory matters)."""
    if text_width(s) <= max_w:
        return s
    i = 0
    while i < len(s) and text_width("~\\" + s[i:]) > max_w:
        i += 1
    return "~\\" + s[i:]


def join_path(cwd, name):
    if not cwd:
        cwd = "C:\\"
    if cwd.endswith("\\"):
        return cwd + name
    return cwd + "\\" + name


def parent_path(cwd):
    c = cwd.rstrip("\\")
    if len(c) <= 2:
        return c + "\\" if c else "C:\\"
    i = c.rfind("\\")
    if i <= 2:
        return c[:2] + "\\"
    return c[:i]


def resolve_path(cwd, target):
    if not target:
        return cwd
    t = target.replace("/", "\\").strip()
    if len(t) >= 2 and t[1] == ":":
        p = t
    elif t.startswith("\\"):
        p = (cwd[:2] if len(cwd) >= 2 and cwd[1] == ":" else "C:") + t
    else:
        p = join_path(cwd, t)
    drive = ""
    if len(p) >= 2 and p[1] == ":":
        drive = p[:2]
        rest = p[2:]
    else:
        rest = p
    out = []
    for part in rest.split("\\"):
        if not part or part == ".":
            continue
        if part == "..":
            if out:
                out.pop()
            continue
        out.append(part)
    res = drive + "\\" + "\\".join(out)
    return res if res else drive + "\\"


def python_cwd():
    """The MicroPython app's cwd, if the firmware's os module exposes it.

    uio.FileIO('fmui.elf') resolves against this directory; the firmware
    get_cwd()/W_FULLPATH calls can return a different one, which is exactly
    what made the old loader try the wrong absolute path.
    """
    try:
        import os
        if hasattr(os, "getcwd"):
            return os.getcwd()
    except Exception:
        pass
    return None


def is_text_name(name):
    n = name.lower()
    dot = n.rfind(".")
    if dot < 0:
        return False
    ext = n[dot + 1:]
    return ext in ("py", "pyw", "c", "h", "cpp", "hpp", "lua", "txt", "md",
                   "json", "ini", "csv", "log", "sh", "cfg", "app", "hpapp")


def slice_line(data, gb, xoff, view_w):
    """Return (bytes to send, pixel offset of the first sent char).

    Without this a 64 KB single-line file would be sent to the native
    renderer on every frame even though only one screenful is visible.
    UTF-8 and GB2312 are both walked one character at a time.
    """
    n = len(data)
    i = 0
    w = 0
    start = -1
    start_px = 0
    out = bytearray()
    while i < n:
        b = data[i]
        if b < 0x80:
            adv = 8
            used = 1
        else:
            if gb:
                adv = 16
                used = 2
            else:
                adv = 16
                if (b & 0xE0) == 0xC0:
                    used = 2
                elif (b & 0xF0) == 0xE0:
                    used = 3
                elif (b & 0xF8) == 0xF0:
                    used = 4
                else:
                    used = 1
        if start < 0:
            if w + adv > xoff:
                start = i
                start_px = w
            else:
                w += adv
                i += used
                continue
        out += data[i:i + used]
        w += adv
        i += used
        if w - xoff > view_w + 16:
            break
    if start < 0:
        return b"", 0
    return bytes(out), start_px


def looks_binary(data):
    if not data:
        return False
    bad = 0
    for b in data:
        if b == 0 or (b < 32 and b not in (9, 10, 13)):
            bad += 1
    return bad * 100 > len(data) * 3


class Pane:
    def __init__(self, cwd):
        self.cwd = cwd
        self.items = []
        self.sel = 0
        self.scroll_y = 0
        self.error = None


# ---------------------------------------------------------------------------
# the application
# ---------------------------------------------------------------------------
class App:
    def __init__(self):
        BOOT.stage("app init")
        BOOT.write("App.__init__ start")
        if hpprime is None:
            raise RuntimeError("hpprime unavailable")
        self.hp = hpprime
        self.dbg = PrimeDebug()
        BOOT.stage("debug opened")
        BOOT.write("debug opened")
        self.mem = MemUtils(self.dbg)
        self.fs = HPFileSystem(self.dbg, self.mem)
        BOOT.stage("fs ready")
        BOOT.write("fs ready")
        cwd = self.fs.get_cwd()
        if not cwd or cwd == "?":
            cwd = "C:\\"
        BOOT.write("get_cwd=%r" % (cwd,))
        if len(cwd) > 3:
            cwd = cwd.rstrip("\\")
        # get_cwd() is not reliable on every firmware, and the root may be
        # empty; start in the first directory that actually lists entries.
        def has_entries(path):
            try:
                return bool(self.fs.list_dir(path))
            except Exception:
                return False
        BOOT.write("cwd probe start")
        if not has_entries(cwd):
            for cand in ("C:\\DATA", "C:\\APPS", "C:\\", "A:\\", "D:\\"):
                if has_entries(cand):
                    cwd = cand
                    break
        self.base_dir = cwd
        BOOT.stage("base dir %r" % (cwd,))
        BOOT.write("base_dir=%r" % (cwd,))
        elf_full = join_path(cwd, "fmui.elf")
        elf_paths = []
        def add_elf(p):
            if p and p != "?" and p not in elf_paths:
                elf_paths.append(p)
        pc = python_cwd()
        if pc:
            add_elf(join_path(pc, "fmui.elf"))
        try:
            add_elf(self.fs.full_path("fmui.elf"))
        except Exception:
            pass
        add_elf(elf_full)
        add_elf(join_path(cwd, "nbmanager\\fmui.elf"))
        add_elf(join_path(cwd, "nbmanager\\nbmanager\\fmui.elf"))
        bases = ["C:\\DATA\\nbmanager", "C:\\DATA\\nbmanager.hpappdir",
                 "C:\\APPS\\nbmanager", "C:\\APPS\\nbmanager.hpappdir",
                 "C:\\DATA\\nbmanager\\nbmanager", "C:\\nbmanager",
                 "C:\\DATA", "C:\\APPS", "C:\\"]
        def add_existing(p):
            try:
                if self.fs.getattr(p) != -1:
                    add_elf(p)
                    return True
            except Exception:
                pass
            return False
        for base in bases:
            add_existing(join_path(base, "fmui.elf"))
        # Also find fmui.elf by listing the likely folders: this survives
        # double-unzipped folders or a renamed nbmanager directory.
        for base in [cwd, join_path(cwd, "nbmanager"),
                     join_path(cwd, "nbmanager\\nbmanager")] + bases:
            try:
                for it in self.fs.list_dir(base):
                    if not it["is_dir"] and it["name"].lower() == "fmui.elf":
                        add_elf(join_path(base, it["name"]))
            except Exception:
                pass
        add_elf("fmui.elf")
        if not elf_paths:
            for base in bases:
                add_elf(join_path(base, "fmui.elf"))
        BOOT.write("elf candidates=%d" % (len(elf_paths),))
        BOOT.stage("native load start")
        BOOT.write("native load start")
        try:
            self.rt = NativeRuntime(self.dbg, self.mem, "fmui.elf",
                                    elf_full, elf_paths=elf_paths,
                                    fs=self.fs, trace=BOOT)
        except Exception as e:
            BOOT.stage("native load FAILED")
            BOOT.write("native load FAILED: %r" % (e,))
            print("nbmanager native load failed: %s" % (e,))
            raise
        BOOT.stage("native loaded")
        BOOT.write("native loaded api=0x%08X" % (getattr(self.rt, "api_addr", 0),))
        self.gfx = self.rt.gfx

        self.panes = [Pane(cwd), Pane(cwd)]
        self.active = 0
        self.mode = "list"
        self.keys = KeyReader(self.hp)
        self.mouse_down = False
        self.mx = self.my = 0
        self.mx_start = self.my_start = 0
        self.moved = False
        self.drag_vy = 0
        self.fling_vy = 0
        self.tap_guard = 0
        # A list drag tracks the finger's absolute offset from where it went
        # down.  Summing per-sample dy made the list jump when one sample was
        # dropped or arrived late (fast drags), because the lost pixels were
        # simply never applied.
        self.drag_base_scroll = 0
        self.drag_base_y = 0
        self.up_miss = 0
        self.dirty_pane = None
        self.full_draw = True
        self.pane_drawn_scroll = [0, 0]
        self.pane_delta = 0
        self.long_frames = 0
        self.long_fired = False
        self.suppress_up = False
        self.touch_pane = 0
        self.touch_idx = -1
        self.touch_was_active = False
        self.touch_was_selected = False

        self.vname = ""
        self.vpath = ""
        self.vsize = 0
        self.vdata = b""
        self.vlines = []
        self.vwidths = []
        self.vmax_w = 0
        self.vgb = False
        self.vhex = False
        self.vhex_lines = []
        self.vchunk_off = 0
        self.vscroll_y = 0
        self.vxoff = 0
        self.vline_base = 0
        self.sb_drag = False
        self.sb_grab = 0

        self._last_draw_mode = None
        self.menu_sel = 0
        self.menu_target = -1
        self.app_menu_sel = 0
        self.header_press = False
        self.night = False
        self.info_idx = -1
        self.help_mode = False
        self.msg_title = ""
        self.msg_detail = ""
        self.msg_hint = ""
        self.quit = False
        BOOT.write("App.__init__ done")

    def apply_palette(self, dark):
        global BG, HEAD, HEAD_TX, HEAD_IDLE, SEL, SEL_IDLE, TX, DIR, SZ
        global FOOT, DIV, FOLDER, FOLDER_TAB, FILE_EDGE, SCROLL
        global SCROLL_THUMB, DLGB, DLG, RED
        c = DARK if dark else LIGHT
        BG = c["BG"]
        HEAD = c["HEAD"]
        HEAD_TX = c["HEAD_TX"]
        HEAD_IDLE = c["HEAD_IDLE"]
        SEL = c["SEL"]
        SEL_IDLE = c["SEL_IDLE"]
        TX = c["TX"]
        DIR = c["DIR"]
        SZ = c["SZ"]
        FOOT = c["FOOT"]
        DIV = c["DIV"]
        FOLDER = c["FOLDER"]
        FOLDER_TAB = c["FOLDER_TAB"]
        FILE_EDGE = c["FILE_EDGE"]
        SCROLL = c["SCROLL"]
        SCROLL_THUMB = c["SCROLL_THUMB"]
        DLGB = c["DLGB"]
        DLG = c["DLG"]
        RED = c["RED"]

    # ---------------- drawing wrappers ----------------
    def fill(self, x, y, w, h, c):
        self.gfx.fill(x, y, w, h, c)

    def text(self, x, y, s, c, gb=False):
        self.gfx.text(x, y, s, c, gb)

    def draw_begin(self):
        self.gfx.begin()

    def draw_end(self):
        self.gfx.flush()

    def fit(self, s, w, gb=False):
        return fit(s, w, gb)

    # ---------------- data ----------------
    def refresh(self, idx):
        p = self.panes[idx]
        BOOT.write("refresh start %r" % (p.cwd,))
        try:
            p.items = self.fs.list_dir(p.cwd)
            p.error = getattr(self.fs, "last_error", None)
        except Exception as e:
            p.items = []
            p.error = str(e)
        if p.sel >= len(p.items):
            p.sel = len(p.items) - 1
        if p.sel < 0:
            p.sel = 0
        self.clamp_pane(p)
        BOOT.write("refresh end %r: %d" % (p.cwd, len(p.items)))

    def refresh_all(self):
        self.refresh(0)
        self.refresh(1)

    def clamp_pane(self, p):
        maxy = len(p.items) * ROW_H - NROWS * ROW_H
        if maxy < 0:
            maxy = 0
        if p.scroll_y > maxy:
            p.scroll_y = maxy
        if p.scroll_y < 0:
            p.scroll_y = 0

    def ensure_visible(self, idx):
        p = self.panes[idx]
        top = p.sel * ROW_H
        bot = top + ROW_H
        if top < p.scroll_y:
            p.scroll_y = top
        elif bot > p.scroll_y + NROWS * ROW_H:
            p.scroll_y = bot - NROWS * ROW_H
        self.clamp_pane(p)

    def path_of(self, idx, item):
        return join_path(self.panes[idx].cwd, item["name"])

    # ---------------- list rendering ----------------
    def draw_icon(self, x, y, is_dir):
        if is_dir:
            self.fill(x + 3, y + 6, 10, 7, FOLDER)
            self.fill(x + 3, y + 4, 5, 3, FOLDER_TAB)
        else:
            self.fill(x + 5, y + 4, 7, 10, FILE_EDGE)
            self.fill(x + 6, y + 3, 5, 1, BG)

    def draw_scrollbar(self, x, top, h, count, nrows, scroll_y, w):
        if count <= nrows:
            return
        content = count * ROW_H
        view = nrows * ROW_H
        thumb = h * view // content
        if thumb < 12:
            thumb = 12
        maxs = content - view
        y = top + (h - thumb) * scroll_y // maxs if maxs > 0 else top
        self.fill(x, top, w, h, FOOT)
        self.fill(x, top, 1, h, DIV)
        self.fill(x + 1, y, w - 1, thumb, SCROLL)

    def draw_list(self):
        self.draw_begin()
        for i in range(2):
            p = self.panes[i]
            x = i * (PANE_W + PANE_GAP)
            active = (i == self.active)
            self.fill(x, 0, PANE_W, HEADER_H, HEAD if active else HEAD_IDLE)
            self.text(x + 3, 1, fit_tail(p.cwd, PANE_W - 6),
                      HEAD_TX if active else TX)
            self.fill(x, HEADER_H, PANE_W, LIST_BOTTOM - HEADER_H, BG)
            self.gfx.clip(x, LIST_TOP, PANE_W, LIST_BOTTOM - LIST_TOP)
            start = p.scroll_y // ROW_H
            off = p.scroll_y % ROW_H
            for r in range(NROWS + 1):
                idx = start + r
                if idx >= len(p.items):
                    break
                y = LIST_TOP + r * ROW_H - off
                it = p.items[idx]
                sel = (idx == p.sel)
                if sel:
                    self.fill(x, y, PANE_W, ROW_H, SEL if active else SEL_IDLE)
                self.draw_icon(x + 2, y + 1, it["is_dir"])
                color = DIR if it["is_dir"] else TX
                name = it["name"] + ("/" if it["is_dir"] else "")
                self.text(x + ICON_W + 2, y + 1,
                          fit(name, PANE_W - ICON_W - 6), color)
            self.gfx.reset_clip()
            self.draw_scrollbar(x + PANE_W - PANE_SCROLL_W, LIST_TOP,
                                LIST_BOTTOM - LIST_TOP, len(p.items), NROWS,
                                p.scroll_y, PANE_SCROLL_W)
            self.pane_drawn_scroll[i] = p.scroll_y
        self.fill(PANE_W, 0, PANE_GAP, SCREEN_H, DIV)

        # status bar
        self.fill(0, SCREEN_H - STATUS_H, SCREEN_W, STATUS_H, FOOT)
        p = self.panes[self.active]
        if p.items:
            it = p.items[p.sel]
            right = it["time"]
            if not it["is_dir"]:
                right = human_size(it["size"]) + "  " + right
            rw = text_width(right)
            left_w = SCREEN_W - 8 - rw
            if left_w < 80:
                left_w = 80
            head = "%d/%d %s" % (p.sel + 1, len(p.items), it["name"])
            self.text(3, SCREEN_H - STATUS_H + 2, fit(head, left_w), TX)
            self.text(SCREEN_W - 4 - rw,
                      SCREEN_H - STATUS_H + 2, right, SZ)
        else:
            note = p.error if getattr(p, "error", None) else "（空目录）"
            self.text(3, SCREEN_H - STATUS_H + 2, fit(note, 300),
                      RED if p.error else SZ)
        self.draw_end()

    def scroll_pane(self, i, delta):
        """Incremental pixel scroll using the native framebuffer shift.

        The native SCROLL command memmoves the pane's body by delta pixels;
        only the newly exposed band is filled and its rows are redrawn.  This
        is one native memmove plus one or two text rows per frame instead of
        a full 22-row Python command batch.
        """
        p = self.panes[i]
        body_h = LIST_BOTTOM - LIST_TOP
        if (not delta or abs(delta) >= body_h or
                self.pane_drawn_scroll[i] != p.scroll_y - delta):
            self.draw()
            return
        x = i * (PANE_W + PANE_GAP)
        active = (i == self.active)
        self.draw_begin()
        self.gfx.scroll(x, LIST_TOP, PANE_W, body_h, delta)
        if delta > 0:
            by = LIST_TOP + body_h - delta
            bh = delta
        else:
            by = LIST_TOP
            bh = -delta
        self.fill(x, by, PANE_W, bh, BG)
        self.gfx.clip(x, by, PANE_W, bh)
        start = p.scroll_y // ROW_H
        off = p.scroll_y % ROW_H
        for r in range(NROWS + 1):
            idx = start + r
            if idx >= len(p.items):
                break
            y = LIST_TOP + r * ROW_H - off
            if y + ROW_H <= by or y >= by + bh:
                continue
            it = p.items[idx]
            sel = (idx == p.sel)
            if sel:
                self.fill(x, y, PANE_W, ROW_H, SEL if active else SEL_IDLE)
            self.draw_icon(x + 2, y + 1, it["is_dir"])
            color = DIR if it["is_dir"] else TX
            name = it["name"] + ("/" if it["is_dir"] else "")
            self.text(x + ICON_W + 2, y + 1,
                      fit(name, PANE_W - ICON_W - 6), color)
        self.gfx.reset_clip()
        self.draw_scrollbar(x + PANE_W - PANE_SCROLL_W, LIST_TOP,
                            body_h, len(p.items), NROWS, p.scroll_y,
                            PANE_SCROLL_W)
        self.draw_end()
        self.pane_drawn_scroll[i] = p.scroll_y

    # ---------------- viewer ----------------
    def view_gutter_w(self):
        n = self.vline_base + len(self.vlines)
        if n < 1:
            n = 1
        digits = len(str(n))
        if digits < 3:
            digits = 3
        if digits > 5:
            digits = 5
        return 8 + digits * 8

    def view_body(self):
        return LIST_TOP, SCREEN_H - LIST_TOP

    def view_text_w(self):
        x = 2 if self.vhex else self.view_gutter_w() + 2
        w = SCREEN_W - VIEW_SCROLL_W - 1 - x
        return w if w > 0 else 0

    def view_content_lines(self):
        if self.vhex:
            return len(self.vhex_lines)
        return len(self.vlines)

    def view_content_h(self):
        return self.view_content_lines() * VIEW_LINE_H

    def view_max_scroll(self):
        body = SCREEN_H - LIST_TOP
        m = self.view_content_h() - body
        return m if m > 0 else 0

    def view_max_x(self):
        if self.vhex:
            return 0
        m = self.vmax_w - self.view_text_w() + 8
        return m if m > 0 else 0

    def view_thumb(self):
        top = LIST_TOP
        body = SCREEN_H - top
        content = self.view_content_h()
        if content <= body:
            return body, top
        h = body * body // content
        if h < VIEW_SCROLL_MIN:
            h = VIEW_SCROLL_MIN
        m = content - body
        y = top + (body - h) * self.vscroll_y // m
        return h, y

    def view_scroll_thumb(self, y, grab):
        h, ty = self.view_thumb()
        body = SCREEN_H - LIST_TOP
        travel = body - h
        if travel <= 0:
            return
        pos = y - grab - LIST_TOP
        if pos < 0:
            pos = 0
        if pos > travel:
            pos = travel
        self.vscroll_y = self.view_max_scroll() * pos // travel
        self.view_clamp()

    def view_clamp(self):
        m = self.view_max_scroll()
        if self.vscroll_y > m:
            self.vscroll_y = m
        if self.vscroll_y < 0:
            self.vscroll_y = 0
        mx = self.view_max_x()
        if self.vxoff > mx:
            self.vxoff = mx
        if self.vxoff < 0:
            self.vxoff = 0

    def view_open(self, idx):
        p = self.panes[self.active]
        if idx < 0 or idx >= len(p.items):
            return
        it = p.items[idx]
        if it["is_dir"]:
            return
        self.vname = it["name"]
        self.vpath = self.path_of(self.active, it)
        self.vsize = it["size"]
        self.vscroll_y = 0
        self.vxoff = 0
        self.vline_base = 0
        self.vchunk_off = 0
        self.sb_drag = False
        data = None
        try:
            data = self.fs.read_file(self.vpath, VIEW_TEXT_MAX)
        except Exception:
            data = None
        if data is None:
            self.vdata = b""
            self.vhex = False
            self.vlines = ["（读取失败）".encode("utf-8")]
            self.vwidths = [64]
            self.vmax_w = 64
            self.vgb = False
        elif not data:
            self.vdata = b""
            self.vhex = False
            self.vlines = ["（空文件）".encode("utf-8")]
            self.vwidths = [64]
            self.vmax_w = 64
            self.vgb = False
        elif not is_text_name(self.vname) and looks_binary(data):
            self.vdata = data
            self.view_hex_chunk(0)
            self.mode = "view"
            return
        else:
            self.vdata = data
            self.view_text_data(data)
        self.mode = "view"

    def view_text_data(self, data):
        txt = None
        for cut in range(4):
            try:
                txt = data[:len(data) - cut].decode("utf-8")
                break
            except Exception:
                txt = None
        if txt is not None:
            self.vgb = False
            parts = txt.replace("\r\n", "\n").split("\n")
            if parts and parts[-1] == "":
                parts.pop()
            self.vlines = [s.encode("utf-8") for s in parts]
        else:
            self.vgb = True
            parts = data.split(b"\n")
            if parts and parts[-1] == b"":
                parts.pop()
            for i in range(len(parts)):
                if parts[i].endswith(b"\r"):
                    parts[i] = parts[i][:-1]
            self.vlines = parts
        self.vwidths = []
        self.vmax_w = 0
        for line in self.vlines:
            w = text_width(line, self.vgb)
            self.vwidths.append(w)
            if w > self.vmax_w:
                self.vmax_w = w
        self.vhex = False
        self.view_clamp()

    def view_hex_chunk(self, off):
        data = None
        try:
            data = self.fs.read_file_chunk(self.vpath, off, HEX_CHUNK)
        except Exception:
            data = None
        if data is None:
            data = b""
        self.vchunk_off = off
        self.vhex = True
        self.vgb = False
        self.vhex_lines = []
        for i in range(0, len(data), 8):
            chunk = data[i:i + 8]
            hx = " ".join(["%02X" % b for b in chunk])
            asc = "".join([chr(b) if 32 <= b < 127 else "." for b in chunk])
            self.vhex_lines.append("%04X %-23s %s" %
                                   ((off + i) & 0xFFFF, hx, asc))
        self.vmax_w = 37 * 8
        self.view_clamp()

    def draw_view(self):
        self.draw_begin()
        self.fill(0, 0, SCREEN_W, HEADER_H, HEAD)
        off = self.vchunk_off if self.vhex else 0
        head = "%s  [%d/%d]" % (self.vname, off, self.vsize)
        self.text(3, 1, fit(head, SCREEN_W - 6), HEAD_TX)

        top = LIST_TOP
        body = SCREEN_H - top
        gw = 0 if self.vhex else self.view_gutter_w()
        self.fill(0, top, SCREEN_W, body, BG)
        if not self.vhex:
            self.fill(0, top, gw, body, FOOT)
            self.fill(gw - 1, top, 1, body, DIV)
        # scrollbar track
        sx = SCREEN_W - VIEW_SCROLL_W
        self.fill(sx, top, VIEW_SCROLL_W, body, HEAD)
        self.fill(sx, top, 1, body, DIV)
        th, ty = self.view_thumb()
        self.fill(sx + 1, ty, VIEW_SCROLL_W - 2, th, SCROLL_THUMB)

        tx = 2 if self.vhex else gw + 2
        tw = self.view_text_w()
        vrows = body // VIEW_LINE_H + 2
        start = self.vscroll_y // VIEW_LINE_H
        offy = self.vscroll_y % VIEW_LINE_H
        self.gfx.clip(tx, top, tw, body)
        if self.vhex:
            for r in range(vrows):
                i = start + r
                if i >= len(self.vhex_lines):
                    break
                y = top + r * VIEW_LINE_H - offy
                if y >= SCREEN_H:
                    break
                self.text(tx, y, self.vhex_lines[i], TX)
        else:
            for r in range(vrows):
                i = start + r
                if i >= len(self.vlines):
                    break
                y = top + r * VIEW_LINE_H - offy
                if y >= SCREEN_H:
                    break
                part, part_x = slice_line(self.vlines[i], self.vgb,
                                           self.vxoff, tw)
                if part:
                    self.text(tx - (self.vxoff - part_x), y, part, TX,
                              self.vgb)
        self.gfx.reset_clip()

        if not self.vhex:
            self.gfx.clip(0, top, gw - 1, body)
            for r in range(vrows):
                i = start + r
                if i >= len(self.vlines):
                    break
                y = top + r * VIEW_LINE_H - offy
                if y >= SCREEN_H:
                    break
                ln = str(self.vline_base + i + 1)
                self.text(gw - 4 - text_width(ln), y, ln, SZ)
            self.gfx.reset_clip()
        self.draw_end()

    # ---------------- info / help / dialogs ----------------
    def draw_info(self):
        self.draw_begin()
        self.fill(0, 0, SCREEN_W, HEADER_H, HEAD)
        self.text(3, 1, "文件信息", HEAD_TX)
        self.fill(0, HEADER_H, SCREEN_W, SCREEN_H - HEADER_H, BG)
        p = self.panes[self.active]
        if 0 <= self.info_idx < len(p.items):
            it = p.items[self.info_idx]
            full = self.path_of(self.active, it)
            rows = [
                ("名称：", it["name"]),
                ("路径：", full),
                ("大小：", "%s (%dB)" % (human_size(it["size"]), it["size"])
                 if not it["is_dir"] else "<目录>"),
                ("时间：", it["time"]),
                ("属性：", attr_str(it["attr"])),
                ("类型：", "目录" if it["is_dir"] else "文件"),
            ]
            y = HEADER_H + 3
            for key, val in rows:
                self.text(4, y, key, SZ)
                self.text(4 + text_width(key), y, fit(val, SCREEN_W - 8 -
                                                       text_width(key)), TX)
                y += ROW_H
        else:
            self.text(4, HEADER_H + 3, "（无）", TX)
        self.draw_end()

    def draw_help(self):
        self.draw_begin()
        self.fill(0, 0, SCREEN_W, HEADER_H, HEAD)
        self.text(3, 1, "帮助", HEAD_TX)
        self.fill(0, HEADER_H, SCREEN_W, SCREEN_H - HEADER_H, BG)
        lines = [
            " 上/下        选择",
            " 左/右        切换左/右栏",
            " 回车/v       打开文件或目录",
            " Esc/u        返回上一级",
            " c 复制到对侧  o 移动到对侧",
            " s 同目录到对侧  r 刷新",
            " Del/x 删除  y 重命名  m 新建目录",
            " i 信息  g 路径  h 帮助  q 退出",
            " 触屏：点选，拖动滚动",
            " 长按一行弹出操作菜单",
            " 长按标题栏打开应用菜单",
            " 查看器：拖动/滚动条  Esc 返回",
        ]
        y = HEADER_H + 2
        for s in lines:
            self.text(4, y, s, TX)
            y += 17
        self.draw_end()

    def draw_dialog(self, title, detail, hint):
        self.draw_begin()
        bw = 300
        bh = 2 + 2 * 17 + 8
        if detail:
            bh += 17
        bx = (SCREEN_W - bw) // 2
        by = (SCREEN_H - bh) // 2
        self.fill(bx + 3, by + 3, bw, bh, DIV)
        self.fill(bx, by, bw, bh, DLGB)
        self.fill(bx + 1, by + 1, bw - 2, bh - 2, DLG)
        self.fill(bx + 1, by + 1, bw - 2, 17, HEAD)
        self.text(bx + 6, by + 2, fit(title, bw - 12), HEAD_TX)
        y = by + 21
        if detail:
            self.text(bx + 6, y, fit(detail, bw - 12), TX)
            y += 17
        self.text(bx + 6, y, fit(hint, bw - 12), SZ)
        self.draw_end()

    def confirm(self, title, detail=""):
        self.draw_dialog(title, detail, "回车/y = 是    Esc/n = 否")
        prev = self.mouse_pos() is not None
        while True:
            for k, rep in self.keys.poll():
                if k in (K_ENTER, K_Y):
                    return True
                if k in (K_ESC, K_N):
                    return False
            pos = self.mouse_pos()
            down = pos is not None
            if down and not prev:
                return True
            prev = down
            self.pace()

    def message(self, title, detail="", hint="按任意键继续"):
        self.draw_dialog(title, detail, hint)
        prev = self.mouse_pos() is not None
        while True:
            for k, rep in self.keys.poll():
                return
            pos = self.mouse_pos()
            down = pos is not None
            if down and not prev:
                return
            prev = down
            self.pace()

    def ask_text(self, prompt, initial=""):
        self.draw_dialog(prompt, "", "在 Python 控制台输入，回车确认")
        try:
            s = input(prompt + " > ")
        except Exception:
            return None
        return s.strip()

    # ---------------- list actions ----------------
    def open_sel(self):
        p = self.panes[self.active]
        if not p.items:
            return
        it = p.items[p.sel]
        if it["is_dir"]:
            self.panes[self.active].cwd = self.path_of(self.active, it)
            self.panes[self.active].sel = 0
            self.panes[self.active].scroll_y = 0
            self.refresh(self.active)
        else:
            self.view_open(p.sel)

    def go_up(self):
        p = self.panes[self.active]
        up = parent_path(p.cwd)
        if up == p.cwd:
            return
        p.cwd = up
        p.sel = 0
        p.scroll_y = 0
        self.refresh(self.active)

    def switch_pane(self, idx, keep_view=False):
        """Make pane idx active.  keep_view=True is for a touch: scrolling
        the pane to reveal a selection that the user did not touch would look
        like the list jumping by itself."""
        if idx != self.active:
            self.active = idx
            if not keep_view:
                self.ensure_visible(idx)

    def do_delete(self):
        p = self.panes[self.active]
        if not p.items:
            return
        it = p.items[p.sel]
        if not self.confirm("删除 '%s'？" % it["name"]):
            return
        try:
            if it["is_dir"]:
                ok = self.fs.delete_recursive(self.path_of(self.active, it))
            else:
                ok = self.fs.delete(self.path_of(self.active, it))
        except Exception:
            ok = False
        if not ok:
            self.message("删除失败")
        self.refresh(0)
        self.refresh(1)

    def do_mkdir(self):
        name = self.ask_text("新建目录名")
        if not name:
            return
        path = join_path(self.panes[self.active].cwd, name)
        try:
            ok = self.fs.mkdir(path)
        except Exception:
            ok = False
        if not ok:
            self.message("创建失败")
        self.refresh(self.active)

    def do_rename(self):
        p = self.panes[self.active]
        if not p.items:
            return
        it = p.items[p.sel]
        name = self.ask_text("重命名为", it["name"])
        if not name or name == it["name"]:
            return
        src = self.path_of(self.active, it)
        dst = join_path(p.cwd, name)
        try:
            ok = self.fs.rename(src, dst)
        except Exception:
            ok = False
        if not ok:
            self.message("重命名失败")
        self.refresh(self.active)

    def do_path(self):
        target = self.ask_text("输入路径（C:\\、..、C:\\DATA）")
        if not target:
            return
        p = self.panes[self.active]
        p.cwd = resolve_path(p.cwd, target)
        p.sel = 0
        p.scroll_y = 0
        self.refresh(self.active)

    def transfer(self, move):
        src_pane = self.panes[self.active]
        dst_pane = self.panes[self.active ^ 1]
        if not src_pane.items:
            return
        if src_pane.cwd.rstrip("\\") == dst_pane.cwd.rstrip("\\"):
            self.message("两栏是同一目录")
            return
        it = src_pane.items[src_pane.sel]
        src = self.path_of(self.active, it)
        dst = join_path(dst_pane.cwd, it["name"])
        if it["is_dir"] and (dst + "\\").startswith(src + "\\"):
            self.message("目标在源目录之内")
            return
        if not self.confirm(("移动" if move else "复制") + " '%s' 到对侧？" % it["name"]):
            return
        BOOT.write("transfer move=%r src=%r dst=%r" % (move, src, dst))
        try:
            ok = False
            if move:
                ok = self.fs.rename(src, dst)
                if not ok:
                    ok = self.fs.copy_recursive(src, dst)
                    if ok:
                        self.fs.delete_recursive(src)
            else:
                ok = self.fs.copy_recursive(src, dst)
        except Exception:
            ok = False
        if not ok:
            self.message("复制失败")
        self.refresh(0)
        self.refresh(1)

    def sync_other(self):
        self.panes[self.active ^ 1].cwd = self.panes[self.active].cwd
        self.panes[self.active ^ 1].sel = 0
        self.panes[self.active ^ 1].scroll_y = 0
        self.refresh(self.active ^ 1)

    # ---------------- key dispatch ----------------
    def on_key_list(self, k, rep):
        p = self.panes[self.active]
        if k == K_UP:
            p.sel -= 1
            if p.sel < 0:
                p.sel = 0
            self.ensure_visible(self.active)
            return True
        if k == K_DOWN:
            p.sel += 1
            if p.sel >= len(p.items):
                p.sel = len(p.items) - 1 if p.items else 0
            self.ensure_visible(self.active)
            return True
        if rep:
            return False
        if k == K_ENTER:
            self.open_sel()
            return True
        if k == K_LEFT:
            self.switch_pane(0)
            return True
        if k == K_RIGHT:
            self.switch_pane(1)
            return True
        if k == K_U:
            self.go_up()
            return True
        if k == K_ESC:
            self.go_up()
            return True
        if k == K_Q:
            if self.confirm("退出 nbmanager？"):
                self.quit = True
            return True
        if k == K_V:
            self.view_open(p.sel)
            return True
        if k == K_I:
            self.info_idx = p.sel
            self.mode = "信息"
            return True
        if k == K_BS or k == K_X:
            self.do_delete()
            return True
        if k == K_M:
            self.do_mkdir()
            return True
        if k == K_G:
            self.do_path()
            return True
        if k == K_R:
            self.refresh(0)
            self.refresh(1)
            return True
        if k == K_Y:
            self.do_rename()
            return True
        if k == K_C:
            self.transfer(False)
            return True
        if k == K_O:
            self.transfer(True)
            return True
        if k == K_S:
            self.sync_other()
            return True
        if k == K_H:
            self.mode = "帮助"
            return True
        return False

    def on_key_view(self, k, rep):
        if k == K_UP:
            self.vscroll_y -= VIEW_LINE_H
            self.view_clamp()
            return True
        if k == K_DOWN:
            self.vscroll_y += VIEW_LINE_H
            self.view_clamp()
            return True
        if rep:
            return False
        if k == K_LEFT:
            if self.vhex:
                if self.vchunk_off > 0:
                    self.view_hex_chunk(max(0, self.vchunk_off - HEX_CHUNK))
                    self.vscroll_y = 0
                return True
            self.vxoff -= 32
            self.view_clamp()
            return True
        if k == K_RIGHT:
            if self.vhex:
                if self.vchunk_off + HEX_CHUNK < self.vsize:
                    self.view_hex_chunk(self.vchunk_off + HEX_CHUNK)
                    self.vscroll_y = 0
                return True
            self.vxoff += 32
            self.view_clamp()
            return True
        if k == K_ENTER or k == K_SPACE:
            self.vscroll_y += SCREEN_H - LIST_TOP
            self.view_clamp()
            return True
        if k == K_ESC or k == K_BS:
            self.mode = "list"
            return True
        return False

    def on_key_info(self, k, rep):
        if k in (K_ESC, K_ENTER, K_LEFT, K_BS) or k == K_I:
            self.mode = "list"
            return True
        return False

    def on_key(self, k, rep):
        if self.mode == "list":
            return self.on_key_list(k, rep)
        if self.mode == "view":
            return self.on_key_view(k, rep)
        if self.mode == "信息":
            return self.on_key_info(k, rep)
        if self.mode == "帮助":
            self.help_mode = False
            self.mode = "list"
            return True
        if self.mode == "about":
            self.mode = "list"
            return True
        return False

    # ---------------- touch ----------------
    def mouse_pos(self):
        try:
            m = self.hp.mouse()
        except Exception:
            return None
        if not m or not m[0]:
            return None
        try:
            return (int(m[0][0]), int(m[0][1]))
        except Exception:
            return None

    def pane_at(self, x):
        return 0 if x < PANE_W + PANE_GAP // 2 else 1

    def row_at(self, pane, y):
        if y < LIST_TOP or y >= LIST_BOTTOM:
            return -1
        idx = (pane.scroll_y + (y - LIST_TOP)) // ROW_H
        if idx < 0 or idx >= len(pane.items):
            return -1
        return idx

    def poll_touch(self):
        pos = self.mouse_pos()
        down = pos is not None
        acted = False
        # mouse() drops a sample now and then during a fast drag.  Treating
        # that as a finger lift ended the gesture and started inertia, so the
        # list kept moving while the finger was still down.  Swallow one miss.
        if (not down and self.mouse_down and self.moved and
                self.mode == "list" and self.up_miss < 1):
            self.up_miss += 1
            return False
        self.up_miss = 0
        if down:
            x, y = pos
            if not self.mouse_down:
                self.mouse_down = True
                BOOT.write("touch down %d,%d mode=%r" % (x, y, self.mode))
                self.mx = self.mx_start = x
                self.my = self.my_start = y
                self.moved = False
                self.long_frames = 0
                self.long_fired = False
                self.suppress_up = False
                self.drag_vy = 0
                self.fling_vy = 0
                self.dirty_pane = None
                self.pane_delta = 0
                if self.tap_guard > 0:
                    self.moved = True
                if self.mode == "menu":
                    i = self.menu_hit(x, y)
                    if i >= 0:
                        self.menu_sel = i
                        self.menu_activate(i)
                        self.mouse_down = False
                        self.full_draw = True
                        return True
                elif self.mode == "list":
                    self.touch_pane = self.pane_at(x)
                    self.header_press = (y < LIST_TOP)
                    self.touch_idx = (-1 if self.header_press else
                                      self.row_at(self.panes[self.touch_pane], y))
                    self.touch_was_active = (self.touch_pane == self.active)
                    self.touch_was_selected = (
                        self.touch_idx >= 0 and self.touch_was_active and
                        self.touch_idx == self.panes[self.touch_pane].sel)
                    self.drag_base_scroll = \
                        self.panes[self.touch_pane].scroll_y
                    self.drag_base_y = y
                    self.up_miss = 0
                    if not self.touch_was_active:
                        self.switch_pane(self.touch_pane, keep_view=True)
                        self.full_draw = True
                        return True
                elif self.mode == "appmenu":
                    i = self.app_menu_hit(x, y)
                    if i >= 0:
                        self.app_menu_sel = i
                        self.app_menu_activate(i)
                        self.mouse_down = False
                        self.full_draw = True
                        return True
                elif self.mode == "about":
                    pass
                elif self.mode == "view":
                    self.sb_drag = (x >= SCREEN_W - VIEW_SCROLL_W - 4 and
                                    y >= LIST_TOP)
                    if self.sb_drag:
                        th, ty = self.view_thumb()
                        if y >= ty and y < ty + th:
                            self.sb_grab = y - ty
                        else:
                            self.sb_grab = th // 2
                            self.view_scroll_thumb(y, self.sb_grab)
                            self.full_draw = True
                            return True
                elif self.mode in ("信息", "帮助"):
                    pass
            else:
                dx = x - self.mx
                dy = y - self.my
                adx = x - self.mx_start
                ady = y - self.my_start
                if adx < 0:
                    adx = -adx
                if ady < 0:
                    ady = -ady
                self.mx = x
                self.my = y
                if self.mode == "list" and self.mouse_down and not self.header_press:
                    p = self.panes[self.touch_pane]
                    if not self.moved and (adx > 4 or ady > 4):
                        self.moved = True
                    if self.moved:
                        before = p.scroll_y
                        p.scroll_y = self.drag_base_scroll - \
                            (y - self.drag_base_y)
                        self.clamp_pane(p)
                        if p.scroll_y != before:
                            step = p.scroll_y - before
                            self.drag_vy = self.drag_vy * 0.6 + step * 0.4
                            self.dirty_pane = self.touch_pane
                            self.pane_delta = step
                            acted = True
                elif self.mode == "view" and self.mouse_down:
                    if self.sb_drag:
                        self.view_scroll_thumb(y, self.sb_grab)
                        acted = True
                    else:
                        if not self.moved and (adx > 2 or ady > 2):
                            self.moved = True
                            self.vscroll_y -= (y - self.my_start)
                            if not self.vhex:
                                self.vxoff -= (x - self.mx_start)
                        elif self.moved:
                            self.vscroll_y -= dy
                            if not self.vhex:
                                self.vxoff -= dx
                        self.view_clamp()
                        self.full_draw = True
                        acted = True
                if not self.moved and not self.long_fired and self.mode == "list":
                    self.long_frames += 1
                    if self.long_frames >= 25:
                        self.long_fired = True
                        if self.header_press:
                            self.open_app_menu()
                        else:
                            self.open_menu(self.touch_idx)
                        self.suppress_up = True
                        self.full_draw = True
                        acted = True
        else:
            if self.mouse_down:
                self.mouse_down = False
                BOOT.write("touch up mode=%r moved=%r" % (self.mode, self.moved))
                if self.suppress_up:
                    self.suppress_up = False
                    self.moved = False
                    self.header_press = False
                    return False
                if self.mode == "list" and self.moved:
                    # release after a drag: keep the scroll, start inertia,
                    # and ignore a tap for a few frames.  Without the guard
                    # a one-frame mouse() dropout looked like a tap, selected
                    # a row and ensure_visible() snapped the list back.
                    self.fling_vy = self.drag_vy
                    if self.fling_vy > 28:
                        self.fling_vy = 28
                    elif self.fling_vy < -28:
                        self.fling_vy = -28
                    self.tap_guard = 12
                elif self.mode == "list" and not self.moved and self.touch_idx >= 0:
                    p = self.panes[self.touch_pane]
                    if self.touch_was_selected and self.touch_was_active:
                        self.open_sel()
                    else:
                        p.sel = self.touch_idx
                        self.ensure_visible(self.touch_pane)
                    self.fling_vy = 0
                    self.full_draw = True
                    acted = True
                elif self.mode == "view":
                    self.sb_drag = False
                elif self.mode == "信息":
                    self.mode = "list"
                    self.full_draw = True
                    acted = True
                elif self.mode == "帮助":
                    self.help_mode = False
                    self.mode = "list"
                    self.full_draw = True
                    acted = True
                elif self.mode == "about":
                    self.mode = "list"
                    self.full_draw = True
                    acted = True
                self.moved = False
                self.drag_vy = 0
                self.header_press = False
        return acted

    # ---------------- context menu ----------------
    def open_menu(self, idx):
        p = self.panes[self.active]
        if idx < 0 or idx >= len(p.items):
            return
        p.sel = idx
        self.ensure_visible(self.active)
        self.menu_target = idx
        self.menu_sel = 0
        self.mode = "menu"

    def menu_items(self):
        return ["打开", "复制到对侧", "移动到对侧",
                "重命名", "删除", "信息", "取消"]

    def menu_hit(self, x, y):
        w = 210
        h = (1 + 7) * ROW_H + 6
        mx = (SCREEN_W - w) // 2
        my = (SCREEN_H - h) // 2
        if x < mx or x >= mx + w or y < my or y >= my + h:
            return -1
        rel = y - (my + ROW_H + 2)
        if rel < 0:
            return -1
        i = rel // ROW_H
        return i if 0 <= i < 7 else -1

    def draw_menu(self):
        self.draw_begin()
        w = 210
        h = (1 + 7) * ROW_H + 6
        mx = (SCREEN_W - w) // 2
        my = (SCREEN_H - h) // 2
        self.fill(mx + 3, my + 3, w, h, DIV)
        self.fill(mx, my, w, h, DLGB)
        self.fill(mx + 1, my + 1, w - 2, h - 2, DLG)
        self.fill(mx + 1, my + 1, w - 2, ROW_H, HEAD)
        p = self.panes[self.active]
        name = p.items[self.menu_target]["name"] if 0 <= self.menu_target < len(p.items) else ""
        self.text(mx + 6, my + 2, fit(name, w - 12), HEAD_TX)
        for i, label in enumerate(self.menu_items()):
            y = my + ROW_H + 2 + i * ROW_H
            if i == self.menu_sel:
                self.fill(mx + 2, y, w - 4, ROW_H, SEL)
            self.text(mx + 8, y + 1, label, TX)
        self.draw_end()

    def menu_activate(self, i):
        self.mode = "list"
        p = self.panes[self.active]
        if not (0 <= self.menu_target < len(p.items)):
            return
        p.sel = self.menu_target
        if i == 0:
            self.open_sel()
        elif i == 1:
            self.transfer(False)
        elif i == 2:
            self.transfer(True)
        elif i == 3:
            self.do_rename()
        elif i == 4:
            self.do_delete()
        elif i == 5:
            self.info_idx = self.menu_target
            self.mode = "信息"

    # ---------------- header (app) menu / about ----------------
    def open_app_menu(self):
        self.app_menu_sel = 0
        self.mode = "appmenu"

    def app_menu_items(self):
        return ["对侧同步路径", "信息", "夜间模式", "关于"]

    def app_menu_hit(self, x, y):
        w = 230
        h = (1 + 4) * ROW_H + 6
        mx = (SCREEN_W - w) // 2
        my = (SCREEN_H - h) // 2
        if x < mx or x >= mx + w or y < my or y >= my + h:
            return -1
        rel = y - (my + ROW_H + 2)
        if rel < 0:
            return -1
        i = rel // ROW_H
        return i if 0 <= i < 4 else -1

    def draw_app_menu(self):
        self.draw_begin()
        w = 230
        h = (1 + 4) * ROW_H + 6
        mx = (SCREEN_W - w) // 2
        my = (SCREEN_H - h) // 2
        self.fill(mx + 3, my + 3, w, h, DIV)
        self.fill(mx, my, w, h, DLGB)
        self.fill(mx + 1, my + 1, w - 2, h - 2, DLG)
        self.fill(mx + 1, my + 1, w - 2, ROW_H, HEAD)
        p = self.panes[self.active]
        self.text(mx + 6, my + 2, fit(p.cwd, w - 12), HEAD_TX)
        for i, label in enumerate(self.app_menu_items()):
            y = my + ROW_H + 2 + i * ROW_H
            if i == self.app_menu_sel:
                self.fill(mx + 2, y, w - 4, ROW_H, SEL)
            self.text(mx + 8, y + 1, label, TX)
        self.draw_end()

    def app_menu_activate(self, i):
        BOOT.write("app menu item=%d" % (i,))
        self.mode = "list"
        p = self.panes[self.active]
        if i == 0:
            self.sync_other()
        elif i == 1:
            if p.items:
                self.info_idx = p.sel
                self.mode = "信息"
            else:
                self.message("当前目录为空")
        elif i == 2:
            self.night = not self.night
            self.apply_palette(self.night)
        elif i == 3:
            self.mode = "about"

    def draw_about(self):
        self.draw_begin()
        w = 280
        h = 64
        x = (SCREEN_W - w) // 2
        y = (SCREEN_H - h) // 2
        self.fill(x + 3, y + 3, w, h, DIV)
        self.fill(x, y, w, h, DLGB)
        self.fill(x + 1, y + 1, w - 2, h - 2, DLG)
        line1 = "nbManager (c) nbprime team."
        line2 = "build %s" % BUILD_DATE
        self.text(x + (w - text_width(line1)) // 2, y + 12, line1, TX)
        self.text(x + (w - text_width(line2)) // 2, y + 34, line2, SZ)
        self.draw_end()

    # ---------------- main loop ----------------
    def draw(self):
        if self._last_draw_mode != self.mode:
            BOOT.write("draw mode=%r" % (self.mode,))
            self._last_draw_mode = self.mode
        if self.mode == "view":
            self.draw_view()
        elif self.mode == "信息":
            self.draw_info()
        elif self.mode == "帮助":
            self.draw_help()
        elif self.mode == "menu":
            self.draw_menu()
        elif self.mode == "appmenu":
            self.draw_app_menu()
        elif self.mode == "about":
            self.draw_about()
        else:
            self.draw_list()

    def pace(self):
        try:
            self.hp.eval("WAIT(0.016)")
        except Exception:
            pass

    def run(self):
        BOOT.stage("run start")
        BOOT.write("run start")
        self.refresh_all()
        BOOT.stage("first draw")
        BOOT.write("refresh_all done")
        BOOT.write("first draw start")
        self.draw()
        BOOT.stage("running")
        BOOT.write("first draw done")
        while not self.quit:
            self.full_draw = False
            acted = False
            if self.tap_guard > 0:
                self.tap_guard -= 1

            # Inertia after a list drag.  It runs before input so a new touch
            # (which clears fling_vy on press) stops it immediately.
            if self.mode == "list" and self.fling_vy:
                p = self.panes[self.active]
                step = int(self.fling_vy)
                if step == 0:
                    step = 1 if self.fling_vy > 0 else -1
                before = p.scroll_y
                p.scroll_y += step
                self.clamp_pane(p)
                if p.scroll_y == before:
                    self.fling_vy = 0
                else:
                    self.dirty_pane = self.active
                    self.pane_delta = p.scroll_y - before
                    acted = True
                    self.fling_vy *= 0.86
                    if self.fling_vy < 0:
                        if self.fling_vy > -0.6:
                            self.fling_vy = 0
                    elif self.fling_vy < 0.6:
                        self.fling_vy = 0

            for k, rep in self.keys.poll():
                BOOT.write("key %d mode=%r rep=%r" % (k, self.mode, rep))
                if self.mode == "menu":
                    if k == K_UP:
                        self.menu_sel = (self.menu_sel - 1) % 7
                        acted = True
                        self.full_draw = True
                    elif k == K_DOWN:
                        self.menu_sel = (self.menu_sel + 1) % 7
                        acted = True
                        self.full_draw = True
                    elif k == K_ENTER:
                        self.menu_activate(self.menu_sel)
                        acted = True
                        self.full_draw = True
                    elif k in (K_ESC, K_BS):
                        self.mode = "list"
                        acted = True
                        self.full_draw = True
                elif self.mode == "appmenu":
                    if k == K_UP:
                        self.app_menu_sel = (self.app_menu_sel - 1) % 4
                        acted = True
                        self.full_draw = True
                    elif k == K_DOWN:
                        self.app_menu_sel = (self.app_menu_sel + 1) % 4
                        acted = True
                        self.full_draw = True
                    elif k == K_ENTER:
                        self.app_menu_activate(self.app_menu_sel)
                        acted = True
                        self.full_draw = True
                    elif k in (K_ESC, K_BS):
                        self.mode = "list"
                        acted = True
                        self.full_draw = True
                elif self.mode == "帮助":
                    if not rep:
                        self.help_mode = False
                        self.mode = "list"
                        acted = True
                        self.full_draw = True
                else:
                    if self.on_key(k, rep):
                        self.fling_vy = 0
                        acted = True
                        self.full_draw = True
            if self.poll_touch():
                acted = True
            if acted:
                if (self.full_draw or self.mode != "list" or
                        self.dirty_pane is None or not self.pane_delta):
                    self.draw()
                else:
                    self.scroll_pane(self.dirty_pane, self.pane_delta)
                self.dirty_pane = None
                self.pane_delta = 0
            self.pace()
        self.rt.close()
        self.fs.close()


def run():
    BOOT.write("module run()")
    try:
        App().run()
    except Exception as e:
        BOOT.write("FATAL %r" % (e,))
        try:
            sys.print_exception(e)
        except Exception:
            pass
        raise


# The calculator's Python app runs the module on import (like filebrowser).
run()
