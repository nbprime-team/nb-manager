/*
 * fmui.c -- nbmanager native UI runtime for the HP Prime G1.
 *
 * This is a deliberately small extract of the original native renderer: direct writes to
 * the 32-bit LCD framebuffer plus the embedded Unifont/GB2312 glyph tables.
 * It is built as a PIE and loaded into the calculator's MicroPython heap by
 * the Python launcher (primeLua/primetcc loader).  There is no libc and no
 * firmware font/drawing call: the only firmware dependency is get_lcd
 * (svc 0x1008d).
 *
 * The Python side sends compact command batches (see fmui.h); this file is
 * the only place that touches pixels.  Input stays in Python via
 * hpprime.keyboard()/hpprime.mouse(), so no get_event hook is installed and
 * the load/unload path is as boring as possible.
 */
#include <stdint.h>

#include "fmui.h"

/* The generated headers declare `struct uf_glyph_t` / `struct gb_glyph_t`;
 * The original is C++ so it can use the bare names.  Forward typedefs let the C
 * compiler use the same names. */
typedef struct uf_glyph_t uf_glyph_t;
typedef struct gb_glyph_t gb_glyph_t;

#include "font_uf.h"
#include "font_gb.h"

typedef unsigned int u32;
typedef unsigned short u16;
typedef signed short s16;
typedef unsigned char u8;
typedef unsigned int usize;

/* ---- tiny freestanding C runtime ---------------------------------------- */
/* GCC may emit these even with -ffreestanding; there is no libc in the image. */
void *memcpy(void *dst, const void *src, usize n) {
    u8 *d = (u8 *)dst;
    const u8 *s = (const u8 *)src;
    while (n--) *d++ = *s++;
    return dst;
}

void *memset(void *dst, int c, usize n) {
    u8 *d = (u8 *)dst;
    while (n--) *d++ = (u8)c;
    return dst;
}

extern uintptr_t hp_svc_getlcd(uintptr_t dummy);

/* ---- framebuffer -------------------------------------------------------- */
static u32 *g_fb;
static int g_stride;
static int g_w;
static int g_h;
static int g_color = 0xFFFFFF;

#ifdef FMUI_HOST
static int ptr_ok(uintptr_t p) { return p != 0; }
#else
/* After an unexpected calculator reset get_lcd() can briefly return a stale
 * or not-yet-initialized descriptor.  Do not dereference it blindly: a bad
 * pointer here resets the whole firmware. */
static int ptr_ok(uintptr_t p) {
    return p >= 0x30000000u && p < 0x40000000u && (p & 3u) == 0;
}
#endif

static int fb_init(void) {
    uintptr_t p = hp_svc_getlcd(0);
    if (!ptr_ok(p)) return 0;
    uintptr_t q = *(uintptr_t *)p;
    if (!ptr_ok(q)) return 0;
    int w = *(const u16 *)(q + 2);
    int h = *(const u16 *)(q + 4);
    int bits = *(const u16 *)(q + 6);
    int pitch = *(const u16 *)(q + 8);
#ifdef FMUI_HOST
    uintptr_t fb = *(const uintptr_t *)(q + 16);
#else
    uintptr_t fb = *(const u32 *)(q + 16);
#endif
    if (w < FMUI_LCD_W || h < FMUI_LCD_H || bits != 32 || !ptr_ok(fb))
        return 0;
    if (!pitch) pitch = w * 4;
    if (pitch < w * 4) return 0;
    g_fb = (u32 *)fb;
    g_stride = pitch / 4;
    g_w = w;
    g_h = h;
    return 1;
}

/* ---- clipping ----------------------------------------------------------- */
static int g_clip_x0, g_clip_y0, g_clip_x1, g_clip_y1;

static void reset_clip(void) {
    g_clip_x0 = 0;
    g_clip_y0 = 0;
    g_clip_x1 = FMUI_LCD_W - 1;
    g_clip_y1 = FMUI_LCD_H - 1;
}

static void set_clip(int x, int y, int w, int h) {
    if (w <= 0 || h <= 0) {
        g_clip_x1 = g_clip_x0 - 1;
        g_clip_y1 = g_clip_y0 - 1;
        return;
    }
    int x1 = x + w - 1;
    int y1 = y + h - 1;
    if (x < 0) x = 0;
    if (y < 0) y = 0;
    if (x1 >= FMUI_LCD_W) x1 = FMUI_LCD_W - 1;
    if (y1 >= FMUI_LCD_H) y1 = FMUI_LCD_H - 1;
    g_clip_x0 = x;
    g_clip_y0 = y;
    g_clip_x1 = x1;
    g_clip_y1 = y1;
}

/* Fill a span with the current ink colour.  Clipped against the current area. */
static void fill_span(int x, int y, int w, int h) {
    if (!g_fb || w <= 0 || h <= 0) return;
    int x1 = x + w - 1;
    int y1 = y + h - 1;
    if (x < g_clip_x0) x = g_clip_x0;
    if (y < g_clip_y0) y = g_clip_y0;
    if (x1 > g_clip_x1) x1 = g_clip_x1;
    if (y1 > g_clip_y1) y1 = g_clip_y1;
    if (x > x1 || y > y1) return;
    u32 c = 0xFF000000u | (u32)(g_color & 0xFFFFFF);
    for (int yy = y; yy <= y1; ++yy) {
        u32 *row = g_fb + yy * g_stride;
        for (int xx = x; xx <= x1; ++xx) row[xx] = c;
    }
}

static void fill_rect(int x, int y, int w, int h, int color) {
    if (w <= 0 || h <= 0) return;
    g_color = color;
    fill_span(x, y, w, h);
}

/* Vertical pixel scroll of a rectangle inside the framebuffer.  dy > 0
 * moves the pixels up (scroll content toward the top), dy < 0 down.  The
 * exposed band is left as-is; the Python side fills/redraws just that band. */
static void scroll_rect(int x, int y, int w, int h, int dy) {
    if (!g_fb || w <= 0 || h <= 0 || dy == 0) return;
    int x1 = x + w - 1;
    int y1 = y + h - 1;
    if (x < g_clip_x0) x = g_clip_x0;
    if (y < g_clip_y0) y = g_clip_y0;
    if (x1 > g_clip_x1) x1 = g_clip_x1;
    if (y1 > g_clip_y1) y1 = g_clip_y1;
    if (x > x1 || y > y1) return;
    w = x1 - x + 1;
    h = y1 - y + 1;
    if (dy >= h || dy <= -h) return;
    if (dy > 0) {
        for (int r = 0; r < h - dy; ++r) {
            u32 *dst = g_fb + (y + r) * g_stride + x;
            u32 *src = dst + dy * g_stride;
            for (int c = 0; c < w; ++c) dst[c] = src[c];
        }
    } else {
        int d = -dy;
        for (int r = h - 1; r >= d; --r) {
            u32 *dst = g_fb + (y + r) * g_stride + x;
            u32 *src = dst - d * g_stride;
            for (int c = 0; c < w; ++c) dst[c] = src[c];
        }
    }
}

static void pixel(int x, int y, int color) {
    g_color = color;
    fill_span(x, y, 1, 1);
}

/* ---- decoding ----------------------------------------------------------- */
/* GB2312/GBK subset: lead 0xA1..0xF7, trail 0xA1..0xFE. */
static unsigned gb2312_decode(const u8 *p, int *used) {
    u8 hi = p[0];
    if (hi < 0xA1 || hi > 0xF7 || !p[1]) {
        *used = 1;
        return 0xFFFD;
    }
    u8 lo = p[1];
    if (lo < 0xA1 || lo > 0xFE) {
        *used = 1;
        return 0xFFFD;
    }
    *used = 2;
    return gb2312_map[(hi - 0xA1) * 94 + (lo - 0xA1)];
}

/* Decode one UTF-8 sequence. */
static unsigned utf8_next(const char *s, int *used) {
    u8 c = (u8)s[0];
    if (c < 0x80) {
        *used = 1;
        return c;
    }
    if ((c & 0xE0) == 0xC0) {
        *used = 2;
        return ((unsigned)(c & 0x1F) << 6) | ((u8)s[1] & 0x3F);
    }
    if ((c & 0xF0) == 0xE0) {
        *used = 3;
        return ((unsigned)(c & 0x0F) << 12) | (((u8)s[1] & 0x3F) << 6) |
               ((u8)s[2] & 0x3F);
    }
    if ((c & 0xF8) == 0xF0) {
        *used = 4;
        return ((unsigned)(c & 0x07) << 18) | (((u8)s[1] & 0x3F) << 12) |
               (((u8)s[2] & 0x3F) << 6) | ((u8)s[3] & 0x3F);
    }
    *used = 1;
    return 0xFFFD;
}

/* ---- glyph lookup ------------------------------------------------------- */
static const uf_glyph_t *glyph_of(unsigned cp) {
    int lo = 0, hi = UF_COUNT - 1;
    while (lo <= hi) {
        int mid = (lo + hi) >> 1;
        unsigned t = uf_table[mid].cp;
        if (cp < t) hi = mid - 1;
        else if (cp > t) lo = mid + 1;
        else return &uf_table[mid];
    }
    return 0;
}

static const gb_glyph_t *gb_glyph_of(unsigned cp) {
    int lo = 0, hi = GB_HAN_COUNT - 1;
    while (lo <= hi) {
        int mid = (lo + hi) >> 1;
        unsigned t = gb2312_han[mid].cp;
        if (cp < t) hi = mid - 1;
        else if (cp > t) lo = mid + 1;
        else return &gb2312_han[mid];
    }
    return 0;
}

static int char_adv_cp(unsigned cp) {
    if (cp == 0x3000) return 16;
    const uf_glyph_t *g = glyph_of(cp);
    if (g) return g->w;
    if (gb_glyph_of(cp)) return 16;
    return 8;
}

static void draw_glyph_at(int x, int top, const uf_glyph_t *g) {
    if (!g) return;
    for (int r = 0; r < g->n; ++r) {
        unsigned bits = g->rows[r];
        int y = top + g->off + r;
        if (!bits || y < 0 || y >= FMUI_LCD_H) continue;
        int c = 0;
        while (c < g->w) {
            if (!((bits >> (15 - c)) & 1)) {
                ++c;
                continue;
            }
            int c2 = c;
            while (c2 + 1 < g->w && ((bits >> (15 - (c2 + 1))) & 1)) ++c2;
            fill_span(x + c, y, c2 - c + 1, 1);
            c = c2 + 1;
        }
    }
}

static void draw_missing(int x, int top, int adv) {
    fill_rect(x + 2, top + 3, adv - 4, 1, g_color);
    fill_rect(x + 2, top + 13, adv - 4, 1, g_color);
    fill_rect(x + 2, top + 3, 1, 11, g_color);
    fill_rect(x + adv - 3, top + 3, 1, 11, g_color);
}

/* Width of a byte range; `gb` selects GB2312 instead of UTF-8. */
static int text_width_n(const u8 *s, int n, int gb) {
    int w = 0, i = 0;
    while (i < n) {
        unsigned cp;
        int used = 1;
        if (gb && s[i] < 0x80) {
            cp = s[i];
        } else if (gb) {
            cp = gb2312_decode(s + i, &used);
        } else {
            cp = utf8_next((const char *)(s + i), &used);
        }
        if (used < 1) used = 1;
        if (i + used > n) used = n - i;
        i += used;
        if (cp == '\n' || cp == '\r') continue;
        w += char_adv_cp(cp);
    }
    return w;
}

/* Draw a byte range; glyphs entirely left of the clip are skipped without
 * touching the framebuffer (fast horizontal scrolling of long lines). */
static int draw_text_n(int x, int top, const u8 *s, int n, int gb, int color) {
    int cx = x;
    int i = 0;
    g_color = color;
    while (i < n) {
        unsigned cp;
        int used = 1;
        if (gb && s[i] < 0x80) {
            cp = s[i];
        } else if (gb) {
            cp = gb2312_decode(s + i, &used);
        } else {
            cp = utf8_next((const char *)(s + i), &used);
        }
        if (used < 1) used = 1;
        if (i + used > n) used = n - i;
        i += used;
        if (cp == '\n' || cp == '\r') continue;
        if (cp == ' ' || cp == 0x3000) {
            cx += (cp == ' ') ? 8 : 16;
            continue;
        }
        int adv = char_adv_cp(cp);
        if (cx + adv <= g_clip_x0) {
            cx += adv;
            continue;
        }
        if (cx > g_clip_x1) break;
        const uf_glyph_t *g = glyph_of(cp);
        if (g) {
            draw_glyph_at(cx, top, g);
            cx += g->w;
        } else {
            const gb_glyph_t *gg = gb_glyph_of(cp);
            if (gg) {
                for (int r = 0; r < gg->n; ++r) {
                    unsigned bits = gg->rows[r];
                    int y = top + gg->off + r;
                    if (!bits || y < 0 || y >= FMUI_LCD_H) continue;
                    int c = 0;
                    while (c < 16) {
                        if (!((bits >> (15 - c)) & 1)) {
                            ++c;
                            continue;
                        }
                        int c2 = c;
                        while (c2 + 1 < 16 && ((bits >> (15 - (c2 + 1))) & 1)) ++c2;
                        fill_span(cx + c, y, c2 - c + 1, 1);
                        c = c2 + 1;
                    }
                }
                cx += 16;
            } else {
                draw_missing(cx, top, 8);
                cx += 8;
            }
        }
    }
    return cx - x;
}

/* ---- command batch ------------------------------------------------------ */
static u16 rd16(const u8 *p) {
    return (u16)((u16)p[0] | ((u16)p[1] << 8));
}

static s16 rds16(const u8 *p) {
    return (s16)rd16(p);
}

static u32 rd32(const u8 *p) {
    return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) |
           ((u32)p[3] << 24);
}

static int fmui_render(const u8 *buf, int len) {
    if (!g_fb || !buf || len <= 0) return 0;
    int i = 0;
    while (i < len) {
        int cmd = buf[i++];
        if (cmd == FMUI_CMD_FILL) {
            if (i + 12 > len) return 0;
            int x = rds16(buf + i);
            int y = rds16(buf + i + 2);
            int w = rds16(buf + i + 4);
            int h = rds16(buf + i + 6);
            u32 c = rd32(buf + i + 8);
            i += 12;
            fill_rect(x, y, w, h, (int)c);
        } else if (cmd == FMUI_CMD_TEXT) {
            if (i + 15 > len) return 0;
            int x = (int)rd32(buf + i);
            int y = (int)rd32(buf + i + 4);
            u32 c = rd32(buf + i + 8);
            int flags = buf[i + 12];
            int n = rd16(buf + i + 13);
            i += 15;
            if (n < 0 || i + n > len) return 0;
            draw_text_n(x, y, buf + i, n, flags & FMUI_TEXT_GB, (int)c);
            i += n;
        } else if (cmd == FMUI_CMD_CLIP) {
            if (i + 8 > len) return 0;
            set_clip(rds16(buf + i), rds16(buf + i + 2),
                     rds16(buf + i + 4), rds16(buf + i + 6));
            i += 8;
        } else if (cmd == FMUI_CMD_RESET) {
            reset_clip();
        } else if (cmd == FMUI_CMD_PIXEL) {
            if (i + 8 > len) return 0;
            int x = rds16(buf + i);
            int y = rds16(buf + i + 2);
            u32 c = rd32(buf + i + 4);
            i += 8;
            pixel(x, y, (int)c);
        } else if (cmd == FMUI_CMD_HLINE) {
            if (i + 10 > len) return 0;
            int x = rds16(buf + i);
            int y = rds16(buf + i + 2);
            int w = rds16(buf + i + 4);
            u32 c = rd32(buf + i + 6);
            i += 10;
            fill_rect(x, y, w, 1, (int)c);
        } else if (cmd == FMUI_CMD_VLINE) {
            if (i + 10 > len) return 0;
            int x = rds16(buf + i);
            int y = rds16(buf + i + 2);
            int h = rds16(buf + i + 4);
            u32 c = rd32(buf + i + 6);
            i += 10;
            fill_rect(x, y, 1, h, (int)c);
        } else if (cmd == FMUI_CMD_SCROLL) {
            if (i + 10 > len) return 0;
            int x = rds16(buf + i);
            int y = rds16(buf + i + 2);
            int w = rds16(buf + i + 4);
            int h = rds16(buf + i + 6);
            int dy = rds16(buf + i + 8);
            i += 10;
            scroll_rect(x, y, w, h, dy);
        } else {
            return 0;
        }
    }
    return 1;
}

static int fmui_text_w(const u8 *s, int len, int gb) {
    if (!s || len <= 0) return 0;
    return text_width_n(s, len, gb);
}

static unsigned fmui_ping(void) {
    return FMUI_VERSION;
}

/* The API table lives in .data: the loader's R_ARM_RELATIVE pass fixes up the
 * three function pointers.  Python reads five 32-bit words starting here. */
static struct fmui_api g_api = {
    FMUI_MAGIC,
    FMUI_VERSION,
    (uintptr_t)&fmui_render,
    (uintptr_t)&fmui_text_w,
    (uintptr_t)&fmui_ping,
};

uintptr_t fmui_entry(void) {
    if (!fb_init()) return 0;
    reset_clip();
    return (uintptr_t)&g_api;
}
