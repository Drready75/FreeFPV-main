#ifndef VISTA_MAC_H
#define VISTA_MAC_H
#include <stdint.h>
#include <stdio.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct { int sample, side, mcs; } vista_mac_source;

void vista_mac_report(void *context, const uint8_t *raw, int size, int offset,
                      int transport_bytes, int transport_verified);

/* Hold one channel-1 sequence for a single input span. Only complete verified
 * transports enter this path. Initialize last to -1; all other state to zero. */
typedef struct {
    int sequence, last, invalid;
    uint8_t *parts[128];
    uint16_t sizes[128];
} vista_media_record;

/* A complete channel-1 fragment borrowed from a CRC-verified transport. The
 * visitor may retain a copy, but never the body pointer. Offsets are within TB. */
typedef int (*vista_fragment_visitor)(void *context, uint16_t sequence, unsigned index,
                                      int final, int header_offset, const uint8_t *body, int bytes);
int vista_visit_media(const uint8_t *verified_tb, int bytes, vista_fragment_visitor visit, void *context);
/* Conflicting input marks the record invalid. Return 0 on allocation failure. */
int vista_record_add(vista_media_record *record, unsigned index, int final, const uint8_t *body, int bytes);
/* Positive: complete length. Zero: missing data. Negative: conflict. */
int vista_record_size(const vista_media_record *record);
void vista_record_collect(vista_media_record *record, const uint8_t *verified_tb, int bytes);
/* Return 1 for complete output, 0 for missing fragments, -1 for conflict or I/O failure. */
int vista_record_write(const vista_media_record *record, FILE *out);
void vista_record_release(vista_media_record *record);
#ifdef __cplusplus
}
#endif
#endif
