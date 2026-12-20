#include "vista_rx_frame.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #x); exit(1); } } while (0)

static const uint64_t epoch = UINT64_C(0x100000001);
static const uint8_t header[] = {'G', 0x34, 0x12, 0, 8, 0, 0, 1};
static const uint8_t prefix[] = {0, 0, 0, 1, 0x61};
static const uint8_t tail[] = {0x6f, 0x8e, 0, 0, 0x22, 1, 0, 0};

static vista_rx_frame_record record(uint16_t sequence, const uint8_t *p, size_t n) {
    return (vista_rx_frame_record){.epoch = epoch, .sequence = sequence, .state = VISTA_FRAME_TRUSTED_CLEAR,
        .complete = 1, .declared_bytes = n, .body = p, .body_bytes = n};
}

/* Sentinel data and stale metadata detect any partial publication on error. */
static void reject(const vista_rx_frame_record *r, size_t count, size_t cap, vista_rx_frame_status expected) {
    uint8_t out[300];
    memset(out, 0x77, sizeof(out));
    vista_rx_frame_info info = {.bytes = 1, .byte_sum = 2, .frame_counter24 = 3, .tag = 'P'};
    CHECK(cap <= sizeof(out));
    CHECK(vista_rx_frame_verify(epoch, r, count, out, cap, &info) == expected);
    CHECK(!info.bytes && !info.byte_sum && !info.frame_counter24 && !info.tag);
    for (size_t i = 0; i < sizeof(out); ++i) CHECK(out[i] == 0x77);
}

static void test_rollover(void) {
    /* The inert 290-byte reference from test_verify_pigeon_frame.py. */
    uint8_t first[8+256], middle[10], last[24+8];
    memcpy(first, header, 8);
    memcpy(first+8, prefix, 5);
    memset(first+13, 0x81, 251);
    memcpy(middle, prefix, 5);
    memset(middle+5, 0x83, 5);
    memcpy(last, prefix, 5);
    memset(last+5, 0xa5, 19);
    memcpy(last+24, tail, 8);
    vista_rx_frame_record r[] = {record(65535, first, sizeof(first)), record(0, middle, sizeof(middle)),
                                 record(1, last, sizeof(last))};
    uint8_t out[291] = {0};
    vista_rx_frame_info info;
    CHECK(vista_rx_frame_verify(epoch, r, 3, out, 290, &info) == VISTA_FRAME_OK);
    CHECK(info.bytes == 290 && info.byte_sum == 36463 && info.tag == 'G' && info.frame_counter24 == 0x1234);
    CHECK(!memcmp(out, first+8, 256) && !memcmp(out+256, middle, 10) && !memcmp(out+266, last, 24) && !out[290]);
    reject(r, 3, 289, VISTA_FRAME_NO_SPACE);
    reject(r, 2, 290, VISTA_FRAME_INVALID); /* missing terminal */
    r[2].sequence = 2;
    reject(r, 3, 290, VISTA_FRAME_DISCONTINUITY);
    r[2].sequence = 0;
    reject(r, 3, 290, VISTA_FRAME_DISCONTINUITY);
    r[2].sequence = 1;
    ++r[2].epoch;
    reject(r, 3, 290, VISTA_FRAME_DISCONTINUITY);
    r[2].epoch = epoch;
    r[1].loss_before = 1;
    reject(r, 3, 290, VISTA_FRAME_DISCONTINUITY);
    r[1].loss_before = 0;
    r[2].complete = 0;
    reject(r, 3, 290, VISTA_FRAME_INVALID);
    r[2].complete = 1;
    --r[2].declared_bytes;
    reject(r, 3, 290, VISTA_FRAME_INVALID);
    ++r[2].declared_bytes;
    middle[9] = 0; /* premature trailer */
    reject(r, 3, 290, VISTA_FRAME_INVALID);
    middle[9] = 0x83;
    middle[0] = 'I'; /* additional start */
    reject(r, 3, 290, VISTA_FRAME_INVALID);
    middle[0] = 0;
    last[24] ^= 1; /* incorrect byte sum */
    reject(r, 3, 290, VISTA_FRAME_INVALID);
    last[24] ^= 1;
    last[28] ^= 1; /* incorrect length */
    reject(r, 3, 290, VISTA_FRAME_INVALID);
}

static void test_single_record(void) {
    uint8_t body[28] = {'P', 0xff, 0xfe, 0xfd, 0, 0, 0, 0, 0, 0, 0, 1, 0x65, 1, 2, 3, 4, 5, 6,
                        123, 0, 0, 0, 11, 0, 0, 0};
    vista_rx_frame_record r = record(0, body, 27);
    vista_rx_frame_info info;
    uint8_t out[12];
    const char tags[] = "PGIO";
    for (size_t i = 0; i < 4; ++i) {
        body[0] = (uint8_t)tags[i];
        CHECK(vista_rx_frame_verify(epoch, &r, 1, out, sizeof(out), &info) == VISTA_FRAME_OK);
        CHECK(info.bytes == 11 && info.frame_counter24 == 0xfdfeff && info.tag == body[0]);
        CHECK(!memcmp(out, body+8, 11));
    }
    r.state = VISTA_FRAME_UNKNOWN;
    reject(&r, 1, 12, VISTA_FRAME_NOT_CLEAR);
    r.state = VISTA_FRAME_PROTECTED;
    reject(&r, 1, 12, VISTA_FRAME_NOT_CLEAR);
    r.state = VISTA_FRAME_TRUSTED_CLEAR;

    /* Exactly 16 bytes after the start code including the trailer, with a
     * correct length and sum. Only sequence zero is ambiguous here. */
    memmove(body+20, body+19, 8);
    body[19] = 1;
    body[20] = 124;
    body[24] = 12;
    r.body_bytes = r.declared_bytes = 28;
    reject(&r, 1, 12, VISTA_FRAME_INVALID);
    r.sequence = 1;
    CHECK(vista_rx_frame_verify(epoch, &r, 1, out, sizeof(out), &info) == VISTA_FRAME_OK);
    body[12] = 0x25;
    body[20] = 60; /* length and sum still match */
    reject(&r, 1, 12, VISTA_FRAME_INVALID);
    body[12] = 0x65;
    body[20] = 124;
    body[10] = 1;
    body[11] = 0;
    reject(&r, 1, 12, VISTA_FRAME_INVALID);
    body[10] = 0;
    body[11] = 1;
    body[0] = 0;
    reject(&r, 1, 12, VISTA_FRAME_INVALID);
    body[0] = 'O';
    for (size_t n = 0; n < 28; ++n) {
        r.body_bytes = r.declared_bytes = n;
        reject(&r, 1, 12, VISTA_FRAME_INVALID);
    }
    r.body_bytes = r.declared_bytes = SIZE_MAX;
    reject(&r, 1, 12, VISTA_FRAME_INVALID);
    r = record(1, NULL, 28);
    reject(&r, 1, 12, VISTA_FRAME_INVALID);
    reject(&r, 0, 12, VISTA_FRAME_INVALID);
    reject(&r, 65537, 12, VISTA_FRAME_INVALID);
    reject(NULL, 1, 12, VISTA_FRAME_INVALID);
}

static void test_wire_length_limit(void) {
    /* 16 contributions of 2^20 - 1 bytes, then 15 more: the largest LE24
     * length. Reuse immutable input rather than allocating a frame buffer. */
    enum { chunk = (1 << 20) - 1 };
    static uint8_t first[8+chunk];
    uint8_t last[16+8];
    vista_rx_frame_record r[17];
    memcpy(first, header, 8);
    memcpy(first+8, prefix, 5);
    memset(first+13, 0xff, chunk-5);
    r[0] = record(1, first, sizeof(first));
    for (size_t i = 1; i < 16; ++i) r[i] = record((uint16_t)(1+i), first+8, chunk);
    memcpy(last, prefix, 5);
    memset(last+5, 0xff, 10);
    uint32_t sum = (UINT32_C(0xffffff) - 17*5) * 255 + 17*(1+0x61);
    for (size_t i = 0; i < 4; ++i) last[15+i] = (uint8_t)(sum >> (8*i));
    memset(last+19, 0xff, 3);
    last[22] = 0;
    r[16] = record(17, last, 23);
    reject(r, 17, 0, VISTA_FRAME_NO_SPACE); /* passed framing, including the high sum byte */
    memmove(last+16, last+15, 8);
    last[15] = 0; /* same sum, one byte over the wire maximum */
    r[16] = record(17, last, 24);
    reject(r, 17, 0, VISTA_FRAME_INVALID);
}

int main(void) {
    test_rollover();
    test_single_record();
    test_wire_length_limit();
    puts("PASS: clear V1 record framing, sequence rollover and atomic rejection");
    return 0;
}
