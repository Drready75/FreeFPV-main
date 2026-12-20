#ifndef VISTA_TURBO_H
#define VISTA_TURBO_H

#include <stdint.h>

/* Profile 0, selector 2. Entry points without an RV argument use RV0.
 * Positive LLR = bit 0. Return a complete
 * nonzero payload size, zero for failed integrity, or -1 for errors. */
#define VISTA_MAX_PAYLOAD 8236
/* A diagnostic observer receives only contiguous independently checked bytes.
 * A failed transport CRC is never promoted to a successful transport result. */
typedef void (*vista_checked_run)(void *context, const uint8_t *bytes, int size,
                                   int offset, int transport_bytes, int transport_verified);
int vista_decode_observed_rv(const float *llrs, int count, int mcs, int rv, uint8_t *payload,
                             unsigned *block_crc_mask, vista_checked_run observer, void *context);
int vista_decode_observed(const float *llrs, int count, int mcs, uint8_t *payload,
                          unsigned *block_crc_mask, vista_checked_run observer, void *context);
int vista_qm(int mcs);
int vista_block_count(int mcs);
int vista_decode_transport(const float *llrs, int count, int mcs, uint8_t *payload,
                           unsigned *block_crc_mask);
int vista_decode_qpsk(const float *llrs, int count, int mcs, uint8_t *payload);

#endif
