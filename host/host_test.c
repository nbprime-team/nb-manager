/*
 * host_test.c -- build fmui.c on a PC with a fake LCD descriptor and verify
 * the command batch, the clipping, the Unifont/GB2312 renderer and the API
 * table.  This is not linked into fmui.elf.
 */
#include <stdio.h>
#include <string.h>
#include <stdint.h>

#include "fmui.h"

#define W 320
#define H 240

static unsigned int fake_fb[W * H];
static unsigned char lcd_mem[32];
static void *lcd_ptr = lcd_mem;

/* fmui.c calls this; on the device svc.s provides it. */
uintptr_t hp_svc_getlcd(uintptr_t dummy) {
    (void)dummy;
    return (uintptr_t)&lcd_ptr;
}

static int failures = 0;
static void check(int cond, const char *what) {
    printf("%-58s %s\n", what, cond ? "ok" : "FAIL");
    if (!cond) ++failures;
}

static unsigned char batch[8192];
static int blen;

static void b8(unsigned v) { batch[blen++] = (unsigned char)v; }
static void b16(int v) {
    unsigned u = (unsigned)v;
    b8(u & 0xFF);
    b8((u >> 8) & 0xFF);
}
static void b32(unsigned v) {
    b8(v & 0xFF);
    b8((v >> 8) & 0xFF);
    b8((v >> 16) & 0xFF);
    b8((v >> 24) & 0xFF);
}
static void cmd_fill(int x, int y, int w, int h, unsigned c) {
    b8(FMUI_CMD_FILL); b16(x); b16(y); b16(w); b16(h); b32(c);
}
static void cmd_text(int x, int y, unsigned c, int gb, const void *s, int n) {
    b8(FMUI_CMD_TEXT); b32((unsigned)x); b32((unsigned)y); b32(c);
    b8(gb ? FMUI_TEXT_GB : 0);
    b16(n);
    memcpy(batch + blen, s, (size_t)n);
    blen += n;
}
static void cmd_clip(int x, int y, int w, int h) {
    b8(FMUI_CMD_CLIP); b16(x); b16(y); b16(w); b16(h);
}
static void cmd_scroll(int x, int y, int w, int h, int dy) {
    b8(FMUI_CMD_SCROLL); b16(x); b16(y); b16(w); b16(h); b16(dy);
}

int main(void) {
    memset(lcd_mem, 0, sizeof(lcd_mem));
    *(uint16_t *)(lcd_mem + 0) = 0x5850;
    *(uint16_t *)(lcd_mem + 2) = W;
    *(uint16_t *)(lcd_mem + 4) = H;
    *(uint16_t *)(lcd_mem + 6) = 32;
    *(uint16_t *)(lcd_mem + 8) = W * 4;
    *(uint16_t *)(lcd_mem + 10) = 2;
    *(uintptr_t *)(lcd_mem + 16) = (uintptr_t)fake_fb;

    uintptr_t api_addr = fmui_entry();
    check(api_addr != 0, "fmui_entry initialises the LCD");
    struct fmui_api *api = (struct fmui_api *)api_addr;
    check(api && api->magic == FMUI_MAGIC, "API table magic is FMUI");
    check(api && api->version == FMUI_VERSION, "API table version matches");

    typedef int (*render_fn)(const unsigned char *, int);
    typedef int (*text_w_fn)(const unsigned char *, int, int);
    render_fn render = (render_fn)api->render;
    text_w_fn text_w = (text_w_fn)api->text_w;

    /* fill + clipping */
    memset(fake_fb, 0, sizeof(fake_fb));
    blen = 0;
    cmd_fill(1, 2, 2, 3, 0x112233);
    check(render(batch, blen) == 1, "render accepts a FILL batch");
    check(fake_fb[2 * W + 1] == 0xFF112233u && fake_fb[4 * W + 2] == 0xFF112233u,
          "FILL writes 0xAARRGGBB pixels");
    check(fake_fb[2 * W + 3] == 0 && fake_fb[5 * W + 1] == 0,
          "FILL stays inside its rectangle");

    memset(fake_fb, 0, sizeof(fake_fb));
    blen = 0;
    cmd_clip(0, 0, 10, 10);
    cmd_fill(9, 9, 5, 5, 0xABCDEF);
    b8(FMUI_CMD_RESET);
    check(render(batch, blen) == 1, "render accepts CLIP/FILL/RESET");
    check(fake_fb[9 * W + 9] == 0xFFABCDEFu && fake_fb[10 * W + 10] == 0,
          "CLIP limits FILL to the clip rectangle");

    /* ASCII text: width and ink */
    check(text_w((const unsigned char *)"ABC", 3, 0) == 24,
          "text_w ASCII is 8 px/cell");
    memset(fake_fb, 0xFF, sizeof(fake_fb));
    blen = 0;
    cmd_text(0, 0, 0x111111, 0, "ABC", 3);
    check(render(batch, blen) == 1, "render accepts a TEXT batch");
    int ink = 0;
    for (int i = 0; i < W * H; ++i)
        if (fake_fb[i] != 0xFFFFFFFFu) ++ink;
    check(ink > 10, "TEXT draws ink pixels");

    /* GB2312: 中 (D6 D0) = 16 px, ASCII after it = 8 px */
    const unsigned char gb[] = {0xD6, 0xD0, 'A'};
    check(text_w(gb, 3, 1) == 24, "text_w GB2312 is 16 px + ASCII 8 px");
    memset(fake_fb, 0xFF, sizeof(fake_fb));
    blen = 0;
    cmd_text(0, 0, 0x111111, 1, gb, 3);
    check(render(batch, blen) == 1, "render accepts a GB2312 TEXT batch");
    ink = 0;
    for (int i = 0; i < W * H; ++i)
        if (fake_fb[i] != 0xFFFFFFFFu) ++ink;
    check(ink > 10, "GB2312 TEXT draws ink pixels");

    /* other primitives */
    memset(fake_fb, 0, sizeof(fake_fb));
    blen = 0;
    b8(FMUI_CMD_PIXEL); b16(5); b16(5); b32(0x00FF00);
    b8(FMUI_CMD_HLINE); b16(10); b16(10); b16(3); b32(0x0000FF);
    b8(FMUI_CMD_VLINE); b16(20); b16(20); b16(3); b32(0xFF0000);
    check(render(batch, blen) == 1, "render accepts PIXEL/HLINE/VLINE");
    check(fake_fb[5 * W + 5] == 0xFF00FF00u, "PIXEL writes one pixel");
    check(fake_fb[10 * W + 10] == 0xFF0000FFu && fake_fb[10 * W + 12] == 0xFF0000FFu,
          "HLINE writes a horizontal span");
    check(fake_fb[22 * W + 20] == 0xFFFF0000u, "VLINE writes a vertical span");

    /* SCROLL: ten 1px rows, then move the block up by 3 rows. */
    blen = 0;
    b8(FMUI_CMD_RESET);
    for (int r = 0; r < 10; ++r) {
        cmd_fill(50, 50 + r, 10, 1, 0x100 + r);
    }
    cmd_scroll(50, 50, 10, 10, 3);
    check(render(batch, blen) == 1, "render accepts SCROLL");
    check(fake_fb[50 * W + 50] == 0xFF000103u,
          "SCROLL moves pixels up");
    check(fake_fb[59 * W + 50] == 0xFF000109u,
          "SCROLL leaves the exposed band untouched");

    typedef unsigned (*ping_fn)(void);
    ping_fn ping = (ping_fn)api->ping;
    check(ping() == FMUI_VERSION, "ping returns the API version");

    printf("\n%s (%d failure%s)\n", failures ? "FMUI HOST TEST FAILED" : "FMUI HOST TEST PASSED",
           failures, failures == 1 ? "" : "s");
    return failures ? 1 : 0;
}
