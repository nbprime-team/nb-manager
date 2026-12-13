# -*- coding: utf-8 -*-
"""Host check of the built fmui.elf: PIE layout, API table, relocations.

Run: python3 tests/check_elf.py
"""
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "calc"))
import nbmanager_fmloader as F

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ELF = os.path.join(ROOT, "fmui.elf")
data = open(ELF, "rb").read()

failures = []
def check(cond, what):
    print("%-58s %s" % (what, "ok" if cond else "FAIL"))
    if not cond:
        failures.append(what)

check(data[:4] == b"\x7fELF", "fmui.elf is an ELF")
check(struct.unpack_from("<H", data, 16)[0] == 3, "e_type is DYN (PIE)")
e_entry = struct.unpack_from("<I", data, 24)[0]
check(e_entry != 0, "entry point is set")

need = F.ElfTools.get_elf_memory_size(ELF)
print("  loader need: %d bytes" % need)
check(300000 < need < 1048576, "loaded image fits comfortably below 1 MiB")

# find the API table by its magic; the first occurrence should be g_api
magic = struct.pack("<I", F.FMUI_MAGIC)
pos = data.find(magic)
check(pos >= 0, "FMUI API magic present")
if pos >= 0:
    words = struct.unpack_from("<5I", data, pos)
    check(words[0] == F.FMUI_MAGIC, "API magic matches")
    check(words[1] == F.FMUI_VERSION, "API version matches")
    check(words[2] < need and words[3] < need and words[4] < need,
          "API function pointers are inside the image")
    print("  api table at file offset 0x%X, funcs %s" %
          (pos, [hex(w) for w in words[2:]]))

# only R_ARM_RELATIVE relocations (the shellcode loader handles nothing else)
phoff = struct.unpack_from("<I", data, 28)[0]
phentsize = struct.unpack_from("<H", data, 42)[0]
phnum = struct.unpack_from("<H", data, 44)[0]
loads, dyn = [], None
for i in range(phnum):
    p = phoff + i * phentsize
    t, off, vaddr, paddr, filesz, memsz, flags, align = struct.unpack_from(
        "<IIIIIIII", data, p)
    if t == 1:
        loads.append((vaddr, off, memsz))
    elif t == 2:
        dyn = off
check(dyn is not None, "PT_DYNAMIC present")
if dyn is not None:
    tags = {}
    o = dyn
    while True:
        tag, val = struct.unpack_from("<II", data, o)
        if tag == 0:
            break
        tags[tag] = val
        o += 8
    rel = tags.get(17, 0)
    relsz = tags.get(18, 0)
    check(rel != 0 and relsz > 0, "DT_REL present")
    bad = []
    for i in range(relsz // 8):
        r_off, r_info = struct.unpack_from("<II", data, rel + i * 8)
        rtype = r_info & 0xFF
        if rtype != 23:
            bad.append((hex(r_off), rtype))
    check(not bad, "all relocations are R_ARM_RELATIVE (%d)" % (relsz // 8))
    if bad:
        print("  unexpected:", bad[:8])

# the entry is inside the first executable PT_LOAD
in_load = any(vaddr <= e_entry < vaddr + memsz for vaddr, off, memsz in loads)
check(in_load, "entry point lies in a PT_LOAD segment")

print("\n%s (%d failure%s)" % ("ELF CHECK FAILED" if failures else "ELF CHECK PASSED",
                               len(failures), "" if len(failures) == 1 else "s"))
sys.exit(1 if failures else 0)
