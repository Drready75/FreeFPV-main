#ifndef VISTA_RX_FRAME_H
#define VISTA_RX_FRAME_H

#include <stddef.h>
#include <stdint.h>

typedef enum {
    VISTA_FRAME_UNKNOWN = 0,
    VISTA_FRAME_PROTECTED,
    VISTA_FRAME_TRUSTED_CLEAR
} vista_rx_frame_input_state;

/* A trusted assembler supplies one channel-1 MAC body, with no local ring
 * prefix. It establishes clear provenance independently of the body bytes,
 * verifies transport and fragment completeness, resolves retransmissions,
 * and supplies unambiguous source order. Change epoch on any source reset. */
typedef struct {
    uint64_t epoch;
    uint16_t sequence;
    vista_rx_frame_input_state state;
    int complete;             /* exactly 1 after verified reassembly */
    uint32_t loss_before;     /* any known discontinuity rejects this batch */
    size_t declared_bytes;    /* total of the verified MAC fragment lengths */
    const uint8_t *body;
    size_t body_bytes;        /* available bytes at body */
} vista_rx_frame_record;

typedef struct {
    size_t bytes;
    uint32_t byte_sum, frame_counter24;
    uint8_t tag;
} vista_rx_frame_info;

typedef enum {
    VISTA_FRAME_INVALID = 0,
    VISTA_FRAME_OK,
    VISTA_FRAME_NOT_CLEAR,
    VISTA_FRAME_DISCONTINUITY,
    VISTA_FRAME_NO_SPACE
} vista_rx_frame_status;

#ifdef __cplusplus
extern "C" {
#endif

/* Supply exactly one tagged-to-terminal range from the given epoch (1..65536
 * complete records). On OK, output[0..info->bytes) holds the concatenated
 * Annex-B contributions, at most 0xffffff bytes. Verification covers the V1
 * normal clear record prefix, boundaries, sequence, trailer length and sum.
 * AVC syntax, SPS/PPS, reference pictures and decode success are not checked.
 * On failure info is cleared and no bytes are written to output. All pointers
 * are required; inputs must remain stable and disjoint from both outputs for
 * the call. The two outputs must not overlap. No allocation or retained state. */
vista_rx_frame_status vista_rx_frame_verify(uint64_t epoch, const vista_rx_frame_record *records,
                                            size_t count, uint8_t *output, size_t capacity,
                                            vista_rx_frame_info *info);

#ifdef __cplusplus
}
#endif
#endif
