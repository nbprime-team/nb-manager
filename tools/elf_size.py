#!/usr/bin/env python3
"""Print fmui.elf's loader allocation size (max p_vaddr+p_memsz over PT_LOAD)."""
import struct
import sys

path = sys.argv[1] if len(sys.argv) > 1 else "fmui.elf"
data = open(path, "rb").read()
if data[:4] != b"\x7fELF":
    raise SystemExit("not an ELF: " + path)
e_phoff = struct.unpack_from("<I", data, 28)[0]
e_phentsize = struct.unpack_from("<H", data, 42)[0]
e_phnum = struct.unpack_from("<H", data, 44)[0]
need = 0
for i in range(e_phnum):
    p = e_phoff + i * e_phentsize
    t, off, vaddr, paddr, filesz, memsz, flags, align = struct.unpack_from(
        "<IIIIIIII", data, p)
    if t == 1:
        end = vaddr + memsz
        if end > need:
            need = end
print((need + 3) & ~3)
