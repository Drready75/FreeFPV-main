#include "vista_rx_decoder.h"
#include "vista_g3rx.h"
#include "vista_llr.h"
#include "vista_turbo.h"

#include <stdlib.h>
#include <string.h>

/* The consumer can still report a terminal demapper error after its last
 * callback. Keep qualified output private until both demap and assembly end. */
typedef struct pending_transport {
    struct pending_transport *next;
    vista_rx_transport info;
    vista_rx_event stamp;
    uint8_t payload[];
} pending_transport;

struct vista_rx_decoder {
    enum { COLLECTING, FAILED, COMPLETE } state;
    vista_rx_span_info span;
    uint32_t stream_id;
    int lane;
    uint64_t last_sample;
    vista_rx_records *records;
    vista_rx_decode_counts counts;
    vista_rx_on_transport output;
    void *context;
    pending_transport *head, *tail;
    float soft[VISTA_MAX_LLRS];
};

static vista_rx_decoder *new_decoder(uint64_t first, uint32_t samples, int lane,
                                    vista_rx_on_transport output, void *context) {
    vista_rx_decoder *d = calloc(1, sizeof(*d));
    if (!d) return NULL;
    /* The catalog's epoch token is private to this one span. It does not
     * supply any part of an output transport's source stamp. */
    d->records = vista_rx_records_create(first, VISTA_FRAME_UNKNOWN);
    if (!d->records) { free(d); return NULL; }
    d->span.first_sample = first;
    d->span.samples = samples;
    d->lane = lane;
    d->output = output;
    d->context = context;
    return d;
}

vista_rx_decoder *vista_rx_decoder_create(uint64_t first, uint32_t samples, int lane,
                                         vista_rx_on_transport output, void *context) {
    if (samples < VISTA_SPAN_MIN_SAMPLES || samples > VISTA_SPAN_MAX_SAMPLES ||
        first > UINT64_MAX - samples || (lane != 0 && lane != 1)) return NULL;
    return new_decoder(first, samples, lane, output, context);
}

static void drain_output(vista_rx_decoder *d) {
    while (d->head) {
        pending_transport *p = d->head;
        d->head = p->next;
        if (d->state == COMPLETE) d->output(d->context, &p->info);
        free(p);
    }
    d->tail = NULL;
}

void vista_rx_decoder_destroy(vista_rx_decoder *d) {
    if (!d) return;
    drain_output(d);
    vista_rx_records_destroy(d->records);
    free(d);
}

const vista_rx_records *vista_rx_decoder_records(const vista_rx_decoder *d, vista_rx_decode_counts *counts) {
    if (!d || d->state != COMPLETE) return NULL;
    if (counts) *counts = d->counts;
    return d->records;
}

/* All input paths meet here with profile-1 soft values. A grant that fails a
 * CRC contributes to the grant count, never to transport or record output. */
static int decode_grant(vista_rx_decoder *d, uint64_t sample, int mcs, int rv, int count,
                        const vista_rx_event *block) {
    if (sample < d->span.first_sample || sample - d->span.first_sample > d->span.samples - VISTA_SPAN_MIN_SAMPLES ||
        (d->counts.grants && sample <= d->last_sample)) return 0;
    uint8_t payload[VISTA_MAX_PAYLOAD];
    unsigned mask = 0;
    int bytes = vista_decode_observed_rv(d->soft, count, mcs, rv, payload, &mask, NULL, NULL);
    if (bytes < 0) return 0;
    ++d->counts.grants;
    d->last_sample = sample;
    if (!bytes) return 1;
    int blocks = vista_block_count(mcs);
    if (!blocks || mask != (1u << blocks) - 1) return 0;
    uint64_t first;
    if (!vista_rx_records_add(d->records, sample, payload, bytes, &first)) return 0;
    ++d->counts.verified_transports;
    if (sample == first) ++d->counts.distinct_payloads;
    if (d->output) {
        pending_transport *p = malloc(sizeof(*p) + (size_t)bytes);
        if (!p) return 0;
        p->next = NULL;
        memcpy(p->payload, payload, (size_t)bytes);
        if (block) p->stamp = *block;
        p->info = (vista_rx_transport){.sample=sample, .first_identical_sample=first, .stream_id=d->stream_id,
            .lane=d->lane, .mcs=mcs, .rv=rv, .blocks=blocks, .bytes=bytes, .block_mask=mask,
            .payload=p->payload, .source_block=block ? &p->stamp : NULL};
        if (d->tail) d->tail->next = p;
        else d->head = p;
        d->tail = p;
    }
    return 1;
}

static int contains(const vista_rx_event *e, uint64_t sample) {
    return sample >= e->first_sample && sample - e->first_sample < e->sample_count;
}

static int same_source(const vista_rx_event *a, const vista_rx_event *b) {
    return a->stream_id == b->stream_id && a->clock_id == b->clock_id &&
        a->ticks_per_second == b->ticks_per_second && a->source_overflow_count == b->source_overflow_count &&
        a->source_dropped_samples == b->source_dropped_samples;
}

static int same_stamp(const vista_rx_event *a, const vista_rx_event *b) {
    return same_source(a, b) && a->sequence == b->sequence && a->first_sample == b->first_sample &&
        a->first_tick == b->first_tick && a->sample_count == b->sample_count && a->source_loss == b->source_loss;
}

/* The handoff/consumer checked the actual sample and clock continuity. Bind
 * that checked span, not a grant ordinal or an interpolated timestamp. A loss
 * before the first contributing block is outside the consumer request. */
static int matches_span(const vista_rx_decoder *d, const vista_rx_span_info *s) {
    if (!s || s->first_sample != d->span.first_sample || s->samples != d->span.samples ||
        s->copied != s->samples || s->loss_before || !s->blocks) return 0;
    const vista_rx_event *a = &s->first_block, *b = &s->last_block;
    if (!a->ticks_per_second || !contains(a, s->first_sample) || !contains(b, s->first_sample + s->samples - 1) ||
        b->sequence < a->sequence || b->sequence - a->sequence != s->blocks - 1 || !same_source(a, b) ||
        (s->blocks == 1 ? !same_stamp(a, b) : b->source_loss != 0)) return 0;
    return !d->span.blocks || (d->span.blocks == s->blocks && same_stamp(&d->span.first_block, a) &&
                               same_stamp(&d->span.last_block, b));
}

static int matches_block(const vista_rx_span_info *s, const vista_rx_compact_grant *g) {
    const vista_rx_event *block = &g->source_block;
    if (!contains(block, g->first_sample)) return 0;
    if (block->sequence == s->first_block.sequence) return same_stamp(block, &s->first_block);
    if (block->sequence == s->last_block.sequence) return same_stamp(block, &s->last_block);
    return block->sequence > s->first_block.sequence && block->sequence < s->last_block.sequence &&
        !block->source_loss && same_source(block, &s->first_block);
}

void vista_rx_decoder_on_grant(void *decoder, const vista_rx_span_info *s, const vista_rx_compact_grant *g) {
    vista_rx_decoder *d = decoder;
    if (!d || d->state != COLLECTING) return;
    if (!matches_span(d, s) || !g || g->lane != d->lane || s->grants != d->counts.grants + 1 ||
        !matches_block(s, g) || (g->rv != 0 && g->rv != 2) ||
        !vista_llr_expand(g->labels, g->llr_count, g->mcs, g->present_rows, d->soft, VISTA_MAX_LLRS)) {
        d->state = FAILED;
        return;
    }
    d->span = *s;
    d->stream_id = g->source_block.stream_id;
    if (!decode_grant(d, g->first_sample, g->mcs, g->rv, g->llr_count, &g->source_block)) d->state = FAILED;
}

int vista_rx_decoder_finish(vista_rx_decoder *d, vista_rx_span_status status, const vista_rx_span_info *span) {
    if (!d || d->state == COMPLETE || status == VISTA_SPAN_PENDING) return 0;
    d->state = d->state == COLLECTING && status == VISTA_SPAN_COMPLETE && matches_span(d, span) &&
        span->grants == d->counts.grants ? COMPLETE : FAILED;
    drain_output(d);
    return d->state == COMPLETE;
}

static int compact_from_iq(void *context, vista_mac_source src, int rv, unsigned present, const float *soft, int count) {
    vista_rx_decoder *d = context;
    uint8_t labels[VISTA_MAX_LLRS / 4];
    if (src.sample < 0 || (unsigned)src.sample > d->span.samples - VISTA_SPAN_MIN_SAMPLES ||
        !vista_llr_pack(labels, sizeof(labels), src, rv, present, soft, count) ||
        !vista_llr_expand(labels, count, src.mcs, present, d->soft, VISTA_MAX_LLRS)) return 0;
    return decode_grant(d, d->span.first_sample + (unsigned)src.sample, src.mcs, rv, count, NULL);
}

static vista_rx_decoder *finish_replay(vista_rx_decoder *d, int ok) {
    if (!ok) { vista_rx_decoder_destroy(d); return NULL; }
    d->state = COMPLETE;
    drain_output(d);
    return d;
}

vista_rx_decoder *vista_rx_decoder_replay_iq(const char *path, int lane, int indexed, int pilot_slot,
                                            vista_rx_on_transport output, void *context) {
    if (!path || (lane != 0 && lane != 1) || (indexed != 0 && indexed != 1) ||
        (pilot_slot != 0 && pilot_slot != 1)) return NULL;
    vista_replay_span source;
    double complex *iq = vista_load_iq(path, lane, indexed, VISTA_SPAN_MIN_SAMPLES, &source);
    if (!iq) return NULL;
    vista_rx_decoder *d = new_decoder(source.first_sample, (uint32_t)source.samples, lane, output, context);
    int ok = 0;
    if (d) {
        d->stream_id = source.stream_id;
        vista_llr_sink sink = {compact_from_iq, d};
        ok = vista_upper8_compact(iq, source.samples, pilot_slot, &sink);
    }
    free(iq);
    return finish_replay(d, ok);
}

vista_rx_decoder *vista_rx_decoder_replay_packed(const char *path, vista_rx_on_transport output, void *context) {
    vista_llr_product p = {0};
    if (!path || !vista_llr_load(&p, path)) return NULL;
    /* vista_llr_load validated the whole product, including the common layout
     * and source extent in the profile-1 prefix of every record. */
    const uint8_t *meta = p.data + HEADER_BYTES;
    vista_rx_decoder *d = new_decoder(p.source.first_sample, le32(meta + 16), (int)meta[4] - 1, output, context);
    if (!d) { free(p.data); return NULL; }
    d->stream_id = p.source.stream_id;
    int ok = 1;
    const uint8_t *at = p.data;
    for (unsigned i = 0; ok && i < p.records; ++i) {
        vista_mac_source src;
        int rv, count;
        at = vista_llr_unpack(at, &src, &rv, d->soft, &count);
        ok = decode_grant(d, p.source.first_sample + (unsigned)src.sample, src.mcs, rv, count, NULL);
    }
    free(p.data);
    return finish_replay(d, ok);
}
