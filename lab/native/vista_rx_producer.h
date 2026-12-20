#ifndef VISTA_RX_PRODUCER_H
#define VISTA_RX_PRODUCER_H

#include "vista_rx_handoff.h"

#include <stddef.h>
#include <stdint.h>

/* Ring-follow producer for the in-process Vista RX handoff.
 *
 * It reads a circular radio I/Q ring (two interleaved little-endian int16
 * lanes per sample time, eight bytes) and submits bounded blocks to the
 * handoff.  It never arms, tunes or writes the radio: the hardware adapter
 * owns the dump engine and maps the ring; this module only consumes what is
 * already there.  The ring bytes and the write-cursor word are plain caller
 * memory, so the same code runs on the G3 and in a host test.
 *
 * The ring exposes no source sample counter and no hardware overflow count;
 * only a write cursor.  The producer therefore:
 *   - derives first_sample from its own sample timeline (starting at zero);
 *   - timestamps on the fixed VISTA_RX_RATE_HZ sample grid from the start tick;
 *   - treats more than three quarters of the ring as an overrun, skips ahead
 *     and counts every skipped sample as source loss.
 * A cursor that wraps exactly onto the reader cannot be distinguished from an
 * empty ring.  The caller must poll often enough to stay behind the cursor;
 * the adapter may also report the dump engine's own overflow counters
 * through vista_rx_producer_note_source_loss().
 */

typedef struct {
    const uint8_t *ring;             /* ring_base */
    volatile uint32_t *write_cursor; /* next-write address, in ring_addr units */
    uint32_t ring_addr;              /* cursor value at offset 0 */
    size_t ring_bytes;               /* ring length in bytes (multiple of 8) */
    uint32_t max_block_samples;      /* 1 .. VISTA_RX_MAX_BLOCK_SAMPLES */
    uint32_t stream_id;
    uint32_t clock_id;
    uint32_t ticks_per_second;       /* source clock; 0 is invalid */
} vista_rx_ring_config;

typedef struct vista_rx_producer vista_rx_producer;

/* Creates a producer bound to one ring and one handoff.  Both must outlive the
 * producer.  start_tick is the source tick for the first emitted block. */
vista_rx_producer *vista_rx_producer_create(vista_rx_handoff *queue,
                                            const vista_rx_ring_config *config,
                                            uint64_t start_tick);
void vista_rx_producer_destroy(vista_rx_producer *producer);

/* Polls the ring once and offers every complete block currently available.
 * On the first call it positions the reader at the current write cursor and
 * offers nothing.  Returns the number of blocks offered to the handoff
 * (including blocks the handoff dropped as FULL), or a negative value if the
 * cursor is outside the ring or the handoff rejected the block contract. */
int vista_rx_producer_poll(vista_rx_producer *producer);

/* Producer-observed totals since creation. */
uint64_t vista_rx_producer_overflows(const vista_rx_producer *producer);
uint64_t vista_rx_producer_dropped_samples(const vista_rx_producer *producer);

/* The hardware adapter reports a source-observed loss (for example a dump
 * engine overflow counter that advanced).  Counters are cumulative and must
 * not decrease; a smaller value is ignored.  The next emitted block carries
 * the reported totals. */
void vista_rx_producer_note_source_loss(vista_rx_producer *producer,
                                        uint64_t overflow_count,
                                        uint64_t dropped_samples);

#endif
