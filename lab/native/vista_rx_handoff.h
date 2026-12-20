#ifndef VISTA_RX_HANDOFF_H
#define VISTA_RX_HANDOFF_H

#include <stddef.h>
#include <stdint.h>

/* In-process S2 RX handoff: one producer and one consumer, one source epoch.
 * Payload: two interleaved lanes of little-endian int16 I/Q per sample time.
 * At full rate the payload pool holds 32 ms (32 one-ms grants, versus seven
 * grants minimum for the reference frame). Smaller callbacks can hit the
 * descriptor limit first. No frame boundary or retransmission time is assumed. */
enum {
    VISTA_RX_RATE_HZ = 30720000,
    VISTA_RX_SAMPLE_BYTES = 8,
    VISTA_RX_MAX_BLOCK_SAMPLES = VISTA_RX_RATE_HZ / 1000,
    VISTA_RX_POOL_SAMPLES = 32 * VISTA_RX_MAX_BLOCK_SAMPLES,
    VISTA_RX_BLOCK_SLOTS = 1024
};

enum vista_rx_loss {
    VISTA_RX_SOURCE_OVERFLOW = 1u << 0,
    VISTA_RX_SOURCE_LOSS     = 1u << 1,
    VISTA_RX_SEQUENCE_GAP    = 1u << 2,
    VISTA_RX_SAMPLE_GAP      = 1u << 3,
    VISTA_RX_QUEUE_OVERFLOW  = 1u << 4,
    VISTA_RX_CLOCK_DISCONTINUITY = 1u << 5
};

/* All fields come from the source. sequence counts blocks and first_sample
 * counts sample times. first_tick timestamps that first sample on the source's
 * monotonic clock (clock_id, ticks_per_second). The epoch assumes a fixed
 * VISTA_RX_RATE_HZ sample grid and a fixed tick rate. From both the first and
 * the preceding valid event, elapsed ticks must agree with elapsed sample
 * indices * ticks_per_second / VISTA_RX_RATE_HZ to within one tick inclusive.
 * Repeated coarse ticks are possible. Off-grid monotonic stamps are preserved
 * and flagged CLOCK_DISCONTINUITY; they do not reset the epoch origin.
 *
 * source_overflow_count counts hardware overflow incidents; source_dropped_samples
 * counts sample times lost at the source. Both are cumulative through the start
 * of this block. The first event supplies the baseline (possibly nonzero).
 * Each increase sets SOURCE_OVERFLOW or SOURCE_LOSS respectively in loss_before.
 * Counters must not decrease or wrap. source_loss may also explicitly report
 * either SOURCE_* flag before this block. These are source observations, not
 * estimates from queue drops, sample gaps, or verification against hardware. */
typedef struct {
    uint64_t sequence, first_sample, first_tick;
    uint32_t stream_id, clock_id, ticks_per_second;
    uint32_t sample_count, source_loss;
    uint64_t source_overflow_count, source_dropped_samples;
} vista_rx_event;

typedef struct {
    vista_rx_event event;
    uint32_t loss_before;  /* source and handoff flags since last queued block */
} vista_rx_block;

typedef enum {
    VISTA_RX_OK,
    VISTA_RX_AWAITING_SOURCE,  /* no valid block has ever been published */
    VISTA_RX_EMPTY,            /* previously active queue is drained */
    VISTA_RX_FULL,             /* incoming block dropped, do not retry */
    VISTA_RX_TOO_SMALL,        /* block metadata returned, payload still queued */
    VISTA_RX_INVALID           /* argument, length, epoch or ordering violation */
} vista_rx_result;

typedef struct vista_rx_handoff vista_rx_handoff;

#ifdef __cplusplus
extern "C" {
#endif

/* Allocates all queue storage; returns NULL on failure. Destroy after both
 * sides have stopped. Open a fresh queue on a stream/clock change or reset. */
vista_rx_handoff *vista_rx_create(void);
void vista_rx_destroy(vista_rx_handoff *queue);

/* Called by the producer only. The first valid event establishes the epoch.
 * Requires exactly sample_count * VISTA_RX_SAMPLE_BYTES bytes. Copies the
 * block or drops it whole; never waits for space. Invalid input has no effect. */
vista_rx_result vista_rx_submit(vista_rx_handoff *queue, const vista_rx_event *event,
                                const void *payload, size_t bytes);

/* Called by the consumer only. Copies one FIFO block to caller-owned storage
 * before releasing space; decode can proceed there without holding a slot.
 * The two outputs must not overlap. NULL payload with zero capacity is a
 * non-consuming size probe. */
vista_rx_result vista_rx_take(vista_rx_handoff *queue, vista_rx_block *block,
                              void *payload, size_t capacity);

/* Independent totals for whole blocks and sample times dropped due to a full
 * queue. Each is observable after submit returns FULL, even if no next block
 * arrives. Neither includes hardware losses or invalid submissions. */
uint64_t vista_rx_queue_drops(const vista_rx_handoff *queue);
uint64_t vista_rx_queue_dropped_samples(const vista_rx_handoff *queue);

#ifdef __cplusplus
}
#endif

#endif
