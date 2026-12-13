/*
 * fmui.h -- nbmanager native UI runtime for the HP Prime G1.
 *
 * fmui.elf is a position-independent ELF loaded into the calculator's
 * MicroPython heap by calc/main.py (the same shellcode loader primeLua and
 * primetcc use).  It owns the LCD framebuffer and the Unifont/GB2312 text
 * renderer; the file-manager logic and input polling stay in Python.
 *
 * Python calls fmui_entry() once; it returns a pointer to struct fmui_api.
 * The pointer is valid for the lifetime of the loaded image.  Every API
 * function is a normal AAPCS call through the firmware's `debug` device.
 *
 * Everything drawn by the renderer goes straight to the LCD framebuffer
 * (32-bit 0xAARRGGBB), so the Python side must not call PPL RECT/TEXTOUT/
 * BLIT while the native UI is active.
 */
#ifndef FMUI_H
#define FMUI_H

#include <stdint.h>

#define FMUI_MAGIC 0x49554D46u /* "FMUI" */
#define FMUI_VERSION 2u
#define FMUI_LCD_W 320
#define FMUI_LCD_H 240

/* ---- command batch -------------------------------------------------------
 * A batch is a concatenation of little-endian records.  Python builds it in
 * a malloc'd buffer and calls render(addr, len).  Records:
 *
 *   1  FILL   s16 x, s16 y, s16 w, s16 h, u32 color
 *   2  TEXT   s32 x, s32 y, u32 color, u8 flags, u16 len, u8 text[len]
 *   3  CLIP   s16 x, s16 y, s16 w, s16 h
 *   4  RESET  (no arguments)
 *   5  PIXEL  s16 x, s16 y, u32 color
 *   6  HLINE  s16 x, s16 y, s16 w, u32 color
 *   7  VLINE  s16 x, s16 y, s16 h, u32 color
 *   8  SCROLL s16 x, s16 y, s16 w, s16 h, s16 dy
 *
 * TEXT flags bit 0: the bytes are GB2312/GBK rather than UTF-8.  ASCII bytes
 * inside a GB line are still ASCII (same rule as the original viewer).
 */
#define FMUI_CMD_FILL 1
#define FMUI_CMD_TEXT 2
#define FMUI_CMD_CLIP 3
#define FMUI_CMD_RESET 4
#define FMUI_CMD_PIXEL 5
#define FMUI_CMD_HLINE 6
#define FMUI_CMD_VLINE 7
#define FMUI_CMD_SCROLL 8

#define FMUI_TEXT_GB 1

struct fmui_api {
    uint32_t magic;   /* FMUI_MAGIC */
    uint32_t version; /* FMUI_VERSION */
    uintptr_t render; /* int render(const uint8_t *cmds, int len) */
    uintptr_t text_w; /* int text_w(const uint8_t *s, int len, int gb) */
    uintptr_t ping;   /* unsigned ping(void) */
};

/* Implemented by fmui.c, linked into fmui.elf.  Returns 0 on failure or the
 * address of struct fmui_api. */
uintptr_t fmui_entry(void);

#endif /* FMUI_H */
