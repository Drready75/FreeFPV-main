#ifndef VISTA_LLR_H
#define VISTA_LLR_H
#include "vista_mac.h"
#include "vista_replay_input.h"

enum { VISTA_LLR_TONES=1200, VISTA_LLR_ROWS=10, VISTA_MAX_LLRS=VISTA_LLR_TONES*VISTA_LLR_ROWS*6 };

/* Internal calibrated demapper interface. Sample offsets are relative to x;
 * x is private lane IQ, modified in place. Return zero on sink/decode error. */
typedef struct {
    int (*emit)(void *context, vista_mac_source source, int rv, unsigned present,
                const float *soft, int count);
    void *context;
} vista_llr_sink;
int vista_upper8_compact(double complex *x, int samples, int pilot_slot, const vista_llr_sink *sink);

/* Profile-1 labels only, no replay envelope. Capacity is in bytes. */
int vista_llr_pack(uint8_t *labels, size_t capacity, vista_mac_source src, int rv, unsigned present,
                   const float *soft, int count);
/* Expand count/4 trusted profile-1 label bytes from a callback or a validated
 * file into count soft values; capacity is in floats. Return 1 on success. */
int vista_llr_expand(const uint8_t *labels, int count, int mcs, unsigned present,
                     float *soft, size_t capacity);

/* One complete, bounded product from a single replay input. Zero-initialize;
 * on export set source and lane from vista_load_iq. The caller frees data. */
typedef struct {
    uint8_t *data;
    size_t bytes, capacity, last;
    unsigned records;
    vista_replay_span source;
    int lane;
} vista_llr_product;

int vista_llr_append(vista_llr_product *p, vista_mac_source src, int rv, unsigned present,
                     const float *soft, int count);
int vista_llr_save(vista_llr_product *p, const char *path);
int vista_llr_load(vista_llr_product *p, const char *path);

/* After load validated the entire file: unpack one record and advance to the next. */
const uint8_t *vista_llr_unpack(const uint8_t *h, vista_mac_source *src, int *rv, float *soft, int *count);
#endif
