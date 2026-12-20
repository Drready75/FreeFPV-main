#define _POSIX_C_SOURCE 200809L
#include "vista_llr.h"
#include "vista_g3rx.h"
#include "vista_turbo.h"

#include <fcntl.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

/* G3RX v1 LLR_PACKED. One upper8 grant per record. All integers little-endian.
 * Header: flags REPLAY|CRC_VALID, sequence = exported grant ordinal (from 0),
 * sample_index = source span origin + grant CP offset, unit_count = LLRs.
 * Payload prefix (32 bytes):
 *   u8 profile=1, side=+1, MCS, RV, layout (0 ci16 / 1 s2 / 2 s2b),
 *      source coordinates (0 flat file / 1 indexed replay),
 *      acquisition continuity (0 unknown), final record (0/1);
 *   u64 source span origin; u32 source span samples;
 *   u32 CRC32 of first 44 header bytes; u32 preceding payload CRC32 (0 first);
 *   u32 present-row bitmap (demapper erasures have zero bits and zero bytes).
 * Then 4 labels per byte, low pair first: bit 1 = negative, bit 0 = strong.
 * Order is descrambled row, tone, LTE bit. Profile 1 fixes the map from
 * quantized_grants.py. Decode 4 rows for a single code block, 10 otherwise.
 * Known discontinuities are rejected. Adjacent grant ordinals do not certify
 * adjacent sample windows, raw chunk sequence, or continuity of acquisition.
 */
enum { PREFIX=32, GRANT_SAMPLES=30720, MAX_RECORDS=1024, MAX_BYTES=16*1024*1024 };

static int rows_for(int mcs) { return vista_block_count(mcs)==1 ? 4 : VISTA_LLR_ROWS; }

static uint32_t checksum(const uint8_t *bytes, unsigned n) {
    return (uint32_t)crc32(0,bytes,n);
}

static void seal(uint8_t *h) {
    put32(h+44,checksum(h+HEADER_BYTES,le32(h+12)));
}

int vista_llr_pack(uint8_t *labels, size_t capacity, vista_mac_source src, int rv, unsigned present,
                   const float *soft, int count) {
    int qm=vista_qm(src.mcs), rows=rows_for(src.mcs);
    if (!labels || !soft || !qm || src.side!=1 || (rv!=0 && rv!=2) ||
        count!=qm*VISTA_LLR_TONES*rows || present>=(1u<<rows) || capacity<(size_t)count/4) return 0;
    for (int i=0; i<count; i+=4) {
        unsigned byte=0;
        for (int j=0; j<4; ++j) {
            float v=soft[i+j];
            if (!isfinite(v)) return 0;
            unsigned label=((v<0)<<1) | (fabs((double)v)>=6.591077778622618);
            byte|=label<<(2*j);
        }
        if (byte && !(present & (1u<<(i/(qm*VISTA_LLR_TONES))))) return 0;
        labels[i/4]=(uint8_t)byte;
    }
    return 1;
}

int vista_llr_append(vista_llr_product *p, vista_mac_source src, int rv, unsigned present,
                     const float *soft, int count) {
    if (count<=0 || count>VISTA_MAX_LLRS || src.sample<0 || src.sample>p->source.samples-GRANT_SAMPLES) return 0;
    uint64_t sample=p->source.first_sample+(unsigned)src.sample;
    size_t length=HEADER_BYTES+PREFIX+count/4;
    if (p->records>=MAX_RECORDS || p->bytes+length>MAX_BYTES ||
        (p->records && sample<=le64(p->data+p->last+24))) return 0;
    if (p->bytes+length>p->capacity) {
        size_t capacity=p->bytes+length;
        if (capacity<2*p->capacity) capacity=2*p->capacity;
        if (capacity>MAX_BYTES) capacity=MAX_BYTES;
        uint8_t *data=realloc(p->data,capacity);
        if (!data) return 0;
        p->data=data; p->capacity=capacity;
    }
    uint8_t *h=p->data+p->bytes, *meta=h+HEADER_BYTES, *packed=meta+PREFIX;
    memset(h,0,length);
    memcpy(h,"G3RX",4); h[4]=1; h[5]=3; h[6]=5;
    put32(h+8,HEADER_BYTES); put32(h+12,PREFIX+count/4); put64(h+16,p->records);
    put64(h+24,sample); put32(h+32,SAMPLE_RATE); put32(h+36,count); put32(h+40,p->source.stream_id);
    meta[0]=1; meta[1]=src.side; meta[2]=src.mcs; meta[3]=rv;
    meta[4]=p->lane+1; meta[5]=p->source.records!=0;
    put64(meta+8,p->source.first_sample); put32(meta+16,p->source.samples);
    put32(meta+20,checksum(h,44));
    if (p->records) put32(meta+24,le32(p->data+p->last+44));
    put32(meta+28,present);
    if (!vista_llr_pack(packed,count/4,src,rv,present,soft,count)) return 0;
    seal(h);
    p->last=p->bytes; p->bytes+=length; ++p->records;
    return 1;
}

int vista_llr_save(vista_llr_product *p, const char *path) {
    if (!p->records) return 0;
    uint8_t *last=p->data+p->last;
    last[HEADER_BYTES+7]=1;
    seal(last);
    /* Never truncate the source or an existing product. A partial write lacks
     * a complete, CRC-valid final record, even if the process is interrupted. */
    int fd=open(path,O_WRONLY|O_CREAT|O_EXCL,0600);
    if (fd<0) return 0;
    FILE *file=fdopen(fd,"wb");
    int ok=file && fwrite(p->data,1,p->bytes,file)==p->bytes;
    if (file) { if (fclose(file)) ok=0; } else close(fd);
    if (!ok) unlink(path);
    return ok;
}

static int validate(const uint8_t *data, size_t size, unsigned *record_count) {
    size_t at=0;
    uint64_t previous_sample=0;
    uint32_t previous_crc=0;
    unsigned records=0;
    while (at<size) {
        if (size-at<HEADER_BYTES+PREFIX || records>=MAX_RECORDS) return 0;
        const uint8_t *h=data+at, *meta=h+HEADER_BYTES;
        if (memcmp(h,"G3RX",4) || h[4]!=1 || h[5]!=3 || h[6]!=5 || h[7] ||
            le32(h+8)!=HEADER_BYTES || le64(h+16)!=records || le32(h+32)!=SAMPLE_RATE ||
            le32(meta+20)!=checksum(h,44) || le32(meta+24)!=previous_crc) return 0;
        int mcs=meta[2], qm=vista_qm(mcs), rows=rows_for(mcs);
        uint32_t count=VISTA_LLR_TONES*qm*rows, bytes=le32(h+12), present=le32(meta+28);
        if (meta[0]!=1 || meta[1]!=1 || !qm || (meta[3]!=0 && meta[3]!=2) ||
            meta[4]>2 || meta[5]>1 || meta[6]!=0 || present>=(1u<<rows) ||
            count!=le32(h+36) || bytes!=PREFIX+count/4 || bytes>size-at-HEADER_BYTES ||
            le32(h+44)!=checksum(meta,bytes)) return 0;
        uint64_t sample=le64(h+24), origin=le64(meta+8);
        uint32_t samples=le32(meta+16), stream=le32(h+40);
        if ((!meta[5] && (origin || stream)) || (meta[5] && !meta[4]) || samples<GRANT_SAMPLES ||
            samples>(uint32_t)(MAX_IQ_BYTES/(meta[4] ? S2_BYTES : 4)) || origin>UINT64_MAX-samples ||
            sample<origin || sample-origin>samples-GRANT_SAMPLES) return 0;
        if (records && (sample<=previous_sample || stream!=le32(data+40) ||
            memcmp(meta+4,data+HEADER_BYTES+4,2) || memcmp(meta+8,data+HEADER_BYTES+8,12))) return 0;
        int row_bytes=qm*VISTA_LLR_TONES/4;
        for (int row=0; row<rows; ++row) {
            if (present & (1u<<row)) continue;
            const uint8_t *erased=meta+PREFIX+row*row_bytes;
            for (int j=0; j<row_bytes; ++j) if (erased[j]) return 0;
        }
        previous_sample=sample; previous_crc=le32(h+44);
        at+=HEADER_BYTES+bytes; ++records;
        if (meta[7]!=(at==size)) return 0;
    }
    *record_count=records;
    return records!=0;
}

int vista_llr_load(vista_llr_product *p, const char *path) {
    int fd=open(path,O_RDONLY|O_NONBLOCK);
    if (fd<0) return 0;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size<HEADER_BYTES+PREFIX || st.st_size>MAX_BYTES) {
        close(fd); return 0;
    }
    FILE *file=fdopen(fd,"rb");
    if (!file) { close(fd); return 0; }
    size_t size=(size_t)st.st_size;
    uint8_t *data=malloc(size);
    int ok=data && fread(data,1,size,file)==size && fgetc(file)==EOF && !ferror(file) &&
        validate(data,size,&p->records);
    fclose(file);
    if (!ok) { free(data); return 0; }
    p->data=data; p->bytes=size;
    p->source.stream_id=le32(data+40);
    p->source.first_sample=le64(data+HEADER_BYTES+8);
    return 1;
}

int vista_llr_expand(const uint8_t *labels, int count, int mcs, unsigned present,
                     float *soft, size_t capacity) {
    static const float levels[]={1.0887900940998785f,3.8391108040208226f,-1.0887900940998785f,-3.8391108040208226f};
    int rows=rows_for(mcs), stride=VISTA_LLR_TONES*vista_qm(mcs);
    if (!labels || !soft || !stride || count!=rows*stride || present>=(1u<<rows) || capacity<(size_t)count) return 0;
    for (int row=0; row<rows; ++row) {
        float *out=soft+row*stride;
        if (!(present & (1u<<row))) { memset(out,0,stride*sizeof(*out)); continue; }
        for (int j=0; j<stride; ++j) out[j]=levels[(labels[(row*stride+j)/4]>>(2*(j%4)))&3];
    }
    return 1;
}

const uint8_t *vista_llr_unpack(const uint8_t *h, vista_mac_source *src, int *rv, float *soft, int *count) {
    const uint8_t *meta=h+HEADER_BYTES;
    src->sample=(int)(le64(h+24)-le64(meta+8)); src->side=meta[1]; src->mcs=meta[2]; *rv=meta[3];
    *count=(int)le32(h+36);
    vista_llr_expand(meta+PREFIX,*count,src->mcs,le32(meta+28),soft,(size_t)*count);
    return h+HEADER_BYTES+le32(h+12);
}
