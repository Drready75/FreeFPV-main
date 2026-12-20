#ifndef VISTA_RX_RECORDS_H
#define VISTA_RX_RECORDS_H

#include "vista_mac.h"
#include "vista_rx_frame.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct vista_rx_records vista_rx_records;

typedef struct {
    uint64_t sample;
    unsigned header_offset;
} vista_rx_position;

typedef struct {
    vista_media_record fragments;
    vista_rx_position first, last_new;
    unsigned observations, unique_fragments;
} vista_rx_record_info;

/* One validated source span on one allocation. Discard on loss/reset; never
 * merge catalogs. TRUSTED_CLEAR is only for independently clear sources. */
vista_rx_records *vista_rx_records_create(uint64_t epoch, vista_rx_frame_input_state provenance);
void vista_rx_records_destroy(vista_rx_records *records);

/* Input is a complete transport which passed all applicable CRCs. Publish
 * results only after the source span ends. Failure invalidates this catalog. */
int vista_rx_records_add(vista_rx_records *records, uint64_t sample, const uint8_t *transport,
                         int bytes, uint64_t *first_identical_sample);
unsigned vista_rx_records_count(const vista_rx_records *records);
const vista_rx_record_info *vista_rx_records_at(const vista_rx_records *records, unsigned index);

/* A replay verifier may compare the entire reassembled body with an independent
 * known-clear reference. It receives read-only receiver output and supplies no
 * replacement bytes. No such reference or override exists in live mode. */
typedef int (*vista_rx_matches_clear_reference)(void *context, uint16_t seq, const uint8_t *body, size_t n);

/* Verify one tagged-to-terminal sequence range, including rollover. Protected
 * provenance always rejects. Output bytes come only from verified records. */
vista_rx_frame_status vista_rx_records_frame(const vista_rx_records *records, uint16_t first,
                                            size_t count, vista_rx_matches_clear_reference match,
                                            void *context, uint8_t *output, size_t capacity,
                                            vista_rx_frame_info *info);
#ifdef __cplusplus
}
#endif
#endif
