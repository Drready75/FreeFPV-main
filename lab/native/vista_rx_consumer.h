#ifndef VISTA_RX_CONSUMER_H
#define VISTA_RX_CONSUMER_H

#include "vista_rx_handoff.h"

/* One upper-offset (+8 MHz) lane of S2 at VISTA_RX_RATE_HZ. Sample indices
 * are source sample times, not lane words, ticks or output record ordinals. */
enum { VISTA_SPAN_MIN_SAMPLES = 30720, VISTA_SPAN_MAX_SAMPLES = VISTA_RX_POOL_SAMPLES };

typedef struct {
    uint64_t first_sample;                 /* requested inclusive start, actual when copied > 0 */
    uint32_t samples, copied, blocks, grants;
    uint32_t loss_before;                  /* handoff flags at a rejected boundary */
    vista_rx_event first_block, last_block; /* original stamps; valid when copied > 0 */
} vista_rx_span_info;

typedef struct {
    uint64_t first_sample;  /* absolute grant CP start, inside source_block */
    vista_rx_event source_block;  /* first_tick timestamps the block start */
    int lane, mcs, rv;
    unsigned present_rows;
    int llr_count;
    /* llr_count/4 bytes, borrowed until callback returns. Descrambled row,
     * tone, LTE bit order; low pair first (bit 1 negative, bit 0 strong).
     * Absent rows are erasures, regardless of the weak-positive label 00. */
    const uint8_t *labels;
} vista_rx_compact_grant;

/* Called synchronously on the consumer thread, once per supported compact
 * grant in sample order. The entire requested source span is verified first.
 * A later demapper/allocation error can stop further callbacks. Do not
 * reenter or destroy this consumer from its callback. */
typedef void (*vista_rx_on_grant)(void *context, const vista_rx_span_info *span,
                                  const vista_rx_compact_grant *grant);

typedef enum {
    VISTA_SPAN_PENDING,       /* empty for now; poll the same request later */
    VISTA_SPAN_COMPLETE,      /* demapper ran; zero supported grants is valid */
    VISTA_SPAN_LOSS,          /* missing sample or in-span handoff loss boundary */
    VISTA_SPAN_TRUNCATED,     /* producer stopped before the exclusive end */
    VISTA_SPAN_ERROR          /* invalid call, allocation or demapper failure */
} vista_rx_span_status;

typedef struct vista_rx_consumer vista_rx_consumer;

#ifdef __cplusplus
extern "C" {
#endif

/* Bind the sole consumer to one queue/epoch; the caller retains the queue.
 * No worker thread is created. Destroy after the last consumer call returns. */
vista_rx_consumer *vista_rx_consumer_create(vista_rx_handoff *queue);
void vista_rx_consumer_destroy(vista_rx_consumer *c);

/* Request [first, first+samples), VISTA_SPAN_MIN..MAX, lane and pilot_slot
 * each 0 or 1. Return 1 on success. One request at a time, forward only.
 * Older queued samples are skipped. A block crossing the end is retained
 * privately for the next request. Destroying the consumer discards that tail. */
int vista_rx_consumer_begin(vista_rx_consumer *c, uint64_t first, uint32_t samples,
                            int lane, int pilot_slot, vista_rx_on_grant callback, void *context);

/* Drain available blocks without waiting. Set source_stopped only after the
 * producer has stopped submitting. A loss_before on the first contributing
 * block describes samples BEFORE the request; a missing requested start or
 * a flagged clock stamp on any contributing block is always rejected.
 * Loss/truncation give zero callbacks. All statuses except
 * PENDING end the request. info may be NULL. */
vista_rx_span_status vista_rx_consumer_poll(vista_rx_consumer *c, int source_stopped,
                                           vista_rx_span_info *info);

#ifdef __cplusplus
}
#endif
#endif
