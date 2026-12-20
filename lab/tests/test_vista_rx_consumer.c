/* Generated non-video fixtures by default. The optional host-only archive
 * regression is file replay with fixture block boundaries and stamps. */
#include "vista_rx_consumer.h"
#include "vista_llr.h"
#include "vista_turbo.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef __ANDROID__
#include <zlib.h>
#endif

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #x); exit(1); } } while (0)
enum { GRANT = VISTA_SPAN_MIN_SAMPLES };
static const uint64_t origin = UINT64_C(1) << 45, seq = UINT64_C(1) << 36, tick = UINT64_C(1) << 49;
static uint8_t generated[VISTA_RX_MAX_BLOCK_SAMPLES * VISTA_RX_SAMPLE_BYTES];

static vista_rx_event stamp(unsigned ordinal, unsigned offset, unsigned count) {
    return (vista_rx_event){.first_sample = origin + offset, .sequence = seq + ordinal,
        .first_tick = tick + offset / 32, .ticks_per_second = VISTA_RX_RATE_HZ / 32,
        .clock_id = 91, .stream_id = 77, .sample_count = count,
        .source_overflow_count = 12, .source_dropped_samples = 43};
}

static void submit(vista_rx_handoff *q, vista_rx_event e, const uint8_t *bytes) {
    CHECK(vista_rx_submit(q, &e, bytes, e.sample_count * VISTA_RX_SAMPLE_BYTES) == VISTA_RX_OK);
}

static void no_grant(void *context, const vista_rx_span_info *span, const vista_rx_compact_grant *grant) {
    (void)context; (void)span; (void)grant;
    CHECK(0 && "unexpected grant callback");
}

static void test_exact_extent(void) {
    vista_rx_handoff *q = vista_rx_create();
    vista_rx_consumer *c = vista_rx_consumer_create(q);
    CHECK(c);
    CHECK(!vista_rx_consumer_begin(c, UINT64_MAX, GRANT, 0, 0, no_grant, NULL));
    CHECK(!vista_rx_consumer_begin(c, origin, GRANT-1, 0, 0, no_grant, NULL));
    CHECK(!vista_rx_consumer_begin(c, origin, VISTA_SPAN_MAX_SAMPLES+1, 0, 0, no_grant, NULL));
    CHECK(vista_rx_consumer_begin(c, origin+101, GRANT, 1, 0, no_grant, NULL));
    CHECK(!vista_rx_consumer_begin(c, origin, GRANT, 0, 0, no_grant, NULL));
    vista_rx_span_info info;
    CHECK(vista_rx_consumer_poll(c, 0, &info) == VISTA_SPAN_PENDING && !info.copied);
    submit(q, stamp(0, 0, 99), generated); /* skip entire block */
    vista_rx_event first = stamp(3, 100, GRANT);
    first.source_loss = VISTA_RX_SOURCE_LOSS; /* all prior to requested start */
    submit(q, first, generated);
    CHECK(vista_rx_consumer_poll(c, 0, &info) == VISTA_SPAN_PENDING);
    CHECK(info.copied == GRANT-1 && info.blocks == 1 && !info.grants);
    submit(q, stamp(4, 100+GRANT, GRANT), generated);
    submit(q, stamp(5, 100+2*GRANT, 1), generated);
    CHECK(vista_rx_consumer_poll(c, 0, &info) == VISTA_SPAN_COMPLETE);
    CHECK(info.first_sample == origin+101 && info.samples == GRANT && info.copied == GRANT);
    CHECK(info.blocks == 2 && info.first_block.sequence == seq+3 && info.last_block.sequence == seq+4);
    CHECK(info.first_block.first_tick == tick+100/32 && info.last_block.first_tick == tick+(100+GRANT)/32);
    CHECK(!info.grants && !info.loss_before);
    CHECK(vista_rx_consumer_begin(c, origin+101+GRANT, GRANT, 0, 1, no_grant, NULL));
    CHECK(vista_rx_consumer_poll(c, 1, &info) == VISTA_SPAN_COMPLETE); /* retained tail */
    CHECK(info.blocks == 2 && info.first_block.sequence == seq+4 && info.last_block.sequence == seq+5);
    CHECK(vista_rx_consumer_begin(c, origin+101+2*GRANT, GRANT, 0, 0, no_grant, NULL));
    CHECK(vista_rx_consumer_poll(c, 1, &info) == VISTA_SPAN_TRUNCATED && !info.copied);
    vista_rx_consumer_destroy(c);
    vista_rx_destroy(q);
}

static void test_loss(unsigned loss) {
    vista_rx_handoff *q = vista_rx_create();
    vista_rx_consumer *c = vista_rx_consumer_create(q);
    CHECK(vista_rx_consumer_begin(c, origin, GRANT, 0, 0, no_grant, NULL));
    submit(q, stamp(0, 0, GRANT-1), generated);
    vista_rx_event e = stamp(1 + (loss == VISTA_RX_SEQUENCE_GAP),
                            GRANT-1 + (loss == VISTA_RX_SAMPLE_GAP), 1);
    if (loss == VISTA_RX_SOURCE_OVERFLOW) ++e.source_overflow_count;
    if (loss == VISTA_RX_SOURCE_LOSS) ++e.source_dropped_samples;
    if (loss == VISTA_RX_CLOCK_DISCONTINUITY) e.first_tick += 8;
    if (loss) submit(q, e, generated);
    vista_rx_span_info info;
    CHECK(vista_rx_consumer_poll(c, 1, &info) == (loss ? VISTA_SPAN_LOSS : VISTA_SPAN_TRUNCATED));
    CHECK(!info.grants && info.copied == GRANT-1 && info.loss_before == loss);
    if (loss == VISTA_RX_CLOCK_DISCONTINUITY) {
        /* Even as a fresh start this block's own stamp is off-grid. */
        CHECK(vista_rx_consumer_begin(c, e.first_sample, GRANT, 0, 0, no_grant, NULL));
        CHECK(vista_rx_consumer_poll(c, 0, &info) == VISTA_SPAN_LOSS && !info.copied);
    }
    vista_rx_consumer_destroy(c);
    vista_rx_destroy(q);
}

static void test_queue_loss(void) {
    vista_rx_handoff *q = vista_rx_create();
    vista_rx_consumer *c = vista_rx_consumer_create(q);
    CHECK(vista_rx_consumer_begin(c, origin, GRANT, 0, 0, no_grant, NULL));
    unsigned slots = VISTA_RX_BLOCK_SLOTS;
    for (unsigned i = 0; i < slots; ++i) submit(q, stamp(i, i, 1), generated);
    vista_rx_event dropped = stamp(slots, slots, 1);
    CHECK(vista_rx_submit(q, &dropped, generated, VISTA_RX_SAMPLE_BYTES) == VISTA_RX_FULL);
    vista_rx_span_info info;
    CHECK(vista_rx_consumer_poll(c, 0, &info) == VISTA_SPAN_PENDING && info.copied == slots);
    submit(q, stamp(slots+1, slots+1, GRANT), generated);
    CHECK(vista_rx_consumer_poll(c, 0, &info) == VISTA_SPAN_LOSS);
    CHECK(info.loss_before == VISTA_RX_QUEUE_OVERFLOW && !info.grants);
    /* Restart exactly after the dropped sample, using the retained good block. */
    CHECK(vista_rx_consumer_begin(c, origin+slots+1, GRANT, 0, 0, no_grant, NULL));
    CHECK(vista_rx_consumer_poll(c, 1, &info) == VISTA_SPAN_COMPLETE);
    CHECK(info.blocks == 1 && info.copied == GRANT && info.first_block.sequence == seq+slots+1);
    vista_rx_consumer_destroy(c);
    vista_rx_destroy(q);
}

static void test_labels(void) {
    enum { COUNT = VISTA_LLR_TONES * VISTA_LLR_ROWS * 6 };
    static float soft[COUNT];
    static uint8_t labels[COUNT/4];
    vista_mac_source src = {0, 1, 22};
    soft[0] = 6; soft[1] = 7; soft[2] = -6; soft[3] = -7;
    CHECK(vista_llr_pack(labels, sizeof(labels), src, 2, 1, soft, COUNT));
    CHECK(labels[0] == 0xe4);
    CHECK(vista_llr_expand(labels, COUNT, 22, 1, soft, COUNT));
    CHECK(soft[0] > 1 && soft[1] > 3 && soft[2] == -soft[0] && soft[3] == -soft[1]);
    CHECK(soft[VISTA_LLR_TONES*6-1] == soft[0] && soft[VISTA_LLR_TONES*6] == 0 && soft[COUNT-1] == 0);
    CHECK(!vista_llr_pack(labels, sizeof(labels), src, 2, 0, soft, COUNT));
}

static void test_maximum_span(void) {
    vista_rx_handoff *q = vista_rx_create();
    vista_rx_consumer *c = vista_rx_consumer_create(q);
    unsigned samples = VISTA_SPAN_MAX_SAMPLES, blocks = samples / VISTA_RX_MAX_BLOCK_SAMPLES;
    CHECK(vista_rx_consumer_begin(c, origin, samples, 0, 0, no_grant, NULL));
    for (unsigned i = 0; i < blocks; ++i)
        submit(q, stamp(i, i*VISTA_RX_MAX_BLOCK_SAMPLES, VISTA_RX_MAX_BLOCK_SAMPLES), generated);
    vista_rx_event after = stamp(blocks, samples, 1);
    CHECK(vista_rx_submit(q, &after, generated, VISTA_RX_SAMPLE_BYTES) == VISTA_RX_FULL);
    vista_rx_span_info info;
    CHECK(vista_rx_consumer_poll(c, 1, &info) == VISTA_SPAN_COMPLETE);
    CHECK(info.copied == samples && info.blocks == blocks && !info.grants && !info.loss_before);
    vista_rx_consumer_destroy(c);
    vista_rx_destroy(q);
}

#ifndef __ANDROID__
enum { ARCHIVE_SAMPLES = 153600, PREFIX = 13, CHUNK = 4093 };
struct expected_grant { unsigned offset; int mcs, rv, bytes; uint32_t crc; };
static const struct expected_grant replay_grants[] = {
    {12121,20,0,18000,0xce825f8b}, {42842,16,2,12000,0x6f97c40a},
    {73562,17,0,12000,0x6dc7c96a}, {104281,20,2,18000,0x61c41913}
};

static void verify_replay(void *context, const vista_rx_span_info *span, const vista_rx_compact_grant *g) {
    unsigned *seen = context;
    CHECK(span->copied == ARCHIVE_SAMPLES && span->first_sample == origin+PREFIX && *seen < 4);
    struct expected_grant expected = replay_grants[(*seen)++];
    unsigned pos = PREFIX + expected.offset, block = pos/CHUNK;
    CHECK(g->first_sample == origin+pos && g->source_block.sequence == seq+block);
    CHECK(g->source_block.first_sample == origin+block*CHUNK && g->source_block.first_tick == tick+block*CHUNK/32);
    CHECK(g->source_block.stream_id == 77 && g->source_block.clock_id == 91);
    CHECK(g->lane == 1 && g->mcs == expected.mcs && g->rv == expected.rv && g->present_rows == 0x3ff);
    CHECK(g->llr_count == 4*expected.bytes && crc32(0, g->labels, expected.bytes) == expected.crc);
    static float soft[VISTA_MAX_LLRS];
    uint8_t tb[VISTA_MAX_PAYLOAD];
    unsigned mask = 0;
    CHECK(vista_llr_expand(g->labels, g->llr_count, g->mcs, g->present_rows, soft, VISTA_MAX_LLRS));
    CHECK(vista_decode_observed_rv(soft, g->llr_count, g->mcs, g->rv, tb, &mask, NULL, NULL) > 0);
    CHECK(mask == (g->mcs == 16 ? 15u : 31u));
}

static void file_replay(const char *path) {
    unsigned total = PREFIX + ARCHIVE_SAMPLES + 5;
    uint8_t *iq = calloc(total, VISTA_RX_SAMPLE_BYTES);
    FILE *in = fopen(path, "rb");
    CHECK(iq && in);
    CHECK(fread(iq+PREFIX*8, 8, ARCHIVE_SAMPLES, in) == ARCHIVE_SAMPLES && fgetc(in) == EOF && !ferror(in));
    fclose(in);
    /* Put the recorded active lane in lane 1 to exercise explicit lane selection. */
    for (unsigned i = PREFIX; i < PREFIX + ARCHIVE_SAMPLES; ++i) {
        memcpy(iq+8*i+4, iq+8*i, 4);
        memset(iq+8*i, 0, 4);
    }
    const vista_rx_span_status expected[] = {VISTA_SPAN_COMPLETE, VISTA_SPAN_LOSS, VISTA_SPAN_TRUNCATED};
    for (unsigned run = 0; run < 3; ++run) {
        unsigned seen = 0;
        vista_rx_handoff *q = vista_rx_create();
        vista_rx_consumer *c = vista_rx_consumer_create(q);
        CHECK(vista_rx_consumer_begin(c, origin+PREFIX, ARCHIVE_SAMPLES, 1, 1, verify_replay, &seen));
        unsigned end = expected[run] == VISTA_SPAN_TRUNCATED ? PREFIX + ARCHIVE_SAMPLES - 1 : total;
        for (unsigned at = 0; at < end; at += CHUNK) {
            unsigned n = end-at < CHUNK ? end-at : CHUNK;
            vista_rx_event e = stamp(at/CHUNK, at, n);
            if (expected[run] == VISTA_SPAN_LOSS && at+n == end) e.source_loss = VISTA_RX_SOURCE_LOSS;
            submit(q, e, iq+8*at);
        }
        vista_rx_span_info info;
        CHECK(vista_rx_consumer_poll(c, 1, &info) == expected[run]);
        CHECK(seen == (run ? 0u : 4u) && info.grants == seen);
        vista_rx_consumer_destroy(c);
        vista_rx_destroy(q);
    }
    free(iq);
    puts("FILE REPLAY: 153600 samples, second pilot, 4 compact grants / 4 verified TBs; late loss and truncation: 0 callbacks.");
}
#endif

int main(int argc, char **argv) {
#ifndef __ANDROID__
    if (argc == 3 && !strcmp(argv[1], "--file-replay-02")) { file_replay(argv[2]); return 0; }
#endif
    (void)argv;
    if (argc != 1) return 2;
    for (size_t i = 0; i < sizeof(generated); ++i) generated[i] = (uint8_t)(i % 251);
    test_exact_extent();
    test_loss(VISTA_RX_SEQUENCE_GAP);
    test_loss(VISTA_RX_SAMPLE_GAP);
    test_loss(VISTA_RX_SOURCE_OVERFLOW);
    test_loss(VISTA_RX_SOURCE_LOSS);
    test_loss(VISTA_RX_CLOCK_DISCONTINUITY);
    test_loss(0);
    test_queue_loss();
    test_maximum_span();
    test_labels();
    puts("PASS: generated non-video data; bounded demap (0 grants), retained tail, loss, truncation, compact labels and erasures.");
    return 0;
}
