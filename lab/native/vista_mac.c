/* Passive diagnostics for the six-byte Pigeon MAC record and the short
 * 0x40 compact envelope. No control messages are constructed or transmitted. */
#include "vista_mac.h"
#include "vista_turbo.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint8_t reverse_byte(uint8_t x) {
    x = ((x & 0x55u) << 1) | ((x >> 1) & 0x55u);
    x = ((x & 0x33u) << 2) | ((x >> 2) & 0x33u);
    return (uint8_t)((x << 4) | (x >> 4));
}

static unsigned le16(const uint8_t *p) { return p[0] | ((unsigned)p[1]<<8); }

static unsigned reflected_crc(const uint8_t *data, int n, unsigned init, unsigned poly) {
    unsigned reg=init;
    for (int i=0; i<n; ++i) {
        reg ^= data[i];
        for (int b=0; b<8; ++b) reg = (reg>>1) ^ ((reg & 1u) ? poly : 0u);
    }
    return reg;
}

static int valid_duml(const uint8_t *data, int n) {
    return n>=13 && data[0]==0x55 && (le16(data+1)>>10)==1 && (le16(data+1)&1023u)==(unsigned)n
        && reflected_crc(data,3,0x77,0x8c)==data[3]
        && reflected_crc(data,n-2,0x3692,0x8408)==le16(data+n-2);
}

/* The video encoder at 0x101371b4 writes these four tags and a 24-bit
 * counter. Require the independent sequence echo observed after its eight
 * bytes; a tag alone is not a sufficient media discriminator. */
static void media_header(const uint8_t *body, int available, int absolute,
                         unsigned sequence, vista_mac_source src, int transport_ok) {
    if (available<12 || body[8]!=0 || le16(body+9)!=sequence) return;
    if (body[0]!='P' && body[0]!='G' && body[0]!='I' && body[0]!='O') return;
    unsigned counter=le16(body+1) | ((unsigned)body[3]<<16);
    printf("{\"kind\":\"media_header\",\"sample\":%d,\"side\":%d,\"mcs\":%d,"
           "\"offset\":%d,\"sequence\":%u,\"tag\":\"%c\",\"counter24\":%u,"
           "\"field14\":%u,\"transport_verified\":%s}\n",
           src.sample,src.side,src.mcs,absolute,sequence,body[0],counter,le16(body+4)>>2,
           transport_ok ? "true" : "false");
}

/* Only accept complete v1 DUML packets at the payload boundary predicted by
 * the unprotected short envelope. Other envelope formats remain opaque. */
static void compact(const uint8_t *data, int available, int offset,
                    vista_mac_source src, int transport_ok) {
    if (available<1 || data[0]!=0x40) return;
    int pos=1;
    while (available-pos>=2) {
        unsigned desc=le16(data+pos);
        int length=(int)(desc&1023u);
        pos+=2;
        if (!length || length>available-pos) return;
        const uint8_t *packet=data+pos;
        if ((desc & 0x8000u) && valid_duml(packet,length)) {
            printf("{\"kind\":\"duml\",\"sample\":%d,\"side\":%d,\"mcs\":%d,"
                   "\"offset\":%d,\"bytes\":%d,\"sequence\":%u,\"command_set\":%u,"
                   "\"command_id\":%u,\"crc8\":true,\"crc16\":true,\"transport_verified\":%s,\"frame_hex\":\"",
                   src.sample,src.side,src.mcs,offset+pos,length,le16(packet+6),
                   (unsigned)packet[9],(unsigned)packet[10],transport_ok ? "true" : "false");
            for (int j=0; j<length; ++j) printf("%02x",(unsigned)packet[j]);
            puts("\"}");
        }
        pos+=length;
    }
}

int vista_record_add(vista_media_record *record, unsigned index, int final, const uint8_t *data, int bytes) {
    if (record->invalid) return 1;
    if (index >= 128 || !data || bytes <= 0 || bytes > 0x3fff || (final != 0 && final != 1)) {
        record->invalid=1; return 1;
    }
    if (record->parts[index]) {
        if (bytes!=record->sizes[index] || final!=((int)index==record->last) ||
            memcmp(record->parts[index],data,bytes)) record->invalid=1;
        return 1;
    }
    if (record->last>=0 && (final || (int)index>record->last)) { record->invalid=1; return 1; }
    if (final) record->last=(int)index;
    record->parts[index]=malloc(bytes);
    if (!record->parts[index]) { record->invalid=1; return 0; }
    memcpy(record->parts[index],data,bytes);
    record->sizes[index]=(uint16_t)bytes;
    return 1;
}

static int parse_mac(const vista_mac_source *src, vista_fragment_visitor visit, void *context,
                     const uint8_t *raw, int size, int offset, int transport_bytes, int transport_ok) {
    if (!raw || size<=0 || size>VISTA_MAX_PAYLOAD || offset<0 ||
        transport_bytes>VISTA_MAX_PAYLOAD || offset>transport_bytes-size) return 0;
    uint8_t mac[VISTA_MAX_PAYLOAD];
    for (int i=0; i<size; ++i) mac[i]=reverse_byte(raw[i]);
    if (offset==0 && (mac[0]&0x40)) {
        if (src) compact(mac,size,0,*src,transport_ok);
        return 1;
    }
    /* At TB offset zero the verified outer byte anchors a normal header
     * chain. For a detached run, accept only a marker followed by a compact
     * record whose own DUML checks pass. Never skip an unverified gap. */
    int pos=offset==0 ? 1 : 0;
    while (size-pos>=6) {
        const uint8_t *head=mac+pos;
        int length=(int)(le16(head)&0x3fffu);
        int seq=(int)le16(head+2);
        int embedded=(seq==0x3c3c && length>10000);
        if (offset!=0 && !embedded) { ++pos; continue; }
        if (embedded) length-=10000;
        if (!length || length>transport_bytes-offset-pos-6) {
            if (offset==0) return 1;
            ++pos; continue;
        }
        int available=size-pos-6;
        if (available>length) available=length;
        if (embedded) {
            if (src) compact(head+6,available,offset+pos+6,*src,transport_ok);
        } else if (visit) {
            if ((head[5]&7u)==1 && available==length &&
                !visit(context,(uint16_t)seq,head[4]&127u,(head[4]&128u)!=0,pos,head+6,length)) return 0;
        } else if (src) {
            printf("{\"kind\":\"mac_fragment\",\"sample\":%d,\"side\":%d,\"mcs\":%d,"
                   "\"header_offset\":%d,\"sequence\":%d,\"channel\":%u,\"fragment\":%u,"
                   "\"final\":%s,\"declared\":%d,\"available\":%d,\"transport_verified\":%s}\n",
                   src->sample,src->side,src->mcs,offset+pos,seq,head[5]&7u,head[4]&127u,
                   head[4]&128u ? "true" : "false",length,available,transport_ok ? "true" : "false");
            if ((head[4]&127u)==0 && (head[5]&7u)==1)
                media_header(head+6,available,offset+pos+6,(unsigned)seq,*src,transport_ok);
        }
        if (offset!=0) ++pos;
        else pos+=6+length;
    }
    return 1;
}

void vista_mac_report(void *context, const uint8_t *raw, int size, int offset,
                      int transport_bytes, int transport_ok) {
    if (context) parse_mac(context,NULL,NULL,raw,size,offset,transport_bytes,transport_ok);
}

int vista_visit_media(const uint8_t *tb, int bytes, vista_fragment_visitor visit, void *context) {
    return visit && parse_mac(NULL,visit,context,tb,bytes,0,bytes,1);
}

static int selected_fragment(void *context, uint16_t seq, unsigned index, int final, int offset,
                             const uint8_t *body, int bytes) {
    (void)offset;
    vista_media_record *record=context;
    if (seq==record->sequence) vista_record_add(record,index,final,body,bytes);
    return 1;
}

void vista_record_collect(vista_media_record *record, const uint8_t *verified_tb, int bytes) {
    vista_visit_media(verified_tb,bytes,selected_fragment,record);
}

int vista_record_size(const vista_media_record *record) {
    if (record->invalid) return -1;
    if (record->last<0) return 0;
    /* Validate every index before publishing anything, including late retries. */
    for (int i=record->last+1; i<128; ++i) if (record->parts[i]) return -1;
    int bytes=0;
    for (int i=0; i<=record->last; ++i) {
        if (!record->parts[i]) return 0;
        bytes+=record->sizes[i];
    }
    return bytes;
}

int vista_record_write(const vista_media_record *record, FILE *out) {
    int size=vista_record_size(record);
    if (size<=0) return size;
    for (int i=0; i<=record->last; ++i)
        if (fwrite(record->parts[i],1,record->sizes[i],out)!=record->sizes[i]) return -1;
    return fflush(out)==0 ? 1 : -1;
}

void vista_record_release(vista_media_record *record) {
    for (int i=0; i<128; ++i) free(record->parts[i]);
}
