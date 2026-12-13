# -*- coding: utf-8 -*-
"""nbmanager_hpfs.py -- the HP Prime wide-character file API for nbmanager.

Extracted from the workspace filebrowser/main.py syscall layer (PrimeDebug /
MemUtils / HPFileSystem).  The debug handle is injected so the native loader
and the file manager share one `debug` device.
"""

try:
    import ustruct as struct
except ImportError:
    import struct

from nbmanager_fmloader import PrimeDebug, MemUtils

BASE = 0x307FBCAC


def get_addr(int_id):
    return BASE + 0xC * (int_id - 0x10000)


# --- memory ---
MALLOC = get_addr(0x10037)
FREE = get_addr(0x1003A)

# --- wide-character file API ---
W_FOPEN = get_addr(0x1026F)
W_FCLOSE = get_addr(0x100CA)
W_FREAD = get_addr(0x100D4)
W_FWRITE = get_addr(0x100D7)
W_FSEEK = get_addr(0x100CF)
W_FILESIZE = get_addr(0x100CB)

# --- wide-character path API ---
W_REMOVE = get_addr(0x10274)
W_RENAME = get_addr(0x10275)
W_COPY = get_addr(0x10276)
W_MKDIR = get_addr(0x10277)
W_RMDIR = get_addr(0x10278)
W_CHDIR = get_addr(0x10279)
W_GETCWD = get_addr(0x1027A)
W_FULLPATH = get_addr(0x1027E)

# --- search ---
W_FIND_FIRST = get_addr(0x10270)
W_FIND_NEXT = get_addr(0x10271)
A_FIND_FIRST = get_addr(0x100D8)
A_FIND_NEXT = get_addr(0x100D9)
FIND_CLOSE = get_addr(0x100DA)

# --- attributes ---
W_GET_ATTR = get_addr(0x10272)

# --- disks ---
GET_DISK_ID = get_addr(0x100E7)
GET_DISK_CHAR = get_addr(0x100E8)
SET_DISK_CHAR = get_addr(0x100E9)
IS_FORMATTED = get_addr(0x100E4)
GET_FAT_TYPE = get_addr(0x100E5)


class HPFileSystem:
    def read_file(self, path, limit=65536):
        """Read up to `limit` bytes in 2 KB chunks (the viewer's window)."""
        out = bytearray()
        off = 0
        while off < limit:
            data = self.read_file_chunk(path, off, 2048)
            if not data:
                break
            out += data
            off += len(data)
            if len(data) < 2048:
                break
        return bytes(out)

    def file_size(self, path):
        p_ptr = self.mem.alloc_wstr(path)
        m_ptr = self.mem.alloc_wstr("rb")
        size = -1
        try:
            h = self.dbg.call(W_FOPEN, p_ptr, m_ptr)
            if h:
                size = self.dbg.call(W_FILESIZE, h)
                self.dbg.call(W_FCLOSE, h)
        finally:
            self.mem.free(p_ptr)
            self.mem.free(m_ptr)
        return size

    def write_file(self, path, data):
        """Write `data` to `path` (UTF-16 firmware fopen, mode wb)."""
        p_ptr = self.mem.alloc_wstr(path)
        m_ptr = self.mem.alloc_wstr("wb")
        buf_ptr = self.mem.malloc(len(data) if data else 1)
        ok = False
        try:
            h = self.dbg.call(W_FOPEN, p_ptr, m_ptr)
            if h:
                if data:
                    self.dbg.write_mem_bytes(buf_ptr, data)
                    n = self.dbg.call(W_FWRITE, buf_ptr, 1, len(data), h)
                    ok = (n == len(data))
                else:
                    ok = True
                self.dbg.call(W_FCLOSE, h)
        finally:
            self.mem.free(p_ptr)
            self.mem.free(m_ptr)
            self.mem.free(buf_ptr)
        return ok

    def copy_file(self, src, dst):
        """Copy one file with the firmware _wcopy syscall (0x10276).

        The previous manual _wfopen/_fread/_fwrite loop returned False on the
        real firmware; the original Python FileManager uses _wcopy, which is
        what makes both copy and copy-on-move work.
        """
        p1 = self.mem.alloc_wstr(src)
        p2 = self.mem.alloc_wstr(dst)
        if p1 == 0 or p2 == 0:
            self.mem.free(p1)
            self.mem.free(p2)
            return False
        try:
            r = self.dbg.call(W_COPY, p1, p2)
        except Exception:
            return False
        finally:
            self.mem.free(p1)
            self.mem.free(p2)
        return r == 0

    def is_dir(self, path):
        attr = self.getattr(path)
        return attr != -1 and (attr & 0x10) != 0

    def delete_recursive(self, path, depth=0):
        if depth > 12:
            return False
        if not self.is_dir(path):
            return self.delete(path)
        for it in self.list_dir(path):
            child = path.rstrip("\\") + "\\" + it["name"]
            if not self.delete_recursive(child, depth + 1):
                return False
        return self.delete(path)

    def copy_recursive(self, src, dst, depth=0):
        if depth > 12:
            return False
        if not self.is_dir(src):
            return self.copy_file(src, dst)
        if not self.mkdir(dst) and not self.is_dir(dst):
            return False
        for it in self.list_dir(src):
            s = src.rstrip("\\") + "\\" + it["name"]
            d = dst.rstrip("\\") + "\\" + it["name"]
            if not self.copy_recursive(s, d, depth + 1):
                return False
        return True

    def __init__(self, dbg=None, mem=None):
        self.dbg = dbg or PrimeDebug()
        self.mem = mem or MemUtils(self.dbg)
        self.last_error = None

    def close(self):
        self.dbg.close()

    # --- 磁盘 ---
    def get_drives(self):
        drives = []
        current = self.dbg.call(GET_DISK_ID)
        for i in range(256):
            char_code = self.dbg.call(GET_DISK_CHAR, i)
            if char_code and 65 <= char_code <= 90:
                is_fmt = self.dbg.call(IS_FORMATTED, i)
                fat_type = self.dbg.call(GET_FAT_TYPE, i)
                fat_str = "UNK"
                if fat_type == 6:
                    fat_str = "FAT16"
                elif fat_type == 11:
                    fat_str = "FAT32"
                elif fat_type == 255:
                    fat_str = "RAW"
                drives.append({
                    'id': i,
                    'letter': chr(char_code),
                    'active': (i == current),
                    'formatted': is_fmt,
                    'type': fat_str
                })
        return drives

    def switch_disk(self, char):
        c = ord(char.upper())
        self.dbg.call(SET_DISK_CHAR, c)
        new_id = self.dbg.call(GET_DISK_ID)
        new_char = self.dbg.call(GET_DISK_CHAR, new_id)
        return new_char == c

    # --- 目录 ---
    def get_cwd(self):
        disk_id = self.dbg.call(GET_DISK_ID)
        buf_ptr = self.mem.malloc(512)
        try:
            res = self.dbg.call(W_GETCWD, disk_id, buf_ptr)
            if res != -1:
                return self.mem.read_wstr(buf_ptr)
            return "?"
        finally:
            self.mem.free(buf_ptr)

    def chdir(self, path):
        p_ptr = self.mem.alloc_wstr(path)
        res = self.dbg.call(W_CHDIR, p_ptr)
        self.mem.free(p_ptr)
        return res == 0

    def _find_all(self, p_ptr, ctx, mask):
        """One complete find pass with the given mask (None = no mask)."""
        try:
            if mask is None:
                if self.dbg.call(W_FIND_FIRST, p_ptr, ctx) != 0:
                    return None
            else:
                if self.dbg.call(W_FIND_FIRST, p_ptr, ctx, mask) != 0:
                    return None
        except Exception:
            return None
        results = []
        count = 0
        try:
            while True:
                count += 1
                if count > 2048:
                    break
                raw = self.dbg.read_mem(ctx, 40)
                if len(raw) < 40:
                    break
                lfn_addr = struct.unpack_from("<I", raw, 8)[0]
                sfn_addr = struct.unpack_from("<I", raw, 12)[0]
                size = struct.unpack_from("<I", raw, 20)[0]
                mdate_raw = struct.unpack_from("<I", raw, 24)[0]
                attr = struct.unpack_from("<B", raw, 37)[0]

                name = self.mem.read_wstr(lfn_addr)
                if not name:
                    name = self.mem.read_utf8(sfn_addr)
                if name and name != "." and name != ".." and len(name) < 256:
                    f_date = (mdate_raw >> 16) & 0xFFFF
                    f_time = mdate_raw & 0xFFFF
                    ts_y = ((f_date >> 9) & 0x7F) + 1980
                    ts_m = (f_date >> 5) & 0xF
                    ts_d = f_date & 0x1F
                    ts_h = (f_time >> 11) & 0x1F
                    ts_n = (f_time >> 5) & 0x3F
                    results.append({
                        "name": name,
                        "size": size,
                        "attr": attr,
                        "is_dir": (attr & 0x10) != 0,
                        "time": "{:04}-{:02}-{:02} {:02}:{:02}".format(
                            ts_y, ts_m, ts_d, ts_h, ts_n),
                    })
                if self.dbg.call(W_FIND_NEXT, ctx) != 0:
                    break
            try:
                self.dbg.call(FIND_CLOSE, ctx)
            except Exception:
                pass
        except Exception:
            pass
        return results

    def list_dir(self, path=None):
        """Directory listing, ported from the original Python FM.

        The original uses an absolute pattern, a 256-byte find context and
        tries mask 0x37 first (RO|HID|SYS|DIR|ARC).  If that finds nothing it
        unions 0xFF and 0x00, and finally calls _wfindfirst with no mask at
        all.  That no-mask call is what the firmware actually accepts on some
        builds; the earlier 0xFF-only port returned an empty list.
        """
        if not path:
            try:
                path = self.get_cwd()
            except Exception:
                path = None
        if not path:
            path = "*.*"
        elif not path.endswith("*"):
            if path.endswith("\\"):
                path += "*.*"
            else:
                path += "\\*.*"

        p_ptr = self.mem.alloc_wstr(path)
        ctx = self.mem.malloc(256)
        if p_ptr == 0 or ctx == 0:
            self.mem.free(p_ptr)
            self.mem.free(ctx)
            self.last_error = "memory allocation failed"
            return []
        try:
            seen = {}
            items = self._find_all(p_ptr, ctx, 0x37)
            if items:
                for it in items:
                    seen[it["name"]] = it
            else:
                for mask in (0xFF, 0x00):
                    items = self._find_all(p_ptr, ctx, mask)
                    if items:
                        for it in items:
                            if it["name"] not in seen:
                                seen[it["name"]] = it
                if not seen:
                    items = self._find_all(p_ptr, ctx, None)
                    if items:
                        for it in items:
                            if it["name"] not in seen:
                                seen[it["name"]] = it
            if not seen:
                self.last_error = "cannot read directory"
                return []
            self.last_error = None
            best = list(seen.values())
            best.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
            return best
        finally:
            self.mem.free(p_ptr)
            self.mem.free(ctx)

    def full_path(self, rel_path):
        rel_ptr = self.mem.alloc_wstr(rel_path)
        abs_ptr = self.mem.malloc(512)
        try:
            self.dbg.call(W_FULLPATH, abs_ptr, rel_ptr, 256)
            return self.mem.read_wstr(abs_ptr)
        finally:
            self.mem.free(rel_ptr)
            self.mem.free(abs_ptr)

    # --- 文件操作 ---
    def mkdir(self, path):
        p = self.mem.alloc_wstr(path)
        r = self.dbg.call(W_MKDIR, p)
        self.mem.free(p)
        return r == 0

    def delete(self, path):
        attr = self.getattr(path)
        p = self.mem.alloc_wstr(path)
        if attr != -1 and (attr & 0x10):
            r = self.dbg.call(W_RMDIR, p)
        else:
            r = self.dbg.call(W_REMOVE, p)
        self.mem.free(p)
        return r == 0

    def rename(self, old, new):
        p1 = self.mem.alloc_wstr(old)
        p2 = self.mem.alloc_wstr(new)
        r = self.dbg.call(W_RENAME, p1, p2)
        self.mem.free(p1)
        self.mem.free(p2)
        return r == 0

    def getattr(self, path):
        p = self.mem.alloc_wstr(path)
        r = self.dbg.call(W_GET_ATTR, p)
        self.mem.free(p)
        return r

    def read_file_chunk(self, path, offset=0, size=512):
        p_ptr = self.mem.alloc_wstr(path)
        m_ptr = self.mem.alloc_wstr("rb")
        buf_ptr = self.mem.malloc(size)
        data = None
        try:
            h = self.dbg.call(W_FOPEN, p_ptr, m_ptr)
            if h != 0:
                self.dbg.call(W_FSEEK, h, offset, 0)
                read_bytes = self.dbg.call(W_FREAD, buf_ptr, 1, size, h)
                if read_bytes > 0:
                    data = self.dbg.read_mem(buf_ptr, read_bytes)
                self.dbg.call(W_FCLOSE, h)
        finally:
            self.mem.free(p_ptr)
            self.mem.free(m_ptr)
            self.mem.free(buf_ptr)
        return data
