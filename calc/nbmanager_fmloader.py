# -*- coding: utf-8 -*-
"""
nbmanager_fmloader.py -- load and talk to nbmanager's native fmui.elf from MicroPython.

This is the smallest useful extract of primetcc/primeLua's launcher: the
firmware `debug` device writes memory and calls addresses; a 690-byte
shellcode ELF loader maps the PT_LOAD segments of fmui.elf, zeroes .bss and
applies the R_ARM_RELATIVE relocations.  The ELF then returns a pointer to
its `struct fmui_api`, and Python calls render/text_w through it.

No get_event hook and no firmware input state are used: keyboard/touch stay
in Python (hpprime.keyboard/mouse), so loading and unloading this image cannot
leave a patched slot behind.

On the calculator the module is imported from the nbmanager app directory, where
fmui.elf sits next to main.py.  The ELF loader itself needs an absolute
path because it goes through the firmware file API, not MicroPython's cwd.
"""

try:
    import ustruct as struct
except ImportError:
    import struct

try:
    import uio
except ImportError:
    import io as uio

try:
    from fmui_size import FMUI_IMAGE_SIZE
except Exception:
    FMUI_IMAGE_SIZE = 0

# ---------------------------------------------------------------------------
# firmware syscalls (same address table as primetcc/primeLua)
# ---------------------------------------------------------------------------
BASE = 0x307FBCAC


def _addr(int_id):
    return BASE + 0xC * (int_id - 0x10000)


ADDR_MALLOC = _addr(0x10037)
ADDR_FREE = _addr(0x1003A)


class PrimeDebug:
    """The MicroPython `debug` device: {op, addr, value} records + read()."""

    def __init__(self, filename="debug"):
        try:
            self.f = uio.FileIO("debug")
        except Exception:
            self.f = open(filename, "rb")

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass

    def write_mem(self, addr, val):
        self.f.write(struct.pack("<III", 1, addr & 0xFFFFFFFF,
                                 val & 0xFFFFFFFF))

    def read_mem(self, addr, size):
        self.f.write(struct.pack("<III", 0, addr & 0xFFFFFFFF, 0))
        return self.f.read(size)

    def call(self, func_addr, *args):
        fmt = "<III" + "I" * len(args)
        buf = bytearray(struct.calcsize(fmt))
        struct.pack_into(fmt, buf, 0, 2, func_addr & 0xFFFFFFFF,
                         len(args), *args)
        self.f.write(buf)
        return struct.unpack_from("<I", buf, 0)[0]

    def write_mem_bytes(self, addr, data):
        pad = (4 - (len(data) % 4)) % 4
        data = bytes(data) + b"\x00" * pad
        for i in range(0, len(data), 4):
            self.write_mem(addr + i,
                           struct.unpack("<I", data[i:i + 4])[0])


class MemUtils:
    def __init__(self, dbg):
        self.dbg = dbg

    def malloc(self, size):
        return self.dbg.call(ADDR_MALLOC, (size + 3) & ~3)

    def free(self, addr):
        if addr:
            self.dbg.call(ADDR_FREE, addr)

    def alloc_wstr(self, s):
        b = str_to_utf16le(s)
        addr = self.malloc(len(b))
        self.dbg.write_mem_bytes(addr, b)
        return addr

    def read_wstr(self, addr, max_chars=128):
        """Read a NUL-terminated UTF-16LE string from firmware memory."""
        if not addr or addr == 0xFFFFFFFF or addr < 0x30000000:
            return ""
        raw = self.dbg.read_mem(addr, max_chars * 2)
        out = []
        for i in range(0, len(raw) - 1, 2):
            v = raw[i] | (raw[i + 1] << 8)
            if v == 0:
                break
            out.append(chr(v))
        return "".join(out)

    def read_utf8(self, addr, max_len=256):
        if not addr or addr == 0xFFFFFFFF or addr < 0x30000000:
            return ""
        raw = self.dbg.read_mem(addr, max_len)
        end = raw.find(b"\x00")
        if end >= 0:
            raw = raw[:end]
        try:
            return raw.decode("utf-8")
        except Exception:
            return "".join(chr(c) for c in raw)


def str_to_utf16le(s):
    out = bytearray()
    for ch in s:
        v = ord(ch)
        out.append(v & 0xFF)
        out.append((v >> 8) & 0xFF)
    out.append(0)
    out.append(0)
    return bytes(out)


class ElfTools:
    @staticmethod
    def get_elf_memory_size(filename):
        """Maximum (p_vaddr + p_memsz) over PT_LOAD, rounded to 4 bytes."""
        required = 0
        try:
            with uio.FileIO(filename, "rb") as f:
                ehdr = f.read(52)
                if len(ehdr) < 52 or ehdr[0:4] != b"\x7fELF":
                    return 0
                e_phoff = struct.unpack_from("<I", ehdr, 28)[0]
                e_phentsize = struct.unpack_from("<H", ehdr, 42)[0]
                e_phnum = struct.unpack_from("<H", ehdr, 44)[0]
                f.seek(e_phoff)
                for _ in range(e_phnum):
                    ph = f.read(e_phentsize)
                    if len(ph) < e_phentsize:
                        break
                    if struct.unpack_from("<I", ph, 0)[0] != 1:  # PT_LOAD
                        continue
                    end = struct.unpack_from("<I", ph, 8)[0] + \
                        struct.unpack_from("<I", ph, 20)[0]
                    if end > required:
                        required = end
        except Exception:
            return 0
        return (required + 3) & ~3

    @staticmethod
    def get_elf_required_file_size(filename):
        """Largest p_offset + p_filesz over PT_LOAD: the file must be this big."""
        required = 0
        try:
            with uio.FileIO(filename, "rb") as f:
                ehdr = f.read(52)
                if len(ehdr) < 52 or ehdr[0:4] != b"\x7fELF":
                    return 0
                e_phoff = struct.unpack_from("<I", ehdr, 28)[0]
                e_phentsize = struct.unpack_from("<H", ehdr, 42)[0]
                e_phnum = struct.unpack_from("<H", ehdr, 44)[0]
                f.seek(e_phoff)
                for _ in range(e_phnum):
                    ph = f.read(e_phentsize)
                    if len(ph) < e_phentsize:
                        break
                    if struct.unpack_from("<I", ph, 0)[0] != 1:
                        continue
                    end = struct.unpack_from("<I", ph, 4)[0] + \
                        struct.unpack_from("<I", ph, 16)[0]
                    if end > required:
                        required = end
        except Exception:
            return 0
        return required

    @staticmethod
    def get_elf_header_info(filename):
        """(e_type, e_machine, e_entry) or None."""
        try:
            with uio.FileIO(filename, "rb") as f:
                ehdr = f.read(28)
                if len(ehdr) < 28 or ehdr[0:4] != b"\x7fELF":
                    return None
                return (struct.unpack_from("<H", ehdr, 16)[0],
                        struct.unpack_from("<H", ehdr, 18)[0],
                        struct.unpack_from("<I", ehdr, 24)[0])
        except Exception:
            return None


# The device-side loader (primetcc/primeLua, verified on hardware).  It reads
# the UTF-16 path in argv, finds the PT_LOAD segments, copies them to the
# 8-aligned base, zero-fills the .bss tail, applies R_ARM_RELATIVE and returns
# the entry point.  Keeping the same blob means nbmanager inherits that testing.
LOADER_CODE = b'\x0b\x00\x00\xea\x04\x00-\xe5\x04\xe0-\xe5o\x02\x01\xef\x04\x00-\xe5\x04\xe0-\xe5\xca\x00\x01\xef\x04\x00-\xe5\x04\xe0-\xe5\xd4\x00\x01\xef\x04\x00-\xe5\x04\xe0-\xe5\xcf\x00\x01\xefh2\x9f\xe5\xf0O-\xe9\x030\x8f\xe0\x00 \xa0\xe1\x01`\xa0\xe1\x03\x00\x93\xe8d\xd0M\xe2\x04\x00\x8d\xe5\xb8\x10\xcd\xe1\x02\x00\xa0\xe1\x04\x10\x8d\xe2\xe7\xff\xff\xeb\x00@P\xe2s\x00\x00\n\x040\xa0\xe1\x01 \xa0\xe34\x10\xa0\xe3,\x00\x8d\xe2\xe6\xff\xff\xeb\x01\x00P\xe3j\x00\x00\x1a\xbc"\xdd\xe1\x142\x9f\xe5\x03\x00R\xe1f\x00\x00\x1aH\x10\x9d\xe5\x00 \xa0\xe3\x04\x00\xa0\xe1\xdf\xff\xff\xeb\xb85\xdd\xe1\x00\x00S\xe3x\x00\x00\n\x00P\xa0\xe3\x05p\xa0\xe1\x0c\xa0\x8d\xe2\x04\x00\x00\xea\xb85\xdd\xe1\x02\x00[\xe3\x14p\x9d\x05\x05\x00S\xe1\x19\x00\x00\xda\x040\xa0\xe1\x01 \xa0\xe3 \x10\xa0\xe3\n\x00\xa0\xe1\xcb\xff\xff\xeb\x0c\xb0\x9d\xe5\x01P\x85\xe2\x01\x00[\xe3\xf1\xff\xff\x1a\x1c0\x9d\xe5\x14\x80\x9d\xe5H\x90\x9d\xe5\x00\x00S\xe3\x08\x80\x86\xe0\x85\x92\x89\xe0K\x00\x00\x1a  \x9d\xe5\x03\x00R\xe1U\x00\x00\x8a\t\x10\xa0\xe1\x00 \xa0\xe3\x04\x00\xa0\xe1\xbc\xff\xff\xeb\xb85\xdd\xe1\x05\x00S\xe1\xe5\xff\xff\xca\x04\x00\xa0\xe1\xb1\xff\xff\xeb\x00\x00W\xe3/\x00\x00\n\x070\x96\xe7\x07p\x86\xe0\x00\x00S\xe3+\x00\x00\n\x00 \xa0\xe3\x08\xc0\xa0\xe3\x02\x00\xa0\xe1\x02\xe0\xa0\xe1\x11\x00S\xe3\x04\xe0\x97\x05\x04\x00\x00\n\x12\x00S\xe3\x04\x00\x97\x05\x01\x00\x00\n\x13\x00S\xe3\x04\xc0\x97\x05\x080\xb7\xe5\x01 \x82\xe2\x00\x00S\xe3d\x00R\x13\x01\x10\xa0\x13\x00\x10\xa0\x03\xf0\xff\xff\x1a\x00\x00^\xe3\x00\x00P\x13\x15\x00\x00\n\x00\x00\\\xe3\x08\xc0\xa0\x03\x0c\x00P\xe1\x11\x00\x00:\x0c\x00@\xe0\x00\x00\\\xe1\x01\x10\x81\xe2\xfb\xff\xff\x9a\x00\x00Q\xe3\x0b\x00\x00\n\x81\x11\x86\xe0\x0e0\x86\xe0\x0e\x10\x81\xe0\x04 \xd3\xe5\x080\x83\xe2\x17\x00R\xe3\x08\x00\x13\x05\x00 \x96\x07\x02 \x86\x00\x00 \x86\x07\x01\x00S\xe1\xf6\xff\xff\x1a\x000\xa0\xe3~\xff\x17\xee\xfd\xff\xff\x1a\x9a?\x07\xee\x15?\x07\xeeD0\x9d\xe5\x03\x00\x86\xe0d\xd0\x8d\xe2\xf0\x8f\xbd\xe8\x04\x00\xa0\xe1t\xff\xff\xeb\x00\x00\xa0\xe3d\xd0\x8d\xe2\xf0\x8f\xbd\xe8\x10\x10\x9d\xe5\x00 \xa0\xe3\x04\x00\xa0\xe1s\xff\xff\xeb\x1c \x9d\xe5\x040\xa0\xe1\x0b\x10\xa0\xe1\x08\x00\xa0\xe1k\xff\xff\xeb\x1c0\x9d\xe5  \x9d\xe5\x03\x00R\xe1\xa9\xff\xff\x9a\x030\x88\xe0\x02\x80\x88\xe0\x00 \xa0\xe3\x01 \xc3\xe4\x08\x00S\xe1\xfc\xff\xff\x1a\xa2\xff\xff\xea\x04\x00\xa0\xe1[\xff\xff\xeb\xda\xff\xff\xeah\x02\x00\x00\x7fE\x00\x00r\x00b\x00\x00\x00'


class ShellcodeElfLoader:
    def __init__(self, dbg, trace=None):
        self.dbg = dbg
        self.trace = trace
        self.loader_addr = 0
        self.image_raw = 0
        self.image_base = 0
        self.image_size = 0
        self.entry = 0

    def _trace(self, msg):
        if self.trace:
            try:
                self.trace("  shellcode: " + msg)
            except Exception:
                pass

    def _stage(self, msg):
        fn = getattr(self.trace, "stage", None)
        if fn:
            try:
                fn(msg)
            except Exception:
                pass

    def upload_loader(self):
        size = len(LOADER_CODE)
        self.loader_addr = self.dbg.call(ADDR_MALLOC, (size + 3) & ~3)
        self._trace("loader alloc=0x%08X" % (self.loader_addr,))
        if not self.loader_addr:
            return False
        self._trace("writing loader code")
        self.dbg.write_mem_bytes(self.loader_addr, LOADER_CODE)
        self._trace("loader code written")
        return True

    def unload_image(self):
        if self.image_raw:
            self.dbg.call(ADDR_FREE, self.image_raw)
            self.image_raw = 0
        self.image_base = 0
        self.image_size = 0
        self.entry = 0

    def load_elf(self, filename, full_path, need=None):
        """Load one image.  Raises RuntimeError with the failing stage instead
        of returning a bare 0: the old generic "load failed" made a path
        mismatch, an OOM and a bad relocation look identical."""
        if need is None:
            need = ElfTools.get_elf_memory_size(filename)
        if not need:
            raise RuntimeError(
                "ELF unreadable by MicroPython uio.FileIO(%r); put fmui.elf "
                "next to main.py (cwd: %r)" % (filename, full_path))
        self._trace("need=%d" % (need,))
        self._stage("lmalloc image %d" % (need + 16,))
        raw = self.dbg.call(ADDR_MALLOC, need + 16)
        if not raw:
            raise RuntimeError("firmware lmalloc(%d) failed" % (need + 16))
        self.image_raw = raw
        self.image_base = (raw + 15) & ~7
        self.image_size = need
        self._trace("image raw=0x%08X base=0x%08X" %
                    (raw, self.image_base))
        # Read/write probe: first and last word of the allocation.  A short or
        # already-recycled block shows up here instead of as a data abort in
        # the middle of the segment copy.
        self.dbg.write_mem(raw, 0xA5A5A5A5)
        self.dbg.write_mem(raw + need + 12, 0x5A5A5A5A)
        try:
            a = struct.unpack("<I", self.dbg.read_mem(raw, 4))[0]
            b = struct.unpack("<I", self.dbg.read_mem(raw + need + 12, 4))[0]
        except Exception:
            a = b = 0
        self._trace("image canary=0x%08X/0x%08X" % (a, b))
        if a != 0xA5A5A5A5 or b != 0x5A5A5A5A:
            self.image_raw = 0
            raise RuntimeError(
                "lmalloc(%d) returned a block that does not hold data "
                "(raw=0x%08X canary=0x%08X/0x%08X)" % (need + 16, raw, a, b))
        path_bytes = str_to_utf16le(full_path)
        path_addr = self.dbg.call(ADDR_MALLOC, len(path_bytes))
        if not path_addr:
            self.unload_image()
            raise RuntimeError("lmalloc(%d) for the ELF path failed" %
                               len(path_bytes))
        self._trace("writing path (%d bytes)" % (len(path_bytes),))
        self.dbg.write_mem_bytes(path_addr, path_bytes)
        self._trace("calling shellcode")
        try:
            entry = self.dbg.call(self.loader_addr, path_addr, self.image_base)
        finally:
            self.dbg.call(ADDR_FREE, path_addr)
        self._trace("shellcode returned=0x%08X" % (entry,))
        if not entry or entry < 0x30000000:
            base = self.image_base
            self.unload_image()
            raise RuntimeError(
                "shellcode loader returned entry=0x%08X (base=0x%08X, "
                "need=%d, path=%r)" % (entry, base, need, full_path))
        self.entry = entry
        return entry

    def unload(self):
        self.unload_image()
        if self.loader_addr:
            self.dbg.call(ADDR_FREE, self.loader_addr)
            self.loader_addr = 0


# ---------------------------------------------------------------------------
# drawing command batch
# ---------------------------------------------------------------------------
FMUI_MAGIC = 0x49554D46
FMUI_VERSION = 2
BATCH_MAX = 8192

CMD_FILL = 1
CMD_TEXT = 2
CMD_CLIP = 3
CMD_RESET = 4
CMD_PIXEL = 5
CMD_HLINE = 6
CMD_VLINE = 7
CMD_SCROLL = 8
TEXT_GB = 1


def _as_bytes(s):
    if isinstance(s, str):
        return s.encode("utf-8")
    return bytes(s)


def text_width(s, gb=False):
    """Match fmui.c's advances: 8 px ASCII, 16 px CJK/GB."""
    if isinstance(s, str):
        w = 0
        for ch in s:
            w += 8 if ord(ch) < 0x80 else 16
        return w
    data = bytes(s)
    if not gb:
        try:
            return text_width(data.decode("utf-8"))
        except Exception:
            gb = True
    w = 0
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b < 0x80:
            w += 8
            i += 1
        else:
            w += 16
            i += 2
    return w


class NativeGfx:
    """Build a command batch and hand it to fmui_render."""

    def __init__(self, dbg, mem, api, buf_addr=None, str_addr=None,
                 trace=None):
        self.dbg = dbg
        self.mem = mem
        self.trace = trace
        self.render_addr = api[2]
        self.text_w_addr = api[3]
        if buf_addr is not None:
            self.buf_addr = buf_addr
        else:
            self.buf_addr = mem.malloc(BATCH_MAX)
        self._trace("batch=0x%08X" % (self.buf_addr or 0,))
        if str_addr is not None:
            self.str_addr = str_addr
        else:
            self.str_addr = mem.malloc(512)
        self._trace("str=0x%08X" % (self.str_addr or 0,))
        if not self.buf_addr or not self.str_addr:
            raise RuntimeError("fmui batch allocation failed")
        self.buf = bytearray()
        self._trace("NativeGfx ready")

    def _trace(self, msg):
        if self.trace:
            try:
                self.trace("  gfx: " + msg)
            except Exception:
                pass

    def _put(self, fmt, *args):
        self.buf += struct.pack(fmt, *args)

    def begin(self):
        self.buf = bytearray()
        self.clip(0, 0, 320, 240)

    def fill(self, x, y, w, h, color):
        if w <= 0 or h <= 0:
            return
        self._put("<BhhhhI", CMD_FILL, int(x), int(y), int(w), int(h),
                  int(color) & 0xFFFFFF)

    def hline(self, x, y, w, color):
        if w <= 0:
            return
        self._put("<BhhhI", CMD_HLINE, int(x), int(y), int(w),
                  int(color) & 0xFFFFFF)

    def vline(self, x, y, h, color):
        if h <= 0:
            return
        self._put("<BhhhI", CMD_VLINE, int(x), int(y), int(h),
                  int(color) & 0xFFFFFF)

    def scroll(self, x, y, w, h, dy):
        if w <= 0 or h <= 0 or not dy:
            return
        self._put("<Bhhhhh", CMD_SCROLL, int(x), int(y), int(w), int(h),
                  int(dy))

    def pixel(self, x, y, color):
        self._put("<BhhI", CMD_PIXEL, int(x), int(y),
                  int(color) & 0xFFFFFF)

    def text(self, x, y, s, color, gb=False):
        data = _as_bytes(s)
        if not data:
            return
        self._put("<BiiIBH", CMD_TEXT, int(x), int(y),
                  int(color) & 0xFFFFFF, TEXT_GB if gb else 0, len(data))
        self.buf += data

    def clip(self, x, y, w, h):
        self._put("<Bhhhh", CMD_CLIP, int(x), int(y), int(w), int(h))

    def reset_clip(self):
        self._put("<B", CMD_RESET)

    def flush(self):
        n = len(self.buf)
        if n == 0:
            return
        if n > BATCH_MAX:
            # A frame should never get here; splitting is still safe because
            # the native clip state persists between render calls.
            pos = 0
            while pos < n:
                take = min(BATCH_MAX, n - pos)
                self.dbg.write_mem_bytes(self.buf_addr, self.buf[pos:pos + take])
                self.dbg.call(self.render_addr, self.buf_addr, take)
                pos += take
        else:
            self.dbg.write_mem_bytes(self.buf_addr, bytes(self.buf))
            self.dbg.call(self.render_addr, self.buf_addr, n)
        self.buf = bytearray()

    def close(self):
        if self.buf_addr:
            self.mem.free(self.buf_addr)
            self.buf_addr = 0
        if self.str_addr:
            self.mem.free(self.str_addr)
            self.str_addr = 0

    def text_w(self, s, gb=False):
        """Ask the native renderer (only when the Python estimate is not
        enough); the string is written to a small scratch buffer."""
        data = _as_bytes(s)
        if not data:
            return 0
        if len(data) > 500:
            data = data[:500]
        self.dbg.write_mem_bytes(self.str_addr, data)
        return self.dbg.call(self.text_w_addr, self.str_addr, len(data),
                             1 if gb else 0)


class NativeRuntime:
    """Load fmui.elf, validate its API table and expose NativeGfx.

    Several absolute paths are tried because the Python app's cwd (what
    uio.FileIO sees) and the firmware's cwd (what get_cwd/W_FULLPATH return)
    are not necessarily the same directory.  The old loader passed only
    get_cwd()+"fmui.elf" and reported a generic "load failed" when that was
    the wrong folder; every attempt and its failure are now logged.
    """

    def __init__(self, dbg=None, mem=None, elf_name="fmui.elf",
                 elf_full_path=None, elf_paths=None, fs=None, trace=None):
        self._owns_dbg = dbg is None
        self.dbg = dbg or PrimeDebug()
        self.mem = mem or MemUtils(self.dbg)
        self.trace = trace
        self.loader = ShellcodeElfLoader(self.dbg, trace)
        self.fs = fs
        self.log_lines = []

        self._stage("loader upload")
        self._log("fmui loader: elf=%r full=%r" % (elf_name, elf_full_path))
        if not self.loader.upload_loader():
            self._log("upload_loader: lmalloc failed")
            self._flush_log()
            raise RuntimeError("fmui loader allocation failed")
        self._log("loader_addr=0x%08X" % self.loader.loader_addr)
        self._flush_log()

        need = ElfTools.get_elf_memory_size(elf_name)
        self._log("elf_memory_size=%d" % need)
        if not need:
            # uio.FileIO is relative to the Python app cwd; if that is not
            # the folder holding main.py, fall back to the size baked in at
            # build time and let the native loader try the absolute paths.
            if FMUI_IMAGE_SIZE:
                need = FMUI_IMAGE_SIZE
                self._log("uio could not read fmui.elf; using built size %d"
                          % need)
            else:
                self._flush_log()
                raise RuntimeError(
                    "fmui.elf is not readable from the Python app's cwd "
                    "(uio.FileIO(%r) failed); put main.py, nbmanager_fmloader.py, "
                    "nbmanager_hpfs.py and fmui.elf in the same folder" % elf_name)

        # MicroPython reads the relative file (uio.FileIO) while the native
        # loader opens absolute paths with fw fopen/fread.  A truncated copy
        # still has a readable ELF header, so log both the file size and the
        # ARM header; the firmware-side probe below checks the actual path.
        req = ElfTools.get_elf_required_file_size(elf_name)
        hdr = ElfTools.get_elf_header_info(elf_name)
        uio_size = 0
        try:
            f = uio.FileIO(elf_name, "rb")
            f.seek(0, 2)
            uio_size = f.tell()
            f.close()
        except Exception:
            pass
        self._log("uio elf: size=%d required=%d header=%r" %
                  (uio_size, req, hdr))
        if hdr:
            self._log("uio header: e_type=%d e_machine=%d e_entry=0x%08X" %
                      (hdr[0], hdr[1], hdr[2]))
            if hdr[0] != 3 or hdr[1] != 40:
                self._flush_log()
                raise RuntimeError(
                    "fmui.elf is not an ARM PIE (e_type=%d e_machine=%d)" %
                    (hdr[0], hdr[1]))
        if uio_size and req and uio_size < req:
            self._log("WARNING: uio copy looks truncated (%d < %d); still "
                      "trying the absolute paths" % (uio_size, req))
        self._flush_log()

        # Allocate the command/string buffers BEFORE the 378 KB ELF image.
        # Allocating them after the image was the last logged stage before the
        # post-reset reboot; doing it first avoids depending on the heap tail.
        self._stage("alloc ui buffers")
        self._log("alloc ui buffers")
        self._flush_log()
        self.batch_addr = self.mem.malloc(BATCH_MAX)
        self._log("batch=0x%08X" % (self.batch_addr or 0,))
        self._flush_log()
        self.str_addr = self.mem.malloc(512)
        self._log("str=0x%08X" % (self.str_addr or 0,))
        self._flush_log()
        if not self.batch_addr or not self.str_addr:
            raise RuntimeError("fmui batch allocation failed")

        paths = []
        def add(p):
            if p and p not in paths:
                paths.append(p)
        if elf_paths:
            for p in elf_paths:
                add(p)
        if elf_full_path:
            add(elf_full_path)
        add(elf_name)  # the firmware may resolve a relative fopen path

        entry = 0
        last = None
        for path in paths:
            self._log("try path %r" % path)
            if self.fs:
                size = -1
                head = None
                try:
                    size = self.fs.file_size(path)
                except Exception:
                    size = -1
                try:
                    head = self.fs.read_file_chunk(path, 0, 64)
                except Exception:
                    head = None
                self._log("  firmware probe: size=%d header=%s" %
                          (size, "yes" if head else "no"))
                if head and len(head) >= 28:
                    em = struct.unpack_from("<H", head, 18)[0]
                    et = struct.unpack_from("<H", head, 16)[0]
                    ent = struct.unpack_from("<I", head, 24)[0]
                    self._log("  firmware header: e_type=%d e_machine=%d "
                              "e_entry=0x%08X" % (et, em, ent))
                    if head[0:4] != b"\x7fELF" or em != 40:
                        self._log("  skip: firmware file is not an ARM ELF")
                        continue
                elif path != elf_name:
                    self._log("  skip: firmware cannot fopen/fread this path")
                    continue
                if size >= 0 and req and size < req:
                    self._log("  skip: firmware file is truncated (%d < %d)" %
                              (size, req))
                    continue
            self._log("  calling shellcode loader")
            self._flush_log()
            try:
                entry = self.loader.load_elf(elf_name, path, need)
            except Exception as e:
                last = e
                self._log("  FAIL: %r" % (e,))
                self.loader.unload_image()
                continue
            if entry:
                self._log("  OK entry=0x%08X base=0x%08X" %
                          (entry, self.loader.image_base))
                break
            self._log("  FAIL: entry=0")
        if not entry:
            self._flush_log()
            raise RuntimeError(
                "fmui.elf load failed after %d path(s); last error: %r "
                "(see nbmanager-loader.log)" % (len(paths), last))

        self._stage("call fmui_entry")
        self._log("calling fmui_entry=0x%08X" % (entry,))
        self._flush_log()
        api_addr = self.dbg.call(entry)
        self._log("fmui_entry=0x%08X api=0x%08X" % (entry, api_addr))
        self._flush_log()
        if not api_addr:
            self._flush_log()
            self.loader.unload()
            raise RuntimeError("fmui_entry returned 0 (fb_init/get_lcd failed)")
        raw = self.dbg.read_mem(api_addr, 20)
        if len(raw) < 20:
            self._flush_log()
            raise RuntimeError("fmui API table unreadable")
        api = struct.unpack("<5I", raw)
        self._log("api magic=0x%08X version=%d" % (api[0], api[1]))
        if api[0] != FMUI_MAGIC or api[1] != FMUI_VERSION:
            self._flush_log()
            raise RuntimeError("fmui API magic/version mismatch")
        self.api_addr = api_addr
        self.api = api
        self._stage("create NativeGfx")
        self._log("creating NativeGfx")
        self._flush_log()
        self.gfx = NativeGfx(self.dbg, self.mem, api,
                             self.batch_addr, self.str_addr, trace=self.trace)
        self._log("NativeGfx ready")
        self._flush_log()

    def _stage(self, msg):
        fn = getattr(self.trace, "stage", None)
        if fn:
            try:
                fn(msg)
            except Exception:
                pass

    def _log(self, msg):
        self.log_lines.append(msg)
        if len(self.log_lines) > 80:
            self.log_lines = self.log_lines[-80:]
        if self.trace:
            try:
                self.trace(msg)
            except Exception:
                pass

    def _flush_log(self):
        try:
            f = uio.FileIO("nbmanager-loader.log", "w")
            f.write(("\n".join(self.log_lines) + "\n").encode("utf-8"))
            f.close()
        except Exception:
            pass

    def close(self):
        try:
            if getattr(self, "gfx", None):
                self.gfx.close()
            self.loader.unload()
        finally:
            if self._owns_dbg:
                self.dbg.close()
