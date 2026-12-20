/* Host tests for the public decoder API. Optional argument: archived 02.iq.
 * Block boundaries and timestamps here are test fixture data. */
#include "vista_rx_decoder.h"

#include <stdio.h>
#include <stdlib.h>
#include <zlib.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #x); exit(1); } } while (0)
enum { GRANT = VISTA_SPAN_MIN_SAMPLES, CHUNK = 4093, ARCHIVE = 153600 };
static const uint64_t origin = UINT64_C(1) << 46;

static vista_rx_event stamp(unsigned sequence, unsigned offset, unsigned count) {
    return (vista_rx_event){.sequence=(UINT64_C(1) << 40) + sequence, .first_sample=origin + offset,
        .first_tick=(UINT64_C(1) << 44) + offset/32, .stream_id=54, .clock_id=71,
        .ticks_per_second=VISTA_RX_RATE_HZ / 32, .sample_count=count,
        .source_overflow_count=9, .source_dropped_samples=401};
}

static void unexpected(void *context, const vista_rx_transport *t) {
    (void)context; (void)t;
    CHECK(0 && "unexpected transport");
}

static void check_span_binding(void) {
    static const uint8_t erased[9600/4]; /* supported MCS 0, no present rows */
    enum { VALID, LANE, STREAM, DIFFERENT_SPAN, STAMP, LOSS, TRUNCATED, GRANT_COUNT, ORDER };
    for (int fault = VALID; fault <= ORDER; ++fault) {
        vista_rx_span_info s = {.first_sample=origin, .samples=2*GRANT, .copied=2*GRANT, .blocks=2,
            .first_block=stamp(0, 0, GRANT), .last_block=stamp(1, GRANT, GRANT), .grants=1};
        s.first_block.source_loss = VISTA_RX_SOURCE_LOSS; /* before this span */
        vista_rx_compact_grant g = {.first_sample=origin, .source_block=s.first_block,
            .lane=1, .mcs=0, .rv=0, .llr_count=9600, .labels=erased};
        vista_rx_decoder *d = vista_rx_decoder_create(origin, 2*GRANT, 1, unexpected, NULL);
        CHECK(d && !vista_rx_decoder_finish(d, VISTA_SPAN_PENDING, &s));
        vista_rx_decoder_on_grant(d, &s, &g);
        ++s.grants;
        g.first_sample += GRANT;
        g.source_block = s.last_block;
        vista_rx_span_status status = VISTA_SPAN_COMPLETE;
        switch (fault) {
        case LANE: g.lane = 0; break;
        case STREAM: ++g.source_block.stream_id; break;
        case DIFFERENT_SPAN: ++s.first_block.first_tick; break;
        case STAMP: ++g.source_block.first_tick; break;
        case LOSS: s.loss_before = VISTA_RX_QUEUE_OVERFLOW; break;
        case TRUNCATED: status = VISTA_SPAN_TRUNCATED; break;
        case ORDER: g.first_sample = origin; g.source_block = s.first_block; break;
        }
        vista_rx_decoder_on_grant(d, &s, &g);
        if (fault == GRANT_COUNT) ++s.grants;
        CHECK(!vista_rx_decoder_records(d, NULL));
        CHECK(vista_rx_decoder_finish(d, status, &s) == (fault == VALID));
        vista_rx_decode_counts counts;
        const vista_rx_records *records = vista_rx_decoder_records(d, &counts);
        if (fault == VALID) {
            CHECK(records && counts.grants == 2 && !counts.verified_transports && !counts.distinct_payloads);
            CHECK(!vista_rx_records_count(records));
        } else CHECK(!records);
        CHECK(!vista_rx_decoder_finish(d, VISTA_SPAN_COMPLETE, &s));
        vista_rx_decoder_destroy(d);
    }
}

typedef struct { unsigned seen; int handoff; } expected_output;

static void verify_transport(void *context, const vista_rx_transport *t) {
    static const unsigned offsets[] = {12121, 42842, 73562, 104281};
    static const uint32_t checksums[] = {0x2ce22b44, 0x5e7677d6, 0x9870c04a, 0x2ce22b44};
    expected_output *out = context;
    unsigned i = out->seen++;
    CHECK(i < 4 && t->lane == 0 && t->stream_id == (out->handoff ? 54u : 0u));
    uint64_t start = out->handoff ? origin : 0;
    CHECK(t->sample == start + offsets[i]);
    CHECK(t->first_identical_sample == start + offsets[i == 3 ? 0 : i]);
    CHECK(t->block_mask == (1u << t->blocks) - 1 && crc32(0, t->payload, (uInt)t->bytes) == checksums[i]);
    if (out->handoff) {
        unsigned index = offsets[i]/CHUNK;
        vista_rx_event e = stamp(index, index*CHUNK, CHUNK);
        const vista_rx_event *b = t->source_block;
        CHECK(b && b->sequence == e.sequence && b->first_sample == e.first_sample && b->first_tick == e.first_tick);
        CHECK(b->stream_id == e.stream_id && b->clock_id == e.clock_id && b->ticks_per_second == e.ticks_per_second);
        CHECK(b->sample_count == e.sample_count && b->source_loss == e.source_loss);
        CHECK(b->source_overflow_count == e.source_overflow_count && b->source_dropped_samples == e.source_dropped_samples);
    } else CHECK(!t->source_block);
}

static void verify_catalog(const vista_rx_decoder *d, uint64_t start) {
    vista_rx_decode_counts counts;
    const vista_rx_records *records = vista_rx_decoder_records(d, &counts);
    CHECK(records && counts.grants == 4 && counts.verified_transports == 4 && counts.distinct_payloads == 3);
    unsigned complete = 0;
    for (unsigned i = 0; i < vista_rx_records_count(records); ++i) {
        const vista_rx_record_info *r = vista_rx_records_at(records, i);
        if (vista_record_size(&r->fragments) <= 0) continue;
        CHECK(r->fragments.sequence == 44774 && r->first.sample == start + 12121 && r->observations == 2);
        ++complete;
    }
    CHECK(complete == 1);
}

static void archive_replay(const char *path) {
    expected_output out = {0};
    vista_rx_decoder *d = vista_rx_decoder_replay_iq(path, 0, 0, 1, verify_transport, &out);
    CHECK(out.seen == 4);
    verify_catalog(d, 0);
    vista_rx_decoder_destroy(d);

    /* The same file feeds a real handoff/consumer in this test. A late
     * terminal error must also discard qualified transports already queued. */
    for (int success = 0; success <= 1; ++success) {
        out = (expected_output){.handoff=1};
        vista_rx_handoff *q = vista_rx_create();
        vista_rx_consumer *c = vista_rx_consumer_create(q);
        d = vista_rx_decoder_create(origin, ARCHIVE, 0, verify_transport, &out);
        CHECK(d && vista_rx_consumer_begin(c, origin, ARCHIVE, 0, 1, vista_rx_decoder_on_grant, d));
        FILE *file = fopen(path, "rb");
        CHECK(file);
        uint8_t raw[CHUNK * VISTA_RX_SAMPLE_BYTES];
        for (unsigned at = 0; at < ARCHIVE; at += CHUNK) {
            unsigned n = ARCHIVE - at < CHUNK ? ARCHIVE - at : CHUNK;
            vista_rx_event e = stamp(at/CHUNK, at, n);
            CHECK(fread(raw, VISTA_RX_SAMPLE_BYTES, n, file) == n);
            CHECK(vista_rx_submit(q, &e, raw, n * VISTA_RX_SAMPLE_BYTES) == VISTA_RX_OK);
        }
        CHECK(fgetc(file) == EOF && !ferror(file));
        fclose(file);
        vista_rx_span_info s;
        vista_rx_span_status status = vista_rx_consumer_poll(c, 1, &s);
        CHECK(status == VISTA_SPAN_COMPLETE && s.grants == 4 && !out.seen && !vista_rx_decoder_records(d, NULL));
        CHECK(vista_rx_decoder_finish(d, success ? status : VISTA_SPAN_ERROR, &s) == success);
        if (success) { CHECK(out.seen == 4); verify_catalog(d, origin); }
        else CHECK(!out.seen && !vista_rx_decoder_records(d, NULL));
        vista_rx_decoder_destroy(d);
        vista_rx_consumer_destroy(c);
        vista_rx_destroy(q);
    }
}

int main(int argc, char **argv) {
    if (argc > 2) return 2;
    check_span_binding();
    if (argc == 2) archive_replay(argv[1]);
    puts("PASS: per-span receiver decoder");
    return 0;
}
