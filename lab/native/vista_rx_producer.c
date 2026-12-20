#include "vista_rx_producer.h"

#include <stdlib.h>
#include <string.h>

struct vista_rx_producer {
    vista_rx_handoff *queue;
    const uint8_t *ring;
    volatile uint32_t *write_cursor;
    uint32_t ring_addr;
    size_t ring_bytes;
    uint32_t max_block_samples;
    uint32_t stream_id, clock_id, ticks_per_second;

    uint8_t *block; /* one maximum-size block; caller-reusable scratch */

    uint64_t start_tick;
    uint64_t epoch_sample, epoch_tick;
    int started, epoch_set;
    uint64_t next_sample;   /* absolute sample index of the next unread sample */
    uint64_t next_sequence;
    size_t read_off;        /* byte offset in the ring of the next unread sample */
    uint32_t pending_loss;
    uint64_t overflow_count, dropped_samples;
};

vista_rx_producer *vista_rx_producer_create(vista_rx_handoff *queue,
                                            const vista_rx_ring_config *c,
                                            uint64_t start_tick) {
    if (!queue || !c || !c->ring || !c->write_cursor || !c->ring_bytes ||
        !c->max_block_samples || c->max_block_samples > VISTA_RX_MAX_BLOCK_SAMPLES ||
        !c->ticks_per_second)
        return NULL;
    if (c->ring_bytes % VISTA_RX_SAMPLE_BYTES ||
        c->ring_bytes < (size_t)c->max_block_samples * VISTA_RX_SAMPLE_BYTES)
        return NULL;

    vista_rx_producer *p = calloc(1, sizeof(*p));
    if (!p) return NULL;
    p->block = malloc((size_t)c->max_block_samples * VISTA_RX_SAMPLE_BYTES);
    if (!p->block) {
        free(p);
        return NULL;
    }
    p->queue = queue;
    p->ring = c->ring;
    p->write_cursor = c->write_cursor;
    p->ring_addr = c->ring_addr;
    p->ring_bytes = c->ring_bytes;
    p->max_block_samples = c->max_block_samples;
    p->stream_id = c->stream_id;
    p->clock_id = c->clock_id;
    p->ticks_per_second = c->ticks_per_second;
    p->start_tick = start_tick;
    return p;
}

void vista_rx_producer_destroy(vista_rx_producer *p) {
    if (!p) return;
    free(p->block);
    free(p);
}

/* Source tick on the fixed sample grid, floor-divided so the handoff's
 * inclusive one-tick tolerance always holds.  Epoch is the first block. */
static uint64_t tick_at(const vista_rx_producer *p, uint64_t sample) {
    __uint128_t delta = (__uint128_t)(sample - p->epoch_sample) * p->ticks_per_second;
    return p->epoch_tick + (uint64_t)(delta / VISTA_RX_RATE_HZ);
}

int vista_rx_producer_poll(vista_rx_producer *p) {
    if (!p) return -1;

    uint32_t wr = *p->write_cursor;
    uint64_t end = (uint64_t)p->ring_addr + p->ring_bytes;
    if ((uint64_t)wr < p->ring_addr || (uint64_t)wr > end) return -2;
    size_t wr_off = (size_t)((uint64_t)wr - p->ring_addr);
    wr_off -= wr_off % VISTA_RX_SAMPLE_BYTES;
    if (wr_off == p->ring_bytes) wr_off = 0;

    if (!p->started) {
        p->read_off = wr_off;
        p->started = 1;
        return 0;
    }

    size_t avail = (wr_off + p->ring_bytes - p->read_off) % p->ring_bytes;
    const size_t block_bytes = (size_t)p->max_block_samples * VISTA_RX_SAMPLE_BYTES;
    const size_t max_lag = (p->ring_bytes / 4u) * 3u;

    /* The writer got more than three quarters of the ring ahead of us: we
     * were lapped.  Skip to the watermark and count every skipped sample. */
    if (avail > max_lag) {
        size_t skip = avail - max_lag;
        skip -= skip % VISTA_RX_SAMPLE_BYTES;
        p->read_off = (p->read_off + skip) % p->ring_bytes;
        uint64_t lost = skip / VISTA_RX_SAMPLE_BYTES;
        p->next_sample += lost;
        p->dropped_samples += lost;
        p->overflow_count += 1;
        p->pending_loss |= VISTA_RX_SOURCE_OVERFLOW | VISTA_RX_SOURCE_LOSS;
        avail -= skip;
    }

    int offered = 0;
    while (avail >= block_bytes) {
        if (!p->epoch_set) {
            p->epoch_sample = p->next_sample;
            p->epoch_tick = p->start_tick;
            p->epoch_set = 1;
        }

        size_t first = p->ring_bytes - p->read_off;
        if (first > block_bytes) first = block_bytes;
        memcpy(p->block, p->ring + p->read_off, first);
        if (first < block_bytes) memcpy(p->block + first, p->ring, block_bytes - first);

        vista_rx_event e;
        memset(&e, 0, sizeof(e));
        e.sequence = p->next_sequence;
        e.first_sample = p->next_sample;
        e.first_tick = tick_at(p, p->next_sample);
        e.stream_id = p->stream_id;
        e.clock_id = p->clock_id;
        e.ticks_per_second = p->ticks_per_second;
        e.sample_count = p->max_block_samples;
        e.source_loss = p->pending_loss;
        e.source_overflow_count = p->overflow_count;
        e.source_dropped_samples = p->dropped_samples;

        vista_rx_result r = vista_rx_submit(p->queue, &e, p->block, block_bytes);
        if (r == VISTA_RX_INVALID) return -3;

        p->next_sequence += 1;
        p->next_sample += p->max_block_samples;
        p->read_off = (p->read_off + block_bytes) % p->ring_bytes;
        p->pending_loss = 0;
        offered += 1;
        avail -= block_bytes;
    }
    return offered;
}

uint64_t vista_rx_producer_overflows(const vista_rx_producer *p) {
    return p ? p->overflow_count : 0;
}

uint64_t vista_rx_producer_dropped_samples(const vista_rx_producer *p) {
    return p ? p->dropped_samples : 0;
}

void vista_rx_producer_note_source_loss(vista_rx_producer *p, uint64_t overflow_count,
                                        uint64_t dropped_samples) {
    if (!p) return;
    if (overflow_count > p->overflow_count) {
        p->overflow_count = overflow_count;
        p->pending_loss |= VISTA_RX_SOURCE_OVERFLOW;
    }
    if (dropped_samples > p->dropped_samples) {
        p->dropped_samples = dropped_samples;
        p->pending_loss |= VISTA_RX_SOURCE_LOSS;
    }
}
