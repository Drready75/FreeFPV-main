#ifndef VISTA_REPLAY_INPUT_H
#define VISTA_REPLAY_INPUT_H

#include <complex.h>
#include <stdint.h>

typedef struct {
    int samples;
    unsigned records;
    uint32_t stream_id;
    uint64_t first_sequence, first_sample;
} vista_replay_span;

/* File-only input. The returned samples belong to one span; the caller frees them.
 * For G3RX, output sample coordinates are relative to span->first_sample. */
double complex *vista_load_iq(const char *path, int lane, int indexed, int minimum_samples,
                              vista_replay_span *span);

#endif
