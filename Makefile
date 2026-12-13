# nbmanager native UI runtime (fmui.elf)
#
# The ELF is loaded into the MicroPython heap by calc/main.py, not started by
# Upsilon, so it is a PIE with only R_ARM_RELATIVE relocations.  Everything is
# freestanding: no libc, only libgcc for division and the get_lcd SVC stub.

CROSS    ?= arm-none-eabi-
CC       := $(CROSS)gcc
AS       := $(CROSS)gcc
READELF  := $(CROSS)readelf
SIZE     := $(CROSS)size

BUILD    := build
TARGET   := fmui.elf
DEPLOY   ?= ../dist/nbmanager

CFLAGS := -mcpu=arm926ej-s -marm -mlittle-endian -mfloat-abi=soft \
          -mthumb-interwork -mno-unaligned-access -Os \
          -fPIC -ffreestanding -fno-builtin -fno-common \
          -ffunction-sections -fdata-sections \
          -Wall -Wextra -Wno-unused-parameter -Isrc
ASFLAGS := -mcpu=arm926ej-s -marm -mlittle-endian -mfloat-abi=soft \
           -mthumb-interwork -Isrc
LDFLAGS := -nostdlib -fPIC -pie -Wl,-e,fmui_entry -Wl,--gc-sections \
           -Wl,--build-id=none
LDLIBS  := -lgcc

.PHONY: all check clean deploy host

all: $(TARGET)

$(BUILD):
	@mkdir -p $(BUILD)

$(BUILD)/fmui.o: src/fmui.c src/fmui.h src/font_uf.h src/font_gb.h | $(BUILD)
	$(CC) $(CFLAGS) -c $< -o $@

$(BUILD)/svc.o: src/svc.s | $(BUILD)
	$(AS) $(ASFLAGS) -c $< -o $@

$(TARGET): $(BUILD)/fmui.o $(BUILD)/svc.o
	$(CC) $(LDFLAGS) -o $@ $(BUILD)/fmui.o $(BUILD)/svc.o $(LDLIBS)
	@python3 tools/fix_relocs.py $@
	@python3 tools/gen_size.py $@ calc/fmui_size.py
	@$(READELF) -h $@ | grep -E 'Type:|Entry point'
	@$(READELF) -r $@ | awk 'NF>2 {print $$3}' | sort | uniq -c | sort -rn | head -5
	@$(SIZE) $@

# Host-side test with a fake LCD; not part of fmui.elf.
host:
	@mkdir -p $(BUILD)
	cc -O2 -Wall -Wextra -fno-builtin -DFMUI_HOST -Isrc \
	   -o $(BUILD)/host_test host/host_test.c src/fmui.c
	./$(BUILD)/host_test

check: host

deploy: $(TARGET)
	@mkdir -p $(DEPLOY)
	@python3 tools/gen_build.py calc/nbmanager_build.py
	cp -f $(TARGET) $(DEPLOY)/fmui.elf
	cp -f calc/main.py calc/nbmanager_fmloader.py calc/nbmanager_hpfs.py calc/fmui_size.py calc/nbmanager_build.py calc/nbmanager_log.py $(DEPLOY)/
	@echo "deployed to $(DEPLOY): fmui.elf, main.py, nbmanager_fmloader.py, nbmanager_hpfs.py, fmui_size.py, nbmanager_build.py, nbmanager_log.py"

clean:
	rm -rf $(BUILD) $(TARGET)
