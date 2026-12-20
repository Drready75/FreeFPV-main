#include "vista_rx_handoff.h"

#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

struct vista_rx_handoff {
    vista_rx_block blocks[VISTA_RX_BLOCK_SLOTS];
    uint8_t payload[VISTA_RX_POOL_SAMPLES * VISTA_RX_SAMPLE_BYTES];

    /* Ring positions count accepted data and are independent of source
     * coordinates. Total accepted samples fit in uint64_t because all source
     * intervals have representable ends, are nonempty and never overlap. */
    uint64_t written_samples;
    uint64_t epoch_sample, epoch_tick;
    vista_rx_event last_seen;
    uint32_t pending_loss;
    _Atomic uint64_t published_blocks;
    _Atomic uint64_t dropped_blocks;
    _Atomic uint64_t dropped_samples;

    /* The consumer releases descriptor space and sample space independently,
     * both only after it has copied the complete block. */
    _Atomic uint64_t read_blocks;
    _Atomic uint64_t read_samples;
};

vista_rx_handoff *vista_rx_create(void) {
    vista_rx_handoff *q = calloc(1, sizeof(*q));
    if (q) {
        atomic_init(&q->published_blocks, 0);
        atomic_init(&q->dropped_blocks, 0);
        atomic_init(&q->dropped_samples, 0);
        atomic_init(&q->read_blocks, 0);
        atomic_init(&q->read_samples, 0);
    }
    return q;
}

void vista_rx_destroy(vista_rx_handoff *q) {
    free(q);
}

/* Describe the first contiguous part of a possibly wrapping payload. */
static size_t first_part(uint64_t sample_pos, size_t bytes, size_t *offset) {
    *offset = (sample_pos % VISTA_RX_POOL_SAMPLES) * VISTA_RX_SAMPLE_BYTES;
    size_t available = VISTA_RX_POOL_SAMPLES * VISTA_RX_SAMPLE_BYTES - *offset;
    return bytes < available ? bytes : available;
}

/* Compare exact tick deltas in units of 1 / VISTA_RX_RATE_HZ tick. A 64-bit
 * delta times a 32-bit frequency needs up to 96 bits. Widen before multiplying
 * to keep the inclusive one-tick bound exact even near UINT64_MAX. */
static int on_clock_grid(const vista_rx_event *e, uint64_t start_sample, uint64_t start_tick) {
    __uint128_t expected = (__uint128_t)(e->first_sample - start_sample) * e->ticks_per_second;
    __uint128_t observed = (__uint128_t)(e->first_tick - start_tick) * VISTA_RX_RATE_HZ;
    return observed <= expected + VISTA_RX_RATE_HZ && expected <= observed + VISTA_RX_RATE_HZ;
}

vista_rx_result vista_rx_submit(vista_rx_handoff *q, const vista_rx_event *e,
                                const void *payload, size_t bytes) {
    if (!q || !e || !payload || !e->ticks_per_second || !e->sample_count ||
        e->sample_count > VISTA_RX_MAX_BLOCK_SAMPLES ||
        bytes != e->sample_count * VISTA_RX_SAMPLE_BYTES ||
        e->first_sample > UINT64_MAX - e->sample_count ||
        (e->source_loss & ~(VISTA_RX_SOURCE_OVERFLOW | VISTA_RX_SOURCE_LOSS)))
        return VISTA_RX_INVALID;

    const vista_rx_event *last = &q->last_seen;
    uint32_t loss = q->pending_loss | e->source_loss;
    if (last->sample_count) {
        uint64_t expected_sample = last->first_sample + last->sample_count;
        if (e->stream_id != last->stream_id || e->clock_id != last->clock_id ||
            e->ticks_per_second != last->ticks_per_second || e->first_tick < last->first_tick ||
            e->sequence <= last->sequence || e->first_sample < expected_sample ||
            e->source_overflow_count < last->source_overflow_count ||
            e->source_dropped_samples < last->source_dropped_samples)
            return VISTA_RX_INVALID;
        if (e->sequence - last->sequence != 1) loss |= VISTA_RX_SEQUENCE_GAP;
        if (e->first_sample != expected_sample) loss |= VISTA_RX_SAMPLE_GAP;
        if (e->source_overflow_count != last->source_overflow_count) loss |= VISTA_RX_SOURCE_OVERFLOW;
        if (e->source_dropped_samples != last->source_dropped_samples) loss |= VISTA_RX_SOURCE_LOSS;
        if (!on_clock_grid(e, q->epoch_sample, q->epoch_tick) ||
            !on_clock_grid(e, last->first_sample, last->first_tick))
            loss |= VISTA_RX_CLOCK_DISCONTINUITY;
    } else {
        q->epoch_sample = e->first_sample;
        q->epoch_tick = e->first_tick;
    }
    q->last_seen = *e;

    uint64_t head = atomic_load_explicit(&q->published_blocks, memory_order_relaxed);
    uint64_t tail = atomic_load_explicit(&q->read_blocks, memory_order_acquire);
    uint64_t released = atomic_load_explicit(&q->read_samples, memory_order_acquire);
    if (head - tail == VISTA_RX_BLOCK_SLOTS ||
        q->written_samples - released + e->sample_count > VISTA_RX_POOL_SAMPLES) {
        q->pending_loss = loss | VISTA_RX_QUEUE_OVERFLOW;
        /* Dropped intervals are non-overlapping, just like accepted ones. */
        atomic_fetch_add_explicit(&q->dropped_samples, e->sample_count, memory_order_relaxed);
        atomic_fetch_add_explicit(&q->dropped_blocks, 1, memory_order_relaxed);
        return VISTA_RX_FULL;
    }

    size_t offset;
    size_t first = first_part(q->written_samples, bytes, &offset);
    memcpy(q->payload + offset, payload, first);
    if (first < bytes) memcpy(q->payload, (const uint8_t *)payload + first, bytes - first);
    q->blocks[head % VISTA_RX_BLOCK_SLOTS] = (vista_rx_block){*e, loss};
    q->written_samples += e->sample_count;
    q->pending_loss = 0;
    atomic_store_explicit(&q->published_blocks, head + 1, memory_order_release);
    return VISTA_RX_OK;
}

vista_rx_result vista_rx_take(vista_rx_handoff *q, vista_rx_block *block,
                              void *payload, size_t capacity) {
    if (!q || !block || (!payload && capacity)) return VISTA_RX_INVALID;
    uint64_t tail = atomic_load_explicit(&q->read_blocks, memory_order_relaxed);
    uint64_t head = atomic_load_explicit(&q->published_blocks, memory_order_acquire);
    if (tail == head) return head ? VISTA_RX_EMPTY : VISTA_RX_AWAITING_SOURCE;

    *block = q->blocks[tail % VISTA_RX_BLOCK_SLOTS];
    uint32_t count = block->event.sample_count;
    size_t bytes = count * VISTA_RX_SAMPLE_BYTES;
    if (capacity < bytes) return VISTA_RX_TOO_SMALL;
    uint64_t samples = atomic_load_explicit(&q->read_samples, memory_order_relaxed);
    size_t offset;
    size_t first = first_part(samples, bytes, &offset);
    memcpy(payload, q->payload + offset, first);
    if (first < bytes) memcpy((uint8_t *)payload + first, q->payload, bytes - first);
    atomic_store_explicit(&q->read_samples, samples + count, memory_order_release);
    atomic_store_explicit(&q->read_blocks, tail + 1, memory_order_release);
    return VISTA_RX_OK;
}

uint64_t vista_rx_queue_drops(const vista_rx_handoff *q) {
    return atomic_load_explicit(&q->dropped_blocks, memory_order_relaxed);
}

uint64_t vista_rx_queue_dropped_samples(const vista_rx_handoff *q) {
    return atomic_load_explicit(&q->dropped_samples, memory_order_relaxed);
}
