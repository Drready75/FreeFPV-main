#define _POSIX_C_SOURCE 200809L
#include "vista_replay_input.h"
#include "vista_g3rx.h"

#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

static int read_samples(FILE *file, int lane, int samples, double complex *out, uLong *check) {
    uint8_t buf[4096];
    int stride=lane<0 ? 4 : S2_BYTES;
    while (samples>0) {
        int count=(int)sizeof(buf)/stride;
        if (count>samples) count=samples;
        if (fread(buf,stride,count,file)!=(size_t)count) return 0;
        if (check) *check=crc32(*check,buf,(uInt)(count*stride));
        for (int j=0; j<count; ++j) {
            const uint8_t *word=buf+stride*j+(lane==1 ? 4 : 0);
            int16_t re=(int16_t)(word[0]|word[1]<<8), im=(int16_t)(word[2]|word[3]<<8);
            out[j]=(re+_Complex_I*im)/32768.;
        }
        out+=count; samples-=count;
    }
    return 1;
}

static int read_records(FILE *file, int lane, int capacity, double complex *out, vista_replay_span *span) {
    uint8_t h[HEADER_BYTES];
    size_t got;
    while ((got=fread(h,1,sizeof(h),file))!=0) {
        /* Flags must be REPLAY | CRC_VALID. A discontinuity starts a different span. */
        if (got!=sizeof(h) || memcmp(h,"G3RX",4) || h[4]!=1 || h[5]!=0 ||
            h[6]!=5 || h[7]!=0 || le32(h+8)!=HEADER_BYTES || le32(h+32)!=SAMPLE_RATE) {
            fprintf(stderr,"invalid or discontinuous G3RX raw replay header at record %u\n",span->records);
            return 0;
        }
        uint32_t units=le32(h+36), stream=le32(h+40);
        uint64_t seq=le64(h+16), first=le64(h+24);
        if (!units || units>(uint32_t)(capacity-span->samples) || le32(h+12)!=units*S2_BYTES ||
            first>UINT64_MAX-units) {
            fprintf(stderr,"invalid G3RX sample extent at record %u\n",span->records);
            return 0;
        }
        if (!span->records) {
            span->stream_id=stream; span->first_sample=first; span->first_sequence=seq;
        } else if (stream!=span->stream_id || seq<span->first_sequence || seq-span->first_sequence!=span->records ||
                   first<span->first_sample || first-span->first_sample!=(uint64_t)span->samples) {
            fprintf(stderr,"G3RX stream, sequence or sample index changed at record %u\n",span->records);
            return 0;
        }
        uLong crc=crc32(0L,Z_NULL,0);
        if (!read_samples(file,lane,(int)units,out+span->samples,&crc) || crc!=le32(h+44)) {
            fprintf(stderr,"short or corrupt G3RX payload at record %u\n",span->records);
            return 0;
        }
        span->records++;
        span->samples+=(int)units;
    }
    return !ferror(file);
}

double complex *vista_load_iq(const char *path, int lane, int indexed, int minimum_samples,
                              vista_replay_span *span) {
    if (lane < -1 || lane > 1 || (indexed && lane < 0)) return NULL;
    int fd=open(path,O_RDONLY|O_NONBLOCK);
    if (fd<0) return NULL;
    struct stat st;
    int stride=lane<0 ? 4 : S2_BYTES;
    off_t limit=MAX_IQ_BYTES;
    if (indexed) limit+=(MAX_IQ_BYTES/S2_BYTES)*HEADER_BYTES;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size>limit ||
        st.st_size<minimum_samples*stride || (!indexed && st.st_size%stride)) {
        close(fd); return NULL;
    }
    FILE *file=fdopen(fd,"rb");
    if (!file) { close(fd); return NULL; }
    int capacity=(int)(st.st_size/stride);
    if (capacity>MAX_IQ_BYTES/stride) capacity=MAX_IQ_BYTES/stride;
    memset(span,0,sizeof(*span));
    double complex *out=malloc((size_t)capacity*sizeof(*out));
    if (out) {
        int ok;
        if (indexed) {
            ok=read_records(file,lane,capacity,out,span);
        } else {
            span->samples=capacity;
            ok=read_samples(file,lane,capacity,out,NULL) && fgetc(file)==EOF && !ferror(file);
        }
        if (!ok || span->samples<minimum_samples) { free(out); out=NULL; }
    }
    fclose(file);
    return out;
}
