/* Inert clear framing fixtures. No receiver, device or video input is needed. */
#include "vista_rx_records.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "line %d: %s\n", __LINE__, #x); exit(1); } } while (0)

static const uint8_t first[] = {'P',1,0,0,0,0,0,0, 0,0,0,1,0x61,1};
static const uint8_t last[] = {0,0,0,1,0x65,2, 203,0,0,0,12,0,0,0};

static uint64_t add(vista_rx_records *r, uint64_t sample, uint16_t seq, uint8_t fragment,
                    const uint8_t *body, size_t bytes) {
    uint8_t raw[32] = {0, (uint8_t)bytes, 0, (uint8_t)seq, (uint8_t)(seq >> 8), fragment, 1};
    CHECK(bytes <= sizeof(raw)-7);
    memcpy(raw+7, body, bytes);
    for (size_t i = 0; i < bytes+7; ++i) {
        uint8_t v = raw[i];
        raw[i] = 0;
        for (int j=0; j<8; ++j) raw[i] |= ((v >> j) & 1u) << (7-j);
    }
    uint64_t original;
    CHECK(vista_rx_records_add(r, sample, raw, (int)bytes+7, &original));
    return original;
}

static vista_rx_frame_status frame(vista_rx_records *r) {
    uint8_t out[12];
    memset(out, 0xa5, sizeof(out));
    vista_rx_frame_info info;
    vista_rx_frame_status status = vista_rx_records_frame(r, 65535, 2, NULL, NULL, out, sizeof(out), &info);
    if (status == VISTA_FRAME_OK) {
        CHECK(info.bytes == sizeof(out) && info.byte_sum == 203);
        CHECK(!memcmp(out,first+8,6) && !memcmp(out+6,last,6));
    } else {
        CHECK(!info.bytes);
        for (size_t i=0; i<sizeof(out); ++i) CHECK(out[i] == 0xa5);
    }
    return status;
}

int main(void) {
    vista_rx_records *r = vista_rx_records_create(42, VISTA_FRAME_TRUSTED_CLEAR);
    CHECK(r);
    CHECK(add(r,100,65535,0x80,first,sizeof(first)) == 100);
    CHECK(add(r,200,0,0x80,last,sizeof(last)) == 200);
    CHECK(add(r,300,65535,0x80,first,sizeof(first)) == 100); /* late retransmission */
    CHECK(vista_rx_records_count(r) == 2 && frame(r) == VISTA_FRAME_OK);
    const vista_rx_record_info *a = vista_rx_records_at(r,0);
    CHECK(a && a->unique_fragments == 1 && a->observations == 2 && a->last_new.sample == 100);
    uint8_t changed[sizeof(first)];
    memcpy(changed,first,sizeof(first));
    changed[2] ^= 1;
    add(r,400,65535,0x80,changed,sizeof(changed));
    CHECK(frame(r) == VISTA_FRAME_INVALID);  /* even after an apparently complete range */
    vista_rx_records_destroy(r);

    r = vista_rx_records_create(43, VISTA_FRAME_TRUSTED_CLEAR);
    add(r,100,65535,0,first,10);
    add(r,200,0,0x80,last,sizeof(last));
    add(r,300,65535,0x81,first+10,sizeof(first)-10);
    CHECK(frame(r) == VISTA_FRAME_DISCONTINUITY); /* new bytes crossed the next record */
    vista_rx_records_destroy(r);

    r = vista_rx_records_create(44, VISTA_FRAME_TRUSTED_CLEAR);
    add(r,100,65535,0x80,first,sizeof(first));
    add(r,150,4000,0x80,last,sizeof(last));
    add(r,200,0,0x80,last,sizeof(last));
    CHECK(frame(r) == VISTA_FRAME_DISCONTINUITY); /* cannot cherry-pick across a record */
    vista_rx_records_destroy(r);

    r = vista_rx_records_create(45, VISTA_FRAME_UNKNOWN);
    add(r,100,65535,0x80,first,sizeof(first));
    add(r,200,0,0x80,last,sizeof(last));
    CHECK(frame(r) == VISTA_FRAME_NOT_CLEAR);
    vista_rx_records_destroy(r);
    puts("PASS: one-span record order, exact repeats, conflicts and clear provenance");
    return 0;
}
