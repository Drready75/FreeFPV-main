#ifndef VISTA_RX_LIVE_SOURCE_H
#define VISTA_RX_LIVE_SOURCE_H

#include "vista_rx_producer.h"

/* Platform live source for `vistarx live`.
 *
 * The host build has no radio ring in this address space, so open() returns 0
 * and `live` keeps reporting no_internal_source.  The G3 adapter fills the
 * same structure from its USB/ring reader, so vistarx.c does not depend on
 * the transport that supplies the samples.
 */
typedef struct {
    vista_rx_ring_config ring;   /* ring memory, write cursor, block shape */
    uint64_t start_tick;         /* source tick for the first emitted block */
    void *adapter;               /* platform-owned state, released by close() */
} vista_rx_live_source;

/* Returns 1 and fills *out when a live source is available, 0 otherwise.
 * want_samples != 0 asks the source for at least that many samples; 0 leaves
 * the amount to the platform default. */
int vista_rx_live_source_open(vista_rx_live_source *out, uint64_t want_samples);

/* Releases anything acquired by vista_rx_live_source_open(). */
void vista_rx_live_source_close(vista_rx_live_source *source);

#endif
