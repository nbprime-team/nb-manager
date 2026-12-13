# nbmanager — Python file manager with a native ELF UI runtime

nbmanager is the workspace's Python file manager (`filebrowser`) rebuilt around a
small native ELF instead of PPL `RECT`/`TEXTOUT`/`BLIT` calls:

```
calculator Python app
  └─ import main                         calc/main.py
       ├─ HPFileSystem                   calc/nbmanager_hpfs.py  (wide-char firmware API)
       ├─ NativeRuntime                  calc/nbmanager_fmloader.py
       │    ├─ debug device: write_mem / call
       │    ├─ shellcode ELF loader      (primetcc / primeLua's proven blob)
       │    └─ fmui.elf → struct fmui_api
       └─ FM UI state + input            calc/main.py
            ├─ keyboard() / mouse()      Python side (PPL GETKEY codes)
            └─ command batch → fmui_render
                 └─ fmui.elf             src/fmui.c
                      ├─ get_lcd (svc 0x1008d) → 32-bit framebuffer
                      ├─ direct pixel fills (no FillRect syscall)
                      └─ Unifont 8x16 / 16x16 + GB2312 text
```

The Python side owns all file-manager logic, layout and input.  The ELF owns
the framebuffer and the Unifont/GB2312 renderer, which is what made the pure
Python version slow: every rect/text/blit went through a PPL string eval.

## Files

| File | Role |
|---|---|
| `src/fmui.c` | native renderer, command parser, API table |
| `src/svc.s` | `hp_svc_getlcd` (svc 0x1008d) |
| `src/font_uf.h`, `src/font_gb.h` | generated Unifont/GB2312 tables (generated tables) |
| `calc/main.py` | Python file manager UI (dual pane, viewer, touch, keys) |
| `calc/nbmanager_hpfs.py` | firmware wide-char file API extracted from `filebrowser` |
| `calc/nbmanager_fmloader.py` | debug-device ELF loader + batch drawing client |
| `host/host_test.c` | fake-LCD test for the native renderer |
| `tests/host_test.py` | fake-hpprime/hpfs test for the Python UI (also covers a generated 1964-line text viewer) |

## Build

```sh
make                 # fmui.elf (ARMv5TE PIE, ~312 KB text)
make host            # native renderer host test (fake 320x240 LCD)
python3 tests/host_test.py   # Python UI host test
make deploy          # -> ../dist/nbmanager/{fmui.elf,main.py,nbmanager_fmloader.py,nbmanager_hpfs.py}
```

Requirements: `arm-none-eabi-gcc`, Python 3.  The ELF is linked with
`-nostdlib -fPIC -pie` and then `tools/fix_relocs.py` folds any symbol
relocation into `R_ARM_RELATIVE`; the calculator loader applies those.
The Unifont/GB2312 headers are generated tables; regenerate them with the
workspace's font generator scripts and copy them into `src/`.

## Install / run

1. Copy the deployed `nbmanager` folder into the calculator's Python app workspace,
   e.g. `C:\DATA\nbmanager\` (it must contain `main.py`, `nbmanager_fmloader.py`, `nbmanager_hpfs.py`,
   `fmui_size.py`, `fmui.elf`, `nbmanager_build.py`, `nbmanager_log.py`).
2. Start the calculator's Python app, open `nbmanager/main.py` and run/import it.
3. The firmware must expose the `debug` device (the same debug-patched setup
   `filebrowser`/primeLua/primetcc use).

`main.py` gets the current absolute directory from the wide-char file API and
loads `fmui.elf` from there.  If the Python app's cwd is not the nbmanager folder,
move the files so `fmui.elf` sits next to `main.py`.

## Crash log

Every run starts a fresh boot log:

- `nbmanager.log` — Python/UI stages (`App.__init__`, `refresh`, `draw`,
  keys/touch, `native load start`, `first draw`, `FATAL ...`);
- `nbmanager.log.bak` — a second copy, so a reset while the first file is
  being truncated still leaves the previous complete log;
- `nbmanager.log.prev` — the previous boot's log, copied on the next start;
  use this if the calculator restarts and the current log is from the retry;
- `nbmanager-loader.log` — the native loader stages (`upload`, path probes,
  `calling shellcode loader`, `calling fmui_entry`, API magic).
  The same loader stages are also copied into `nbmanager.log` as `shellcode: ...`
  lines, so one file is usually enough.
- `nbmanager-stage.txt` — one short line, rewritten before every risky step
  (`app init`, `alloc ui buffers`, `lmalloc image 378360`, `call fmui_entry`,
  `create NativeGfx`, `first draw`, `running`).  It is tiny and separate from
  the byte log, so when the big log stops updating (write failed, or the
  device died mid-rewrite) this file still names the step that was about to
  run.

The ELF image allocation is read/write probed before the shellcode touches
it: after `lmalloc(image_size + 16)` the first and last word of the block are
written and read back (`image canary=0xA5A5A5A5/0x5A5A5A5A`).  A short or
already-recycled block is reported as an error instead of faulting in the
middle of the segment copy.  The UI buffers (8 KB command batch + 512 B
string scratch) are allocated *before* the image so the big allocation is not
competing with a fragmented heap tail.

If the app resets, open the newer/longer of `nbmanager.log` and
`nbmanager.log.bak`; its last line is the stage where the device died.
`fmui_entry` now validates the LCD descriptor pointer and returns 0 instead of
dereferencing a stale pointer after an unexpected reset.
If it ends at `calling fmui_entry`, the crash is in the native entry/LCD path;
if it ends at `draw mode='...'`, it is in native drawing.  If there is no boot
log at all, Python failed before the logger was created.

## Controls

- Dual MT-style panes; **left/right** switches pane, **enter/v** opens.
- **esc/u** up, **del/x** delete, **y** rename, **m** mkdir, **g** path,
  **r** refresh, **i** info, **h** help, **c** copy to the other pane,
  **o** move there, **s** sync the other pane.
- **Long-press a pane header** opens the app menu: **对侧同步路径**, **信息**,
  **夜间模式**, **关于**.  About is a centered box with only
  `nbManager (c) nbprime team.` and the real deploy date (`nbmanager_build.py`,
  generated by `tools/gen_build.py`).
- Copy (`c`) uses the firmware `_wcopy` syscall (0x10276), the same one the
  original Python FileManager uses; the old manual fread/fwrite loop was the
  reason copy returned failure while move (rename) worked.
- Touch: tap selects (tap the selected row again to open), drag scrolls pixel
  by pixel with inertia, long-press opens the action menu.  A short guard
  after a drag prevents a one-frame touch dropout from being treated as a tap
  and snapping the list back.
  A drag tracks the **absolute** finger offset from the touch-down point
  (`drag_base_scroll - (y - drag_base_y)`, clamped), not a sum of per-sample
  deltas: a dropped or late `mouse()` sample then cannot lose pixels, and the
  list cannot drift away from the finger.  One dropped sample in the middle
  of a drag is swallowed instead of ending the gesture (which used to start
  inertia while the finger was still down).  Touching the other pane switches
  to it without scrolling it to reveal its selection.
- List scrolling is incremental: the native `SCROLL` command memmoves the
  pane's framebuffer rectangle by the pixel delta and Python redraws only
  the newly exposed band (usually one or two rows), not all 22 rows.  The
  `pane_drawn_scroll` state forces a full redraw if anything desynchronizes.
- **q** quits; **esc** always goes up (no longer quits); **del/backspace** opens
  the delete confirmation.
- Viewer: no line wrapping; vertical/horizontal pixel drag, draggable
  scrollbar on the right; up/down one line, left/right 32 px (hex: 4 KB
  chunk), enter/space page, esc back.
- Text prompts (mkdir/rename/path) currently use the Python console `input()`;
  the rest of the UI is native.  This is the one intentionally unfinished
  piece (a drawn input dialog is the next step).

## Status / first device test

The native renderer and the Python UI pass host tests (`make host`,
`tests/host_test.py`, `tests/check_elf.py`), and the ARM ELF is a valid
PIE with only `R_ARM_RELATIVE` relocations.  The device-side load and the
direct framebuffer path have not been run on a G1 in this environment, so
the first device test should check, in order:

1. `NativeRuntime` loads `fmui.elf` (`fmui entry returned 0` means the
   loader/API pointer failed; the Python traceback names the step).
2. The first native draw appears (`get_lcd` found a 32-bit surface).
3. Touch drag / viewer scrollbar / hex vertical scroll.
4. `input()` prompts for mkdir/rename/path still work (the only remaining
   PPL console path).

### A directory looked empty

`hpfs.list_dir` is now a direct port of the original Python FileManager's
listing routine (not a native rewrite):

- 256-byte find context (the firmware writes more than the 38-byte struct);
- tries mask `0x37` first, then unions `0xFF` and `0x00`;
- if all masked passes are empty, calls `_wfindfirst` **without a mask**;
- keeps `last_error` and the UI shows it instead of silently saying "empty";
- the boot logger records `refresh start/end` in `nbmanager.log`.

`get_cwd` also accepts any result other than `-1`, matching the original.

### `fmui.elf load failed` / `entry=0x00000000`

The latest log line is not necessarily the real path: `full='C:\fmui.elf'` is
the **firmware** cwd, while the app's files are under
`C:\DATA\nbmanager.hpappdir\`.  The loader tries the absolute candidates and
logs every one, including the `.hpappdir` path.  `elf_memory_size=316368` only
proves that the **ELF header/PT_LOAD entries** are readable via MicroPython's
`uio`; it does not prove the whole file is present at the absolute path.

`fmui.elf` is now linked with the default **64 KiB** segment alignment (the
same layout primeLua's `lua.elf` uses), so its loader allocation is
**378,316 bytes** (`calc/fmui_size.py`).  The new log adds:

```
uio elf: size=314900 required=314900 header=(3, 40, 0xd30)
uio header: e_type=3 e_machine=40 e_entry=0x00000D30
try path 'C:\DATA\nbmanager.hpappdir\fmui.elf'
  firmware probe: size=314900 header=yes
  firmware header: e_type=3 e_machine=40 e_entry=0x00000D30
  OK entry=... base=...
```

Interpretation:

- `firmware probe: header=no` for the **correct path** → the firmware
  `fopen`/`fread` cannot read that path/file (copy, LFN, or wrong folder).
- `size < required` → the `.elf` on the calculator is truncated; recopy the
  full 314,900-byte file.
- `e_machine != 40` → the copied `fmui.elf` is not the ARM build.
- `header=yes`, `e_machine=40`, size OK, but still `entry=0x00000000` → the
  shellcode loader rejects the image; send the log's `try path` + `firmware
  header` lines.

### `fmui.elf load failed`

The loader now reports the failing stage and writes `nbmanager-loader.log` (in the Python
app cwd) with the path candidates it tried.  The old message was a generic
`fmui.elf load failed`; it meant only "the shellcode loader returned 0", not
which of these happened:

1. **Wrong absolute path** — `uio.FileIO("fmui.elf")` resolves against the
   Python app cwd, while `get_cwd()`/`W_FULLPATH` report the *firmware* cwd;
   these can differ.  The loader now tries `os.getcwd()`, `W_FULLPATH`, the
   firmware cwd, hard-coded `C:\DATA\nbmanager`, `C:\APPS\nbmanager`, ... and logs
   every attempt with its result.
2. **lmalloc failure** — the log shows `firmware lmalloc(378332) failed`.
3. **Shellcode rejected the image** — the log shows
   `shellcode loader returned entry=0x... (base=..., path=...)`.

`calc/fmui_size.py` bakes the built image size (currently 378,316 bytes) so
the loader can still allocate when `uio` cannot read the ELF file; the native
loader still needs an existing path, which is why the candidates are logged.

Read `nbmanager-loader.log` on the calculator (or the Python console traceback) and look
at the **last `try path` line**.  If none of the paths is where you put
`fmui.elf`, either move the six files directly into the Python app's working
directory or add that folder to the candidate list in `main.py`.

## Notes / troubleshooting

- `fmui.elf` is not an Upsilon app: it is loaded into the MicroPython heap by
  `nbmanager_fmloader.py`, exactly like primeLua's `lua.elf`/primetcc's `code.elf`.
- No `get_event` hook is installed and no firmware slot is patched, so
  unloading the image cannot leave a stale trampoline.
- If `fmui.elf load failed`, check the path (absolute `C:\...`), that the file
  is the ARM build (not the host test), and that the `debug` device is open.
- If the screen stays black after loading, the ELF's `get_lcd` did not find a
  32-bit framebuffer; the native `fb_init` returns 0 and `NativeRuntime`
  raises `fmui_entry returned 0 (LCD?)`.
- The viewer loads the first 64 KB of text; larger files show that window
  (the header still reports the full size).  Binaries are read in 4 KB hex
  chunks and can page with left/right.
