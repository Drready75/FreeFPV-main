/* In-memory test source only. The stamps below are fixtures, not captures. */
#include "vista_rx_handoff.h"

#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #expr); abort(); \
} } while (0)

static vista_rx_event fixture(uint64_t seq, uint64_t sample, uint32_t count) {
    return (vista_rx_event){
        .sequence = (UINT64_C(1) << 35) + seq, .first_sample = (UINT64_C(1) << 45) + sample,
        .first_tick = (UINT64_C(1) << 50) + sample / 32, .stream_id = 77,
        .clock_id = 12, .ticks_per_second = VISTA_RX_RATE_HZ / 32, .sample_count = count
    };
}

static size_t extent(vista_rx_event e) { return e.sample_count * VISTA_RX_SAMPLE_BYTES; }

static uint8_t payload_byte(vista_rx_event e, size_t offset) {
    return (uint8_t)(e.sequence * 53 + offset + offset / 251);
}

static vista_rx_result submit(vista_rx_handoff *q, vista_rx_event e, uint8_t *data) {
    size_t bytes = extent(e);
    for (size_t i = 0; i < bytes; i++) data[i] = payload_byte(e, i);
    return vista_rx_submit(q, &e, data, bytes);
}

static void verify(vista_rx_block block, vista_rx_event e, const uint8_t *data, uint32_t loss) {
    CHECK(block.event.sequence == e.sequence && block.event.first_sample == e.first_sample);
    CHECK(block.event.stream_id == e.stream_id && block.event.clock_id == e.clock_id);
    CHECK(block.event.first_tick == e.first_tick && block.event.ticks_per_second == e.ticks_per_second);
    CHECK(block.event.sample_count == e.sample_count && block.event.source_loss == e.source_loss);
    CHECK(block.event.source_overflow_count == e.source_overflow_count);
    CHECK(block.event.source_dropped_samples == e.source_dropped_samples);
    CHECK(block.loss_before == loss);
    for (size_t i = 0; i < extent(e); i++) CHECK(data[i] == payload_byte(e, i));
}

static void take(vista_rx_handoff *q, vista_rx_event e, uint8_t *data, uint32_t loss) {
    vista_rx_block block;
    CHECK(vista_rx_take(q, &block, data, extent(e)) == VISTA_RX_OK);
    verify(block, e, data, loss);
}

static void test_contract(void) {
    vista_rx_handoff *q = vista_rx_create();
    CHECK(q);
    uint8_t data[2 * VISTA_RX_SAMPLE_BYTES];
    vista_rx_block block;
    vista_rx_event first = fixture(7, 81, 2);
    first.source_loss = VISTA_RX_SOURCE_LOSS;
    CHECK(vista_rx_take(q, &block, data, sizeof(data)) == VISTA_RX_AWAITING_SOURCE);
    puts("No producer: AWAITING_SOURCE; no block delivered.");

    vista_rx_event invalid[] = {first, first, first, first, first};
    invalid[0].sample_count = 0;
    invalid[1].sample_count = VISTA_RX_MAX_BLOCK_SAMPLES + 1;
    invalid[2].source_loss = VISTA_RX_QUEUE_OVERFLOW;
    invalid[3].first_sample = UINT64_MAX;
    invalid[4].ticks_per_second = 0;
    for (size_t i = 0; i < sizeof(invalid) / sizeof(*invalid); i++)
        CHECK(vista_rx_submit(q, &invalid[i], data, extent(invalid[i])) == VISTA_RX_INVALID);
    CHECK(vista_rx_submit(q, &first, data, sizeof(data)-1) == VISTA_RX_INVALID);
    CHECK(vista_rx_submit(q, &first, NULL, sizeof(data)) == VISTA_RX_INVALID);
    CHECK(vista_rx_take(q, &block, NULL, 0) == VISTA_RX_AWAITING_SOURCE);

    CHECK(submit(q, first, data) == VISTA_RX_OK);
    memset(data, 0, sizeof(data));  /* caller may immediately reuse input */
    CHECK(vista_rx_take(q, &block, NULL, 0) == VISTA_RX_TOO_SMALL);
    CHECK(block.event.sample_count == first.sample_count);
    CHECK(vista_rx_take(q, &block, data, sizeof(data)-1) == VISTA_RX_TOO_SMALL);
    take(q, first, data, VISTA_RX_SOURCE_LOSS);
    CHECK(vista_rx_take(q, &block, NULL, 0) == VISTA_RX_EMPTY);

    vista_rx_event next = fixture(8, 83, 2);
    vista_rx_event stale[] = {next, next, next, next, next, next};
    stale[0].first_sample--;
    stale[1].sequence--;
    stale[2].first_tick = first.first_tick - 1;
    stale[3].clock_id++;
    stale[4].ticks_per_second++;
    stale[5].stream_id++;
    for (size_t i = 0; i < sizeof(stale) / sizeof(*stale); i++)
        CHECK(submit(q, stale[i], data) == VISTA_RX_INVALID);
    CHECK(submit(q, next, data) == VISTA_RX_OK);
    take(q, next, data, 0);

    next = fixture(10, 85, 1);
    CHECK(submit(q, next, data) == VISTA_RX_OK);
    take(q, next, data, VISTA_RX_SEQUENCE_GAP);
    next = fixture(11, 91, 1);
    CHECK(submit(q, next, data) == VISTA_RX_OK);
    take(q, next, data, VISTA_RX_SAMPLE_GAP);
    next.sequence = UINT64_MAX;
    next.first_sample = UINT64_MAX - 1;
    next.first_tick = UINT64_MAX;
    CHECK(submit(q, next, data) == VISTA_RX_OK);
    take(q, next, data, VISTA_RX_SEQUENCE_GAP | VISTA_RX_SAMPLE_GAP | VISTA_RX_CLOCK_DISCONTINUITY);
    CHECK(submit(q, first, data) == VISTA_RX_INVALID);
    CHECK(vista_rx_queue_drops(q) == 0);
    CHECK(vista_rx_queue_dropped_samples(q) == 0);
    vista_rx_destroy(q);
}

static void test_clock_grid(void) {
    /* Consecutive samples and sequence numbers throughout. One tick per four
     * samples; the two arbitrary clock origins can be close to UINT64_MAX. */
    const struct { uint32_t sample, tick, loss; } stamps[] = {
        {0, 0, 0}, {1, 1, 0},
        {2, 2, VISTA_RX_CLOCK_DISCONTINUITY},   /* 1.5 ticks ahead of origin */
        {4, 2, 0}, {8, 2, 0}, {12, 2, 0},      /* inclusive +/- one tick */
        {16, 5, VISTA_RX_CLOCK_DISCONTINUITY},  /* on epoch grid, jumped from previous */
        {20, 6, 0},
        {24, 8, VISTA_RX_CLOCK_DISCONTINUITY},  /* gradual drift from origin */
        {28, 9, VISTA_RX_CLOCK_DISCONTINUITY},  /* no silent rebase */
        {32, 9, 0}
    };
    vista_rx_handoff *q = vista_rx_create();
    CHECK(q);
    uint8_t data[4 * VISTA_RX_SAMPLE_BYTES];
    size_t n = sizeof(stamps) / sizeof(*stamps);
    for (size_t i = 0; i < n; i++) {
        unsigned count = i+1 < n ? stamps[i+1].sample - stamps[i].sample : 1;
        vista_rx_event e = fixture(i, 0, count);
        e.first_sample = UINT64_MAX - 64 + stamps[i].sample;
        e.first_tick = UINT64_MAX - 9 + stamps[i].tick;
        e.ticks_per_second = VISTA_RX_RATE_HZ / 4;
        CHECK(submit(q, e, data) == VISTA_RX_OK);
        take(q, e, data, stamps[i].loss);
    }
    vista_rx_destroy(q);
}

static void test_large_clock_deltas(void) {
    vista_rx_handoff *q = vista_rx_create();
    CHECK(q);
    uint8_t data[VISTA_RX_SAMPLE_BYTES];
    vista_rx_event e = {.sample_count = 1, .ticks_per_second = UINT32_MAX};
    CHECK(submit(q, e, data) == VISTA_RX_OK);
    take(q, e, data, 0);
    /* 2^32 + 1 seconds: both scaled deltas exceed 64 bits, but match exactly. */
    uint64_t seconds = (UINT64_C(1) << 32) + 1;
    e.sequence++;
    e.first_sample = seconds * VISTA_RX_RATE_HZ;
    e.first_tick = UINT64_MAX;  /* seconds * UINT32_MAX */
    CHECK(submit(q, e, data) == VISTA_RX_OK);
    take(q, e, data, VISTA_RX_SAMPLE_GAP);
    e.sequence++;
    e.first_sample++;  /* expected tick beyond UINT64_MAX, stamp stuck at MAX */
    CHECK(submit(q, e, data) == VISTA_RX_OK);
    take(q, e, data, VISTA_RX_CLOCK_DISCONTINUITY);
    vista_rx_destroy(q);
}

static void test_source_counters(void) {
    vista_rx_handoff *q = vista_rx_create();
    CHECK(q);
    uint8_t data[VISTA_RX_SAMPLE_BYTES];
    uint64_t base = UINT64_C(1) << 50;
    const struct { uint64_t overflows, samples; uint32_t loss; } counters[] = {
        {base, base, 0}, {base, base, 0},
        {base+1, base, VISTA_RX_SOURCE_OVERFLOW},
        {base+1, UINT64_MAX-1, VISTA_RX_SOURCE_LOSS},
        {UINT64_MAX, UINT64_MAX, VISTA_RX_SOURCE_OVERFLOW | VISTA_RX_SOURCE_LOSS},
        {UINT64_MAX, UINT64_MAX, 0}
    };
    size_t n = sizeof(counters) / sizeof(*counters);
    for (size_t i = 0; i < n; i++) {
        vista_rx_event e = fixture(i, i, 1);
        e.source_overflow_count = counters[i].overflows;
        e.source_dropped_samples = counters[i].samples;
        CHECK(submit(q, e, data) == VISTA_RX_OK);
        take(q, e, data, counters[i].loss);
    }
    vista_rx_event e = fixture(n, n, 1);
    e.source_overflow_count = UINT64_MAX;
    CHECK(submit(q, e, data) == VISTA_RX_INVALID); /* dropped samples reset */
    e.source_overflow_count = UINT64_MAX-1;
    e.source_dropped_samples = UINT64_MAX;
    CHECK(submit(q, e, data) == VISTA_RX_INVALID); /* overflow count decreased */
    e.source_overflow_count = UINT64_MAX;
    CHECK(submit(q, e, data) == VISTA_RX_OK);
    take(q, e, data, 0);
    CHECK(vista_rx_queue_dropped_samples(q) == 0);
    vista_rx_destroy(q);
}

static void test_payload_limit(void) {
    vista_rx_handoff *q = vista_rx_create();
    const uint32_t max = VISTA_RX_MAX_BLOCK_SAMPLES;
    uint8_t *data = malloc(max * VISTA_RX_SAMPLE_BYTES);
    CHECK(q && data);
    /* Leave one sample free. The next full-size block cannot fit in part. */
    const unsigned grants = VISTA_RX_POOL_SAMPLES / max;
    vista_rx_event first = fixture(0, 0, max - 1);
    CHECK(submit(q, first, data) == VISTA_RX_OK);
    for (unsigned i = 1; i < grants; i++)
        CHECK(submit(q, fixture(i, i * max - 1, max), data) == VISTA_RX_OK);
    vista_rx_event lost = fixture(grants + 1, grants * max + 5, max);
    lost.source_overflow_count = 1;
    lost.source_dropped_samples = 6;
    lost.first_tick += 2;
    CHECK(submit(q, lost, data) == VISTA_RX_FULL);
    CHECK(vista_rx_queue_drops(q) == 1); /* loss visible without a following block */
    CHECK(submit(q, lost, data) == VISTA_RX_INVALID);
    CHECK(vista_rx_queue_dropped_samples(q) == max);

    take(q, first, data, 0);
    vista_rx_event wrap = fixture(grants + 2, (grants + 1) * max + 5, max);
    wrap.source_overflow_count = lost.source_overflow_count;
    wrap.source_dropped_samples = lost.source_dropped_samples;
    wrap.first_tick++;  /* on grid; carry clock and source loss from dropped block */
    CHECK(submit(q, wrap, data) == VISTA_RX_OK); /* split across physical pool end */
    for (unsigned i = 1; i < grants; i++) take(q, fixture(i, i * max - 1, max), data, 0);
    take(q, wrap, data, VISTA_RX_SEQUENCE_GAP | VISTA_RX_SAMPLE_GAP |
                        VISTA_RX_SOURCE_OVERFLOW | VISTA_RX_SOURCE_LOSS |
                        VISTA_RX_QUEUE_OVERFLOW | VISTA_RX_CLOCK_DISCONTINUITY);
    vista_rx_event last = fixture(grants + 3, (grants + 2) * max + 5, 9);
    last.source_overflow_count = wrap.source_overflow_count;
    last.source_dropped_samples = wrap.source_dropped_samples;
    CHECK(submit(q, last, data) == VISTA_RX_OK);
    take(q, last, data, 0);
    CHECK(vista_rx_queue_drops(q) == 1);
    vista_rx_destroy(q);
    free(data);
}

static void test_trailing_drop_total(void) {
    vista_rx_handoff *q = vista_rx_create();
    const uint32_t max = VISTA_RX_MAX_BLOCK_SAMPLES;
    uint8_t *data = calloc(max, VISTA_RX_SAMPLE_BYTES);
    CHECK(q && data);
    uint64_t seq = 0, sample = 0;
    while (sample < VISTA_RX_POOL_SAMPLES) {
        vista_rx_event e = fixture(seq++, sample, max);
        CHECK(vista_rx_submit(q, &e, data, extent(e)) == VISTA_RX_OK);
        sample += max;
    }
    /* No subsequent successful publication. Include different block sizes and
     * cross the 32-bit sample count without allocating or storing dropped IQ. */
    uint64_t dropped = 0;
    while (dropped <= UINT32_MAX) {
        vista_rx_event e = fixture(seq, sample + dropped, max - (seq % 2));
        CHECK(vista_rx_submit(q, &e, data, extent(e)) == VISTA_RX_FULL);
        dropped += e.sample_count;
        seq++;
    }
    CHECK(vista_rx_queue_dropped_samples(q) == dropped);
    CHECK(vista_rx_queue_drops(q) == seq - VISTA_RX_POOL_SAMPLES / max);
    vista_rx_destroy(q);
    free(data);
}

/* Hold the consumer until the source has overrun the descriptor ring, then
 * let both run. No ordering, sleep duration or scheduler speed is assumed. */
enum { STALLED = VISTA_RX_BLOCK_SLOTS + 8, OFFERS = 12 * VISTA_RX_BLOCK_SLOTS };
struct threaded_source {
    vista_rx_handoff *q;
    atomic_int primed, resume, done;
};

static void *produce(void *arg) {
    struct threaded_source *s = arg;
    uint8_t data[4 * VISTA_RX_SAMPLE_BYTES];
    for (unsigned i = 0; i < OFFERS; i++) {
        if (i == STALLED) {
            atomic_store(&s->primed, 1);
            while (!atomic_load(&s->resume)) sched_yield();
        }
        vista_rx_result r = submit(s->q, fixture(i, 4*i, 4), data);
        CHECK(r == VISTA_RX_OK || r == VISTA_RX_FULL);
    }
    atomic_store(&s->done, 1);
    return NULL;
}

static void test_consumer_lag(void) {
    struct threaded_source s = {.q = vista_rx_create()};
    CHECK(s.q);
    pthread_t thread;
    CHECK(pthread_create(&thread, NULL, produce, &s) == 0);
    while (!atomic_load(&s.primed)) sched_yield();
    CHECK(vista_rx_queue_drops(s.q) == STALLED - VISTA_RX_BLOCK_SLOTS);

    uint8_t data[4 * VISTA_RX_SAMPLE_BYTES];
    take(s.q, fixture(0, 0, 4), data, 0);
    atomic_store(&s.resume, 1);
    uint64_t prev = 0, taken = 1;
    for (;;) {
        int done = atomic_load(&s.done);
        vista_rx_block block;
        vista_rx_result r = vista_rx_take(s.q, &block, data, sizeof(data));
        if (r == VISTA_RX_EMPTY) {
            if (done) break;
            sched_yield();
            continue;
        }
        CHECK(r == VISTA_RX_OK);
        uint64_t i = block.event.sequence - fixture(0, 0, 4).sequence;
        CHECK(i > prev && i < OFFERS);
        verify(block, fixture(i, 4*i, 4), data, i == prev+1 ? 0 : VISTA_RX_QUEUE_OVERFLOW);
        prev = i;
        taken++;
    }
    CHECK(pthread_join(thread, NULL) == 0);
    CHECK(taken > VISTA_RX_BLOCK_SLOTS && taken + vista_rx_queue_drops(s.q) == OFFERS);
    CHECK(vista_rx_queue_dropped_samples(s.q) == 4 * (OFFERS - taken));
    vista_rx_destroy(s.q);
}

int main(void) {
    test_contract();
    test_clock_grid();
    test_large_clock_deltas();
    test_source_counters();
    test_payload_limit();
    test_trailing_drop_total();
    test_consumer_lag();
    puts("PASS: epoch clock grid, source and queue loss counts, holes, wrap and concurrent handoff.");
    return 0;
}
