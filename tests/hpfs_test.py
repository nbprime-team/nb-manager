# -*- coding: utf-8 -*-
"""Host test for the original-Python-FM directory listing port."""
import struct
import sys
import types

fm = types.ModuleType("nbmanager_fmloader")
class PrimeDebug:
    pass
class MemUtils:
    pass
fm.PrimeDebug = PrimeDebug
fm.MemUtils = MemUtils
sys.modules["nbmanager_fmloader"] = fm

sys.path.insert(0, "calc")
import nbmanager_hpfs as hpfs

class FakeMem:
    def __init__(self):
        self.next = 0x7000
    def malloc(self, n):
        if n in (128, 256):
            return 0x5000
        self.next += 0x100
        return self.next
    def alloc_wstr(self, s):
        return 0x6000
    def free(self, p):
        pass
    def read_wstr(self, addr, max_chars=256):
        if addr == 0x3000:
            return "APP1"
        if addr == 0x7000:
            return "C:\\DATA\\*.*"
        return ""
    def read_utf8(self, addr, max_len=256):
        if addr in (0x3000, 0x4000):
            return "APP1"
        return ""

def ctx_bytes():
    raw = bytearray(40)
    struct.pack_into("<I", raw, 8, 0x3000)   # LFN
    struct.pack_into("<I", raw, 12, 0x4000)  # 8.3
    struct.pack_into("<I", raw, 20, 1234)    # size
    struct.pack_into("<I", raw, 24, 0x5A210000)  # FAT date/time
    raw[37] = 0x10                            # directory
    return bytes(raw)

class FakeDbg:
    def __init__(self, success_mask=0x37, no_mask=False):
        self.calls = []
        self.ctx = b""
        self.success_mask = success_mask
        self.no_mask = no_mask
    def call(self, addr, *args):
        self.calls.append((addr, args))
        if addr == hpfs.W_FIND_FIRST:
            if len(args) == 2:
                if self.no_mask:
                    self.ctx = ctx_bytes()
                    return 0
                return -1
            if args[2] == self.success_mask:
                self.ctx = ctx_bytes()
                return 0
            return -1
        if addr == hpfs.W_FIND_NEXT:
            return -1
        if addr == hpfs.FIND_CLOSE:
            return 0
        return 0
    def read_mem(self, addr, n):
        if addr == 0x5000:
            return self.ctx[:n]
        return b"\x00" * n
    def write_mem_bytes(self, addr, data):
        pass

for dbg in (FakeDbg(0x37), FakeDbg(None, no_mask=True), FakeDbg(0x00)):
    fs = hpfs.HPFileSystem(dbg, FakeMem())
    items = fs.list_dir("C:\\DATA")
    for it in items:
        print(it)
    assert len(items) == 1, "expected one entry, got %r" % (items,)
    assert items[0]["name"] == "APP1"
    assert items[0]["is_dir"]
    assert items[0]["size"] == 1234
    assert fs.last_error is None
    assert fs.copy_file("C:\\DATA\\a.txt", "C:\\APPS\\a.txt") is True
    first = [c for c in dbg.calls if c[0] == hpfs.W_FIND_FIRST][0]
    assert len(first[1]) == 3 and first[1][2] == 0x37, \
        "mask 0x37 must be tried first (like the original Python FM)"
print("HPFS HOST TEST PASSED")
