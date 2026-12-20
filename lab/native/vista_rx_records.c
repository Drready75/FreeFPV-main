#include "vista_rx_records.h"
#include "vista_turbo.h"

#include <stdlib.h>
#include <string.h>

enum { MAX_RECORDS = 1024, MAX_TRANSPORTS = 1024 };

typedef struct {
    uint64_t sample;
    int bytes;
    uint8_t *data;
} seen_transport;

struct vista_rx_records {
    uint64_t epoch, last_sample;
    vista_rx_frame_input_state provenance;
    unsigned transmissions, distinct, count;
    int failed;
    seen_transport seen[MAX_TRANSPORTS];
    vista_rx_record_info *record[MAX_RECORDS];
};

vista_rx_records *vista_rx_records_create(uint64_t epoch, vista_rx_frame_input_state provenance) {
    vista_rx_records *r = calloc(1, sizeof(*r));
    if (r) {
        r->epoch = epoch;
        r->provenance = provenance;
    }
    return r;
}

void vista_rx_records_destroy(vista_rx_records *r) {
    if (!r) return;
    for (unsigned i = 0; i < r->count; ++i) {
        vista_record_release(&r->record[i]->fragments);
        free(r->record[i]);
    }
    for (unsigned i = 0; i < r->distinct; ++i) free(r->seen[i].data);
    free(r);
}

static vista_rx_record_info *find_record(const vista_rx_records *r, uint16_t sequence) {
    for (unsigned i = 0; i < r->count; ++i)
        if (r->record[i]->fragments.sequence == sequence) return r->record[i];
    return NULL;
}

static int add_fragment(void *context, uint16_t sequence, unsigned index, int final, int offset,
                        const uint8_t *body, int bytes) {
    vista_rx_records *r = context;
    vista_rx_position position = {r->last_sample, (unsigned)offset};
    vista_rx_record_info *entry = find_record(r, sequence);
    if (!entry) {
        if (r->count == MAX_RECORDS) return 0;
        entry = calloc(1, sizeof(*entry));
        if (!entry) return 0;
        entry->fragments.sequence = sequence;
        entry->fragments.last = -1;
        entry->first = position;
        r->record[r->count++] = entry;
    }
    ++entry->observations;
    if (!entry->fragments.parts[index]) {
        ++entry->unique_fragments;
        entry->last_new = position;
    }
    return vista_record_add(&entry->fragments, index, final, body, bytes);
}

int vista_rx_records_add(vista_rx_records *r, uint64_t sample, const uint8_t *transport,
                         int bytes, uint64_t *first_identical_sample) {
    if (!r || r->failed) return 0;
    r->failed = 1;
    if (!transport || !first_identical_sample || bytes <= 0 || bytes > VISTA_MAX_PAYLOAD ||
        r->transmissions == MAX_TRANSPORTS || (r->transmissions && sample <= r->last_sample)) return 0;

    unsigned i;
    for (i = 0; i < r->distinct; ++i) {
        const seen_transport *s = &r->seen[i];
        if (s->bytes == bytes && !memcmp(s->data, transport, (size_t)bytes)) break;
    }
    if (i == r->distinct) {
        uint8_t *copy = malloc((size_t)bytes);
        if (!copy) return 0;
        memcpy(copy, transport, (size_t)bytes);
        r->seen[r->distinct++] = (seen_transport){sample, bytes, copy};
    }
    r->last_sample = sample;
    ++r->transmissions;
    if (!vista_visit_media(transport, bytes, add_fragment, r)) return 0;
    *first_identical_sample = r->seen[i].sample;
    r->failed = 0;
    return 1;
}

unsigned vista_rx_records_count(const vista_rx_records *r) {
    return r && !r->failed ? r->count : 0;
}

const vista_rx_record_info *vista_rx_records_at(const vista_rx_records *r, unsigned index) {
    return index < vista_rx_records_count(r) ? r->record[index] : NULL;
}

static int precedes(vista_rx_position a, vista_rx_position b) {
    return a.sample < b.sample || (a.sample == b.sample && a.header_offset < b.header_offset);
}

vista_rx_frame_status vista_rx_records_frame(const vista_rx_records *r, uint16_t first,
                                            size_t count, vista_rx_matches_clear_reference match,
                                            void *context, uint8_t *out, size_t capacity,
                                            vista_rx_frame_info *info) {
    if (!info) return VISTA_FRAME_INVALID;
    *info = (vista_rx_frame_info){0};
    if (!r || r->failed || !out || !count || count > MAX_RECORDS) return VISTA_FRAME_INVALID;
    if (r->provenance != VISTA_FRAME_TRUSTED_CLEAR && !(r->provenance == VISTA_FRAME_UNKNOWN && match))
        return VISTA_FRAME_NOT_CLEAR;
    size_t start = 0;
    while (start < r->count && r->record[start]->fragments.sequence != first) ++start;
    if (count > r->count - start) return VISTA_FRAME_DISCONTINUITY;
    vista_rx_frame_record *batch = calloc(count, sizeof(*batch));
    if (!batch) return VISTA_FRAME_NO_SPACE;
    vista_rx_frame_status status = VISTA_FRAME_INVALID;
    vista_rx_position previous_end = {0};
    for (size_t i = 0; i < count; ++i) {
        uint16_t seq = (uint16_t)(first + i);
        const vista_rx_record_info *e = r->record[start + i];
        if (e->fragments.sequence != seq || (i && !precedes(previous_end, e->first))) {
            status = VISTA_FRAME_DISCONTINUITY;
            goto done;
        }
        int size = vista_record_size(&e->fragments);
        if (size <= 0) goto done;
        uint8_t *body = malloc((size_t)size);
        if (!body) { status = VISTA_FRAME_NO_SPACE; goto done; }
        size_t used = 0;
        for (int part = 0; part <= e->fragments.last; ++part) {
            memcpy(body + used, e->fragments.parts[part], e->fragments.sizes[part]);
            used += e->fragments.sizes[part];
        }
        batch[i] = (vista_rx_frame_record){.epoch=r->epoch, .sequence=seq,
            .complete=1, .declared_bytes=(size_t)size, .body=body, .body_bytes=used};
        if (match && !match(context, seq, body, used)) {
            status = VISTA_FRAME_NOT_CLEAR;
            goto done;
        }
        batch[i].state = VISTA_FRAME_TRUSTED_CLEAR;
        previous_end = e->last_new;
    }
    status = vista_rx_frame_verify(r->epoch, batch, count, out, capacity, info);
done:
    for (size_t i = 0; i < count; ++i) free((void *)batch[i].body);
    free(batch);
    return status;
}
