#include "vista_rx_frame.h"

#include <string.h>

enum {
    ENVELOPE_BYTES = 8, /* both the PGIO header and the terminal trailer */
    MAX_RECORD_BYTES = 128 * 0x3fff, /* MAC fragment count and length fields */
    MAX_FRAME_BYTES = 0xffffff
};

static uint32_t read_le24(const uint8_t *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16;
}

vista_rx_frame_status vista_rx_frame_verify(uint64_t epoch, const vista_rx_frame_record *records,
                                            size_t count, uint8_t *output, size_t capacity,
                                            vista_rx_frame_info *info) {
    if (!info) return VISTA_FRAME_INVALID;
    *info = (vista_rx_frame_info){0};
    if (!records || !output || count == 0 || count > UINT32_C(65536)) return VISTA_FRAME_INVALID;

    vista_rx_frame_info frame = {0};
    for (size_t i = 0; i < count; ++i) {
        const vista_rx_frame_record *r = &records[i];
        if (r->state != VISTA_FRAME_TRUSTED_CLEAR) return VISTA_FRAME_NOT_CLEAR;
        if (r->epoch != epoch || r->loss_before ||
            (i && r->sequence != (uint16_t)(records[i-1].sequence + 1u))) {
            return VISTA_FRAME_DISCONTINUITY;
        }
        const uint8_t *p = r->body;
        size_t n = r->body_bytes;
        if (r->complete != 1 || !p || !n || n != r->declared_bytes || n > MAX_RECORD_BYTES) {
            return VISTA_FRAME_INVALID;
        }
        int tagged = p[0] == 'P' || p[0] == 'G' || p[0] == 'I' || p[0] == 'O';
        if (tagged != (i == 0)) return VISTA_FRAME_INVALID;
        if (tagged) {
            if (n <= ENVELOPE_BYTES) return VISTA_FRAME_INVALID;
            frame.tag = p[0];
            frame.frame_counter24 = read_le24(p+1);
            p += ENVELOPE_BYTES;
            n -= ENVELOPE_BYTES;
        }

        /* record_layout() checks ambiguity before it removes the trailer. */
        if (n < 5 || memcmp(p, "\x00\x00\x00\x01", 4) || (p[4] & 0xe0) != 0x60 ||
            (r->sequence == 0 && n - 4 >= 16)) return VISTA_FRAME_INVALID;
        int terminal = p[n-1] == 0;
        if (terminal != (i == count - 1)) return VISTA_FRAME_INVALID;
        if (terminal) {
            if (n < 5 + ENVELOPE_BYTES) return VISTA_FRAME_INVALID;
            n -= ENVELOPE_BYTES;
        }
        if (n > MAX_FRAME_BYTES - frame.bytes) return VISTA_FRAME_INVALID;
        frame.bytes += n;
        /* The 24-bit length bound keeps even the maximum byte sum in uint32_t. */
        for (size_t j = 0; j < n; ++j) frame.byte_sum += p[j];
        if (terminal) {
            const uint8_t *tail = p+n;
            uint32_t sum = read_le24(tail) | (uint32_t)tail[3] << 24;
            if (frame.byte_sum != sum || frame.bytes != read_le24(tail+4)) return VISTA_FRAME_INVALID;
        }
    }

    if (capacity < frame.bytes) return VISTA_FRAME_NO_SPACE;
    for (size_t i = 0; i < count; ++i) {
        size_t start = i == 0 ? ENVELOPE_BYTES : 0;
        size_t end = records[i].body_bytes;
        if (i == count - 1) end -= ENVELOPE_BYTES;
        memcpy(output, records[i].body + start, end - start);
        output += end - start;
    }
    *info = frame;
    return VISTA_FRAME_OK;
}
