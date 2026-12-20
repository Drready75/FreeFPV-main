/* Host test for the ring-follow producer.  The ring is synthetic memory and
 * the write cursor is advanced by the test, not by a radio. */
#include "vista_rx_producer.h"
#include "vista_rx_handoff.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #expr); abort(); \
} } while (0)

#define RING_SAMPLES 500u
#define BLOCK 64u
#define TPS (VISTA_RX_RATE_HZ / 32u)

/* Deterministic payload: byte j of absolute sample s. */
static uint8_t sample_byte(uint64_t sample, size_t j) {
    return (uint8_t)(sample * 37u + j * 11u + (j >> 3) + (sample >> 8));
}

static void put_samples(uint8_t *ring, size_t ring_bytes, uint64_t first_sample, uint32_t count) {
    size_t cap = ring_bytes / VISTA_RX_SAMPLE_BYTES;
    for (uint32_t i = 0; i < count; i++) {
        uint64_t s = first_sample + i;
        size_t off = (size_t)(s % cap) * VISTA_RX_SAMPLE_BYTES;
        for (size_t j = 0; j < VISTA_RX_SAMPLE_BYTES; j++) ring[off + j] = sample_byte(s, j);
    }
}

static vista_rx_ring_config config_for(uint8_t *ring, volatile uint32_t *cursor) {
    return (vista_rx_ring_config){
        .ring = ring, .write_cursor = cursor, .ring_addr = 0,
        .ring_bytes = RING_SAMPLES * VISTA_RX_SAMPLE_BYTES, .max_block_samples = BLOCK,
        .stream_id = 7, .clock_id = 3, .ticks_per_second = TPS };
}

static void expect_block(vista_rx_handoff *q, uint64_t first_sample, uint32_t expected_loss) {
    vista_rx_block block;
    uint8_t data[BLOCK * VISTA_RX_SAMPLE_BYTES];
    CHECK(vista_rx_take(q, &block, data, sizeof(data)) == VISTA_RX_OK);
    CHECK(block.event.first_sample == first_sample);
    CHECK(block.event.sample_count == BLOCK);
    CHECK(block.loss_before == expected_loss);
    for (size_t i = 0; i < BLOCK; i++)
        for (size_t j = 0; j < VISTA_RX_SAMPLE_BYTES; j++)
            CHECK(data[i * VISTA_RX_SAMPLE_BYTES + j] == sample_byte(first_sample + i, j));
}

static void test_basic_blocks(void) {
    uint8_t ring[RING_SAMPLES * VISTA_RX_SAMPLE_BYTES];
    memset(ring, 0, sizeof(ring));
    volatile uint32_t cursor = 0;
    vista_rx_handoff *q = vista_rx_create();
    CHECK(q);
    vista_rx_ring_config c = config_for(ring, &cursor);
    vista_rx_producer *p = vista_rx_producer_create(q, &c, 1000000u);
    CHECK(p);

    CHECK(vista_rx_producer_poll(p) == 0); /* position reader at cursor */
    put_samples(ring, sizeof(ring), 0, 3 * BLOCK);
    cursor = 3 * BLOCK * VISTA_RX_SAMPLE_BYTES;
    CHECK(vista_rx_producer_poll(p) == 3);

    for (uint64_t i = 0; i < 3; i++) expect_block(q, i * BLOCK, 0);
    vista_rx_block block;
    CHECK(vista_rx_take(q, &block, NULL, 0) == VISTA_RX_EMPTY);
    CHECK(vista_rx_producer_poll(p) == 0);
    CHECK(vista_rx_producer_overflows(p) == 0);
    CHECK(vista_rx_producer_dropped_samples(p) == 0);
    vista_rx_producer_destroy(p);
    vista_rx_destroy(q);
}

static void test_wrap(void) {
    uint8_t ring[RING_SAMPLES * VISTA_RX_SAMPLE_BYTES];
    memset(ring, 0, sizeof(ring));
    volatile uint32_t cursor = 0;
    vista_rx_handoff *q = vista_rx_create();
    CHECK(q);
    vista_rx_ring_config c = config_for(ring, &cursor);
    vista_rx_producer *p = vista_rx_producer_create(q, &c, 2000000u);
    CHECK(p);

    CHECK(vista_rx_producer_poll(p) == 0);

    /* Every write stays below the 3/4 watermark (375 samples). */
    put_samples(ring, sizeof(ring), 0, 5 * BLOCK);
    cursor = 5 * BLOCK * VISTA_RX_SAMPLE_BYTES;
    CHECK(vista_rx_producer_poll(p) == 5);
    for (uint64_t i = 0; i < 5; i++) expect_block(q, i * BLOCK, 0);

    put_samples(ring, sizeof(ring), 5 * BLOCK, 2 * BLOCK);
    cursor = 7 * BLOCK * VISTA_RX_SAMPLE_BYTES;
    CHECK(vista_rx_producer_poll(p) == 2);
    for (uint64_t i = 5; i < 7; i++) expect_block(q, i * BLOCK, 0);

    /* Next block (samples 448..511) crosses the physical end of the ring. */
    put_samples(ring, sizeof(ring), 7 * BLOCK, BLOCK);
    cursor = (uint32_t)(((7 * BLOCK + BLOCK) % RING_SAMPLES) * VISTA_RX_SAMPLE_BYTES);
    CHECK(vista_rx_producer_poll(p) == 1);
    expect_block(q, 7 * BLOCK, 0);
    CHECK(vista_rx_producer_poll(p) == 0);
    CHECK(vista_rx_producer_overflows(p) == 0);
    CHECK(vista_rx_producer_dropped_samples(p) == 0);
    vista_rx_producer_destroy(p);
    vista_rx_destroy(q);
}

static void test_overrun(void) {
    uint8_t ring[RING_SAMPLES * VISTA_RX_SAMPLE_BYTES];
    memset(ring, 0, sizeof(ring));
    volatile uint32_t cursor = 0;
    vista_rx_handoff *q = vista_rx_create();
    CHECK(q);
    vista_rx_ring_config c = config_for(ring, &cursor);
    vista_rx_producer *p = vista_rx_producer_create(q, &c, 3000000u);
    CHECK(p);

    CHECK(vista_rx_producer_poll(p) == 0);
    put_samples(ring, sizeof(ring), 0, 2 * BLOCK);
    cursor = 2 * BLOCK * VISTA_RX_SAMPLE_BYTES;
    CHECK(vista_rx_producer_poll(p) == 2);
    expect_block(q, 0, 0);
    expect_block(q, BLOCK, 0);

    /* Writer jumps 400 samples ahead; 400 > 3/4 ring (375), so 25 samples are
     * lost and the next block starts at sample 128 + 25 = 153. */
    put_samples(ring, sizeof(ring), 2 * BLOCK, 400);
    cursor = (uint32_t)(((2 * BLOCK + 400) % RING_SAMPLES) * VISTA_RX_SAMPLE_BYTES);
    CHECK(vista_rx_producer_overflows(p) == 0); /* before the poll */
    CHECK(vista_rx_producer_poll(p) == 5);     /* 375 samples left -> 5 blocks */
    CHECK(vista_rx_producer_overflows(p) == 1);
    CHECK(vista_rx_producer_dropped_samples(p) == 25);

    expect_block(q, 2 * BLOCK + 25,
                 VISTA_RX_SOURCE_OVERFLOW | VISTA_RX_SOURCE_LOSS | VISTA_RX_SAMPLE_GAP);
    for (uint64_t i = 1; i < 5; i++) expect_block(q, 2 * BLOCK + 25 + i * BLOCK, 0);
    CHECK(vista_rx_producer_poll(p) == 0);
    vista_rx_producer_destroy(p);
    vista_rx_destroy(q);
}

static void test_queue_full(void) {
    uint8_t ring[RING_SAMPLES * VISTA_RX_SAMPLE_BYTES];
    memset(ring, 0, sizeof(ring));
    volatile uint32_t cursor = 0;
    vista_rx_handoff *q = vista_rx_create();
    CHECK(q);
    vista_rx_ring_config c = config_for(ring, &cursor);
    vista_rx_producer *p = vista_rx_producer_create(q, &c, 4000000u);
    CHECK(p);
    CHECK(vista_rx_producer_poll(p) == 0);

    /* Never consume: the 1025th offered block must be dropped as FULL. */
    uint64_t written = 0;
    for (unsigned i = 0; i < VISTA_RX_BLOCK_SLOTS + 1; i++) {
        put_samples(ring, sizeof(ring), written, BLOCK);
        written += BLOCK;
        cursor = (uint32_t)((written % RING_SAMPLES) * VISTA_RX_SAMPLE_BYTES);
        CHECK(vista_rx_producer_poll(p) == 1);
    }
    CHECK(vista_rx_queue_drops(q) == 1);
    CHECK(vista_rx_queue_dropped_samples(q) == BLOCK);

    /* The first queued block is intact and correct. */
    expect_block(q, 0, 0);
    vista_rx_producer_destroy(p);
    vista_rx_destroy(q);
}

static void test_source_loss_note(void) {
    uint8_t ring[RING_SAMPLES * VISTA_RX_SAMPLE_BYTES];
    memset(ring, 0, sizeof(ring));
    volatile uint32_t cursor = 0;
    vista_rx_handoff *q = vista_rx_create();
    CHECK(q);
    vista_rx_ring_config c = config_for(ring, &cursor);
    vista_rx_producer *p = vista_rx_producer_create(q, &c, 5000000u);
    CHECK(p);
    CHECK(vista_rx_producer_poll(p) == 0);

    /* Hardware-adapter style note: counters advance before the next block. */
    vista_rx_producer_note_source_loss(p, 5, 100);
    put_samples(ring, sizeof(ring), 0, BLOCK);
    cursor = BLOCK * VISTA_RX_SAMPLE_BYTES;
    CHECK(vista_rx_producer_poll(p) == 1);

    vista_rx_block block;
    uint8_t data[BLOCK * VISTA_RX_SAMPLE_BYTES];
    CHECK(vista_rx_take(q, &block, data, sizeof(data)) == VISTA_RX_OK);
    CHECK(block.event.source_overflow_count == 5);
    CHECK(block.event.source_dropped_samples == 100);
    CHECK(block.event.source_loss == (VISTA_RX_SOURCE_OVERFLOW | VISTA_RX_SOURCE_LOSS));
    CHECK(block.event.first_sample == 0);
    vista_rx_producer_destroy(p);
    vista_rx_destroy(q);
}

int main(void) {
    test_basic_blocks();
    test_wrap();
    test_overrun();
    test_queue_full();
    test_source_loss_note();
    puts("PASS: ring-follow blocks, wrap, overrun accounting, FULL drops and source-loss note.");
    return 0;
}
