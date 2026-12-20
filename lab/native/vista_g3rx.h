#ifndef VISTA_G3RX_H
#define VISTA_G3RX_H
#include <stdint.h>

/* v1lab.data_plane._HEADER: <4sBBHIIQQIIII>. */
enum { HEADER_BYTES=48, S2_BYTES=8, MAX_IQ_BYTES=32*1024*1024, SAMPLE_RATE=30720000 };

static inline uint32_t le32(const uint8_t *p) {
    return (uint32_t)p[0] | (uint32_t)p[1]<<8 | (uint32_t)p[2]<<16 | (uint32_t)p[3]<<24;
}

static inline uint64_t le64(const uint8_t *p) {
    return le32(p) | (uint64_t)le32(p+4)<<32;
}

static inline void put32(uint8_t *p, uint32_t v) {
    for (int i=0; i<4; ++i) p[i]=(uint8_t)(v>>(8*i));
}

static inline void put64(uint8_t *p, uint64_t v) {
    put32(p,(uint32_t)v); put32(p+4,(uint32_t)(v>>32));
}
#endif
