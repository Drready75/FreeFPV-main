#ifndef VISTA_RX_DECODER_H
#define VISTA_RX_DECODER_H

#include "vista_rx_consumer.h"

#ifdef __cplusplus
extern "C" {
#endif

#include "vista_rx_records.h"

typedef struct vista_rx_decoder vista_rx_decoder;

typedef struct {
    uint64_t sample, first_identical_sample; /* absolute grant CP coordinates */
    uint32_t stream_id;
    int lane, mcs, rv, blocks, bytes;
    unsigned block_mask;
    const uint8_t *payload;
    /* Original contributing block, including its own sample and tick origin.
     * NULL for files: G3RX grant ordinals are not producer block stamps. */
    const vista_rx_event *source_block;
} vista_rx_transport;

/* Borrowed until return. Called in order on the calling thread, only after
 * the entire span succeeds. Do not reenter or destroy the decoder here. */
typedef void (*vista_rx_on_transport)(void *context, const vista_rx_transport *transport);

typedef struct {
    unsigned grants, verified_transports, distinct_payloads;
} vista_rx_decode_counts;

/* One decoder per consumer request. Pass the same extent and lane to
 * vista_rx_consumer_begin, with vista_rx_decoder_on_grant and this decoder as
 * its callback/context. The consumer supplies all source stamps. Transport
 * output is optional. The resulting catalog has UNKNOWN clear provenance. */
vista_rx_decoder *vista_rx_decoder_create(uint64_t first_sample, uint32_t samples, int lane,
                                         vista_rx_on_transport output, void *context);
void vista_rx_decoder_on_grant(void *decoder, const vista_rx_span_info *span,
                               const vista_rx_compact_grant *grant);

/* After the terminal consumer_poll, pass its status and info here exactly
 * once. Returns 1 on success (including zero grants); loss, truncation and
 * errors discard any pending output. PENDING returns 0 and keeps the request. */
int vista_rx_decoder_finish(vista_rx_decoder *decoder, vista_rx_span_status status,
                            const vista_rx_span_info *span);

/* File-only alternatives to create/on_grant/finish. Each opens, validates and
 * decodes one file; returns a completed decoder or NULL. IQ is paired S2,
 * flat or G3RX indexed, lane and pilot_slot each 0 or 1. Packed G3RX carries
 * its own layout (lane -1 denotes single-lane ci16). */
vista_rx_decoder *vista_rx_decoder_replay_iq(const char *path, int lane, int indexed, int pilot_slot,
                                            vista_rx_on_transport output, void *context);
vista_rx_decoder *vista_rx_decoder_replay_packed(const char *path, vista_rx_on_transport output,
                                                void *context);

/* Borrowed until destroy; NULL unless the decoder completed successfully.
 * counts may be NULL. Destroy after the last consumer/decoder call returns. */
const vista_rx_records *vista_rx_decoder_records(const vista_rx_decoder *decoder, vista_rx_decode_counts *counts);
void vista_rx_decoder_destroy(vista_rx_decoder *decoder);

#ifdef __cplusplus
}
#endif
#endif
