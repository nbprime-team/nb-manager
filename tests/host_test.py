# -*- coding: utf-8 -*-
"""Host-side test for nbmanager's Python UI against fake hpprime/nbmanager_fmloader/nbmanager_hpfs.

Run: python3 tests/host_test.py
"""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CALC = os.path.join(ROOT, "calc")
sys.path.insert(0, CALC)

# A generated 1964-line fixture for the real-file viewer test; the first line
# is 696 px wide and contains "Python half" after the 200 px scroll point.
_MAIN_LINE = ('"""main.py fixture --------- Python half: ' + "x" * 87)[:87]
MAIN_FIXTURE = _MAIN_LINE.encode("utf-8") + b"\n" + b"line\n" * 1963

failures = []
def check(cond, what):
    print("%-62s %s" % (what, "ok" if cond else "FAIL"))
    if not cond:
        failures.append(what)


# ---------------------------------------------------------------------------
# fakes
# ---------------------------------------------------------------------------
class FakeHP:
    def __init__(self):
        self.mouse_value = None
        self.keys = 0
        self.eval_log = []

    def eval(self, s):
        self.eval_log.append(s)
        return None

    def keyboard(self):
        return self.keys

    def mouse(self):
        if self.mouse_value is None:
            return [[], []]
        x, y = self.mouse_value
        return [[x, y, x, y, 0], []]


class FakeGfx:
    def __init__(self):
        self.cmds = []
        self.begin_count = 0
        self.flush_count = 0

    def begin(self):
        self.begin_count += 1
        self.cmds = []
        self.clip(0, 0, 320, 240)

    def flush(self):
        self.flush_count += 1

    def fill(self, x, y, w, h, c):
        self.cmds.append(("fill", x, y, w, h, c))

    def hline(self, x, y, w, c):
        self.cmds.append(("hline", x, y, w, c))

    def vline(self, x, y, h, c):
        self.cmds.append(("vline", x, y, h, c))

    def pixel(self, x, y, c):
        self.cmds.append(("pixel", x, y, c))

    def scroll(self, x, y, w, h, dy):
        self.cmds.append(("scroll", x, y, w, h, dy))

    def text(self, x, y, s, c, gb=False):
        if isinstance(s, bytes):
            s = s.decode("utf-8", "replace")
        self.cmds.append(("text", x, y, s, c, gb))

    def clip(self, x, y, w, h):
        self.cmds.append(("clip", x, y, w, h))

    def reset_clip(self):
        self.cmds.append(("reset",))

    def close(self):
        pass

    def texts(self):
        return [c[3] for c in self.cmds if c[0] == "text"]


class FakeRuntime:
    def __init__(self, *args, **kw):
        self.gfx = FakeGfx()
    def close(self):
        pass


class FakeMem:
    def malloc(self, n): return 0x31000000
    def free(self, a): pass

class FakeDebug:
    def close(self): pass


class FakeFS:
    def __init__(self, *args, **kwargs):
        self.cwd = "C:\\DATA"
        self.tree = {
            "C:\\DATA": [
                {"name": "APP1", "size": 0, "attr": 0x10, "is_dir": True,
                 "time": "2025-01-01 12:00"},
                {"name": "notes.txt", "size": 26, "attr": 0x20, "is_dir": False,
                 "time": "2025-01-02 09:30"},
                {"name": "hello.py", "size": 500, "attr": 0x20, "is_dir": False,
                 "time": "2025-01-03 10:00"},
                {"name": "bin.dat", "size": 300, "attr": 0x20, "is_dir": False,
                 "time": "2025-01-04 11:00"},
                {"name": "main.py", "size": 57222, "attr": 0x20, "is_dir": False,
                 "time": "2025-01-05 12:00"},
            ],
            "C:\\DATA\\APP1": [
                {"name": "inner.txt", "size": 6, "attr": 0x20, "is_dir": False,
                 "time": "2025-02-01 08:00"},
            ],
            "C:\\": [],
        }
        self.files = {
            "C:\\DATA\\notes.txt": b"hello world\nsecond line\n",
            "C:\\DATA\\hello.py": (b"print('hi')\nsecond line\nthird\n" +
                                      b"x" * 100 + b"\n" +
                                      b"line\n" * 40),
            "C:\\DATA\\bin.dat": bytes(range(256)) + b"ABCDEFGH",
            "C:\\DATA\\APP1\\inner.txt": b"inner\n",
            "C:\\DATA\\main.py": MAIN_FIXTURE,
        }

    def get_cwd(self): return self.cwd
    def close(self): pass
    def list_dir(self, path):
        key = path
        if key.endswith("\\*.*"):
            key = key[:-4]
        if len(key) > 3:
            key = key.rstrip("\\")
        return list(self.tree.get(key, []))
    def read_file_chunk(self, path, off=0, size=512):
        d = self.files.get(path)
        return None if d is None else d[off:off + size]
    def read_file(self, path, limit=65536):
        d = self.files.get(path)
        return None if d is None else d[:limit]
    def getattr(self, path):
        for items in self.tree.values():
            for it in items:
                if path.endswith("\\" + it["name"]):
                    return it["attr"]
        return -1
    def mkdir(self, path): return True
    def delete(self, path): return True
    def delete_recursive(self, path): return True
    def rename(self, a, b): return True
    def copy_recursive(self, a, b): return True


# inject modules before loading main.py
hp = FakeHP()
sys.modules["hpprime"] = hp

fmloader = types.ModuleType("nbmanager_fmloader")
fmloader.PrimeDebug = lambda *a, **k: FakeDebug()
fmloader.MemUtils = lambda *a, **k: FakeMem()
fmloader.NativeRuntime = FakeRuntime
def _tw(s, gb=False):
    if isinstance(s, str):
        return sum(8 if ord(ch) < 0x80 else 16 for ch in s)
    return sum(8 if b < 0x80 else 16 for b in s)
fmloader.text_width = _tw
sys.modules["nbmanager_fmloader"] = fmloader

hpfs = types.ModuleType("nbmanager_hpfs")
hpfs.HPFileSystem = FakeFS
sys.modules["nbmanager_hpfs"] = hpfs

# load main.py without its final run()
src = open(os.path.join(CALC, "main.py"), encoding="utf-8").read()
src = src.replace("\n# The calculator's Python app runs the module on import (like filebrowser).\nrun()\n", "\n")
mod = types.ModuleType("nbmanager_main")
exec(compile(src, "main.py", "exec"), mod.__dict__)

fs = FakeFS()
app = mod.App()
app.fs = fs
app.refresh_all()
app.draw()
check(app.gfx.flush_count > 0, "list draws and flushes a native batch")
texts = app.gfx.texts()
check(any("APP1" in s for s in texts), "list shows a directory")
check(any("hello.py" in s for s in texts), "list shows a file")
check(any("C:\\DATA" in s for s in texts), "list shows the cwd in the header")

# paths
check(mod.parent_path("C:\\DATA") == "C:\\", "parent_path(C:\\DATA) -> C:\\")
check(mod.parent_path("C:\\DATA\\APP1") == "C:\\DATA", "parent_path(C:\\DATA\\APP1)")
check(mod.resolve_path("C:\\DATA", "..") == "C:\\", "resolve_path .. -> C:\\")
check(mod.resolve_path("C:\\DATA", "APP1") == "C:\\DATA\\APP1", "resolve_path child")

# keys: move, enter a directory, back up
app.panes[0].sel = 0
app.on_key_list(mod.K_ENTER, False)
check(app.panes[0].cwd == "C:\\DATA\\APP1", "Enter opens a directory")
app.go_up()
check(app.panes[0].cwd == "C:\\DATA", "go_up returns to the parent")
app.on_key_list(mod.K_RIGHT, False)
check(app.active == 1, "right switches to the second pane")
app.on_key_list(mod.K_LEFT, False)
check(app.active == 0, "left switches back")

# viewer: text
idx = [i for i, it in enumerate(app.panes[0].items) if it["name"] == "hello.py"][0]
app.panes[0].sel = idx
app.view_open(idx)
app.draw()
check(app.mode == "view" and not app.vhex, "text viewer opens")
texts = app.gfx.texts()
check(any("print('hi')" in s for s in texts), "viewer draws text without wrapping")
check(any("1" == s.strip() for s in texts), "viewer draws line numbers")

# touch drag in the viewer: 20 px up -> 20 px down
app.vscroll_y = 0
app.mouse_down = False
hp.mouse_value = (100, 100); app.poll_touch()
hp.mouse_value = (100, 80); app.poll_touch()
hp.mouse_value = None; app.poll_touch()
check(app.vscroll_y == 20, "touch drag 20 px up scrolls 20 px")

# horizontal drag
app.vscroll_y = 0
app.vxoff = 0
app.mouse_down = False
hp.mouse_value = (100, 100); app.poll_touch()
hp.mouse_value = (60, 100); app.poll_touch()
hp.mouse_value = None; app.poll_touch()
check(app.vxoff == 40, "touch drag 40 px left scrolls 40 px right")

# scrollbar drag
app.vscroll_y = 0
app.vxoff = 0
app.mouse_down = False
app.draw()
th, ty = app.view_thumb()
sx = 320 - 4
sy = ty + th // 2
hp.mouse_value = (sx, sy); app.poll_touch()
hp.mouse_value = (sx, sy + 40); app.poll_touch()
hp.mouse_value = None; app.poll_touch()
check(app.vscroll_y > 0, "dragging the viewer scrollbar scrolls")

# hex viewer
idx = [i for i, it in enumerate(app.panes[0].items) if it["name"] == "bin.dat"][0]
app.panes[0].sel = idx
app.view_open(idx)
app.draw()
check(app.vhex, "binary file opens as hex")
texts = app.gfx.texts()
check(any("0000" in s and "00 01 02" in s for s in texts), "hex viewer draws address/bytes/ascii")
app.vscroll_y = 0
app.mouse_down = False
hp.mouse_value = (100, 100); app.poll_touch()
hp.mouse_value = (100, 80); app.poll_touch()
hp.mouse_value = None; app.poll_touch()
check(app.vscroll_y == 20, "hex viewer drags vertically by pixels")

# list tap: first tap selects, second opens the selected row
app.mode = "list"
app.active = 0
app.panes[0].cwd = "C:\\DATA"
app.refresh(0)
app.panes[0].sel = 1
app.mouse_down = False
hp.mouse_value = (100, mod.LIST_TOP + 1); app.poll_touch()
hp.mouse_value = None; app.poll_touch()
check(app.panes[0].sel == 0, "tap selects the row")
app.mouse_down = False
hp.mouse_value = (100, mod.LIST_TOP + 1); app.poll_touch()
hp.mouse_value = None; app.poll_touch()
check(app.panes[0].cwd == "C:\\DATA\\APP1", "second tap opens the selected directory")

# the uploaded main.py: whole-file viewer, no wrap, horizontal scroll
app.mode = "list"
app.active = 0
app.panes[0].cwd = "C:\\DATA"
app.refresh(0)
idx = [i for i, it in enumerate(app.panes[0].items) if it["name"] == "main.py"][0]
app.panes[0].sel = idx
app.view_open(idx)
app.draw()
check(len(app.vlines) == 1964, "main.py viewer has 1964 lines")
check(app.vmax_w == 696, "main.py widest line is 696 px")
check(app.view_max_scroll() == 1964 * 18 - (240 - 19),
      "main.py vertical scroll range matches the viewport")
texts = app.gfx.texts()
check(any('"""main.py' in s for s in texts), "main.py first line is drawn")
app.vxoff = 200
app.draw()
check(any("Python half" in s for s in app.gfx.texts()), "horizontal scroll reaches later columns")
part, part_x = mod.slice_line(app.vlines[0], False, 40, 268)
check(part and part_x <= 40, "slice_line trims the off-screen prefix")
app.vxoff = 0
app.vscroll_y = 0
app.mouse_down = False
hp.mouse_value = (100, 100); app.poll_touch()
hp.mouse_value = (100, 80); app.poll_touch()
hp.mouse_value = None; app.poll_touch()
check(app.vscroll_y == 20, "main.py viewer drags 20 px")
app.vxoff = 0
app.vscroll_y = 0
app.mouse_down = False
app.draw()
th, ty = app.view_thumb()
sx = 320 - 4
sy = ty + th // 2
hp.mouse_value = (sx, sy); app.poll_touch()
hp.mouse_value = (sx, sy + 40); app.poll_touch()
hp.mouse_value = None; app.poll_touch()
check(app.vscroll_y > 0, "main.py viewer scrollbar drags")

# list drag: pixel scroll, inertia on release, and no tap after a drag
app.mode = "list"
app.active = 0
app.panes[0].items = [{"name": "f%03d" % i, "size": i, "attr": 0x20,
                       "is_dir": False, "time": "2025-01-01 00:00"}
                      for i in range(100)]
app.panes[0].sel = 0
app.panes[0].scroll_y = 0
app.panes[0].error = None
app.mouse_down = False
app.fling_vy = 0
app.drag_vy = 0
app.tap_guard = 0
hp.mouse_value = (50, 60); app.poll_touch()
hp.mouse_value = (50, 50); app.poll_touch()
hp.mouse_value = (50, 30); app.poll_touch()
check(app.panes[0].scroll_y == 30, "list drag scrolls by pixels")
hp.mouse_value = None; app.poll_touch()
check(app.fling_vy == 0, "one dropped mouse sample does not end a drag")
hp.mouse_value = None; app.poll_touch()
check(app.fling_vy > 0, "list release starts inertia")
check(app.panes[0].sel == 0, "list drag does not select a row")
check(app.tap_guard > 0, "list drag guards the next tap")
app.pane_drawn_scroll[0] = 0
app.scroll_pane(0, 30)
check(app.pane_drawn_scroll[0] == 30, "incremental pane scroll updates state")
check(any(c[0] == "scroll" for c in app.gfx.cmds),
      "incremental pane scroll uses native SCROLL")
hp.mouse_value = (50, 60); app.poll_touch()
hp.mouse_value = None; app.poll_touch()
hp.mouse_value = None; app.poll_touch()
check(app.panes[0].sel == 0, "tap right after a drag is ignored")

# a drag follows the finger's absolute offset, so a dropped sample cannot
# lose pixels and the list cannot drift away from the finger
app.mode = "list"; app.active = 0; app.mouse_down = False
app.tap_guard = 0; app.moved = False; app.fling_vy = 0; app.drag_vy = 0
app.panes[0].sel = 3
app.panes[0].scroll_y = 0
app.pane_drawn_scroll[0] = 0
hp.mouse_value = (50, 100); app.poll_touch()
hp.mouse_value = (50, 88); app.poll_touch()
hp.mouse_value = None; app.poll_touch()          # bogus drop
hp.mouse_value = (50, 60); app.poll_touch()
check(app.panes[0].scroll_y == 40,
      "drag after key selection follows the finger across a dropped sample")
check(app.panes[0].sel == 3, "dragging keeps the keyboard selection")

# touching the other pane must not scroll it to reveal its selection
app.mode = "list"; app.active = 0; app.mouse_down = False
app.panes[1].items = list(app.panes[0].items)
app.panes[1].sel = 50
app.panes[1].scroll_y = 20
hp.mouse_value = (200, 100); app.poll_touch()
check(app.active == 1, "touch on the other pane activates it")
check(app.panes[1].scroll_y == 20,
      "touch does not snap the other pane to its selection")
hp.mouse_value = (200, 80); app.poll_touch()
check(app.panes[1].scroll_y == 40, "drag in the other pane follows the finger")
hp.mouse_value = None; app.poll_touch()
hp.mouse_value = None; app.poll_touch()
app.panes[1].scroll_y = 20
app.active = 0
app.tap_guard = 0

# header long-press opens the app menu, then about/night/sync
app.mode = "list"
app.mouse_down = False
app.long_frames = 0
app.long_fired = False
app.tap_guard = 0
app.moved = False
app.header_press = False
hp.mouse_value = (50, 5); app.poll_touch()
for _ in range(25):
    hp.mouse_value = (50, 5); app.poll_touch()
check(app.mode == "appmenu", "long-press header opens app menu")
app.draw()
app.app_menu_sel = 3
app.app_menu_activate(3)
check(app.mode == "about", "about menu enters about box")
app.draw_about()
check(any("nbManager (c) nbprime team." in s for s in app.gfx.texts()),
      "about box has the copyright line")
check(any("build " in s for s in app.gfx.texts()),
      "about box has the build date")
app.mode = "list"
app.app_menu_activate(2)
check(app.night is True, "night mode toggles on")
check(mod.BG == 0x0F172A, "night palette applied")
app.app_menu_activate(2)
check(app.night is False and mod.BG == 0xFFFFFF, "night mode toggles back")

# info / menu / help draw without errors
app.mode = "list"
app.panes[0].cwd = "C:\\DATA"
app.refresh(0)
app.info_idx = 0
app.mode = "info"; app.draw(); check(app.gfx.flush_count > 0, "info page draws")
app.mode = "help"; app.draw(); check(app.gfx.flush_count > 0, "help page draws")
app.mode = "list"
app.open_menu(0); app.draw(); check(app.mode == "menu", "long-press menu opens")
app.menu_activate(6); check(app.mode == "list", "menu cancel returns to list")

print("\n%s (%d failure%s)" % ("NBMANAGER HOST TEST FAILED" if failures else "NBMANAGER HOST TEST PASSED",
                               len(failures), "" if len(failures) == 1 else "s"))
sys.exit(1 if failures else 0)
