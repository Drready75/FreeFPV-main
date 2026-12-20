#include "vista_rx_consumer.h"
#include "vista_llr.h"

#include <stdlib.h>

struct vista_rx_consumer {
    vista_rx_handoff *queue;
    vista_rx_block block;
    uint32_t offset;             /* first unused sample in the scratch block */
    uint8_t scratch[VISTA_RX_MAX_BLOCK_SAMPLES * VISTA_RX_SAMPLE_BYTES];

    double complex *iq;          /* non-NULL while a request is active */
    vista_rx_span_info span;
    vista_rx_event *events;      /* contributing block stamps in FIFO order */
    uint32_t event_capacity, grant_block;
    int lane, pilot_slot, last_grant_offset;
    vista_rx_on_grant callback;
    void *context;
};

vista_rx_consumer *vista_rx_consumer_create(vista_rx_handoff *queue) {
    if (!queue) return NULL;
    vista_rx_consumer *c = calloc(1, sizeof(*c));
    if (c) c->queue = queue;
    return c;
}

void vista_rx_consumer_destroy(vista_rx_consumer *c) {
    if (!c) return;
    free(c->iq);
    free(c->events);
    free(c);
}

int vista_rx_consumer_begin(vista_rx_consumer *c, uint64_t first, uint32_t samples,
                            int lane, int pilot_slot, vista_rx_on_grant callback, void *context) {
    if (!c || c->iq || !callback || samples < VISTA_SPAN_MIN_SAMPLES ||
        samples > VISTA_SPAN_MAX_SAMPLES || first > UINT64_MAX - samples ||
        (lane != 0 && lane != 1) || (pilot_slot != 0 && pilot_slot != 1)) return 0;

    c->iq = malloc(samples * sizeof(*c->iq));
    if (!c->iq) return 0;
    c->span = (vista_rx_span_info){.first_sample = first, .samples = samples};
    c->lane = lane;
    c->pilot_slot = pilot_slot;
    c->callback = callback;
    c->context = context;
    c->grant_block = 0;
    c->last_grant_offset = -1;
    return 1;
}

static int copy_samples(vista_rx_consumer *c, uint32_t offset, uint32_t count) {
    vista_rx_span_info *span = &c->span;
    if (span->blocks == c->event_capacity) {
        uint32_t capacity = c->event_capacity ? 2 * c->event_capacity : 32;
        if (capacity > span->samples) capacity = span->samples;
        vista_rx_event *events = realloc(c->events, capacity * sizeof(*events));
        if (!events) return 0;
        c->events = events;
        c->event_capacity = capacity;
    }
    c->events[span->blocks++] = c->block.event;
    span->last_block = c->block.event;
    if (!span->copied) span->first_block = c->block.event;

    const uint8_t *input = c->scratch + offset * VISTA_RX_SAMPLE_BYTES;
    for (uint32_t i = 0; i < count; ++i) {
        const uint8_t *word = input + i * VISTA_RX_SAMPLE_BYTES + 4 * c->lane;
        int16_t re = (int16_t)(word[0] | word[1] << 8);
        int16_t im = (int16_t)(word[2] | word[3] << 8);
        c->iq[span->copied + i] = (re + _Complex_I * im) / 32768.;
    }
    span->copied += count;
    c->offset = offset + count;
    return 1;
}

static int emit_grant(void *context, vista_mac_source src, int rv, unsigned present,
                      const float *soft, int count) {
    vista_rx_consumer *c = context;
    if (src.sample <= c->last_grant_offset || (unsigned)src.sample > c->span.samples - VISTA_SPAN_MIN_SAMPLES) return 0;
    uint8_t labels[VISTA_MAX_LLRS / 4];
    if (!vista_llr_pack(labels, sizeof(labels), src, rv, present, soft, count)) return 0;

    uint64_t first = c->span.first_sample + (unsigned)src.sample;
    while (c->grant_block + 1 < c->span.blocks && c->events[c->grant_block + 1].first_sample <= first)
        ++c->grant_block;
    vista_rx_compact_grant grant = {
        .first_sample = first, .source_block = c->events[c->grant_block], .lane = c->lane,
        .mcs = src.mcs, .rv = rv, .present_rows = present, .llr_count = count, .labels = labels
    };
    c->last_grant_offset = src.sample;
    ++c->span.grants;
    c->callback(c->context, &c->span, &grant);
    return 1;
}

static vista_rx_span_status drain(vista_rx_consumer *c, int source_stopped) {
    vista_rx_span_info *span = &c->span;
    const vista_rx_event *event = &c->block.event;
    while (span->copied < span->samples) {
        if (c->offset == event->sample_count) {
            vista_rx_result r = vista_rx_take(c->queue, &c->block, c->scratch, sizeof(c->scratch));
            if (r == VISTA_RX_AWAITING_SOURCE || r == VISTA_RX_EMPTY)
                return source_stopped ? VISTA_SPAN_TRUNCATED : VISTA_SPAN_PENDING;
            if (r != VISTA_RX_OK) return VISTA_SPAN_ERROR;
            c->offset = 0;
        }

        uint64_t wanted = span->first_sample + span->copied;
        if (event->first_sample + event->sample_count <= wanted) {
            c->offset = event->sample_count;
            continue;
        }
        /* Queue identity fixes the epoch. take() supplies source, sequence,
         * sample and queue loss before this block. Don't smear cumulative
         * producer counters (possibly well ahead of us) onto this interval. */
        if (event->first_sample + c->offset > wanted || (span->copied && c->block.loss_before) ||
            (c->block.loss_before & VISTA_RX_CLOCK_DISCONTINUITY)) {
            span->loss_before = c->block.loss_before;
            return VISTA_SPAN_LOSS;
        }
        uint32_t offset = (uint32_t)(wanted - event->first_sample);
        uint32_t count = event->sample_count - offset;
        if (count > span->samples - span->copied) count = span->samples - span->copied;
        if (!copy_samples(c, offset, count)) return VISTA_SPAN_ERROR;
    }

    vista_llr_sink sink = {emit_grant, c};
    return vista_upper8_compact(c->iq, (int)span->samples, c->pilot_slot, &sink)
        ? VISTA_SPAN_COMPLETE : VISTA_SPAN_ERROR;
}

vista_rx_span_status vista_rx_consumer_poll(vista_rx_consumer *c, int source_stopped,
                                           vista_rx_span_info *info) {
    if (!c || !c->iq) return VISTA_SPAN_ERROR;
    vista_rx_span_status status = drain(c, source_stopped);
    if (info) *info = c->span;
    if (status != VISTA_SPAN_PENDING) {
        free(c->iq);
        c->iq = NULL;
    }
    return status;
}
