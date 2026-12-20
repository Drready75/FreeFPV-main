/* Standalone receiver diagnostics. One invocation owns one input span. */
#define _POSIX_C_SOURCE 200809L
#include "vista_rx_decoder.h"
#include "vista_rx_producer.h"
#include "vista_rx_live_source.h"

#include <inttypes.h>
#include <fcntl.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <zlib.h>

typedef struct {
    const vista_rx_records *records;
    vista_rx_decode_counts counts;
    unsigned verified_frames;
} replay_run;

static void report_transport(void *context, const vista_rx_transport *t) {
    (void)context;
    printf("{\"event\":\"verified_transport\",\"source\":\"file_replay\",\"sample\":%" PRIu64
           ",\"mcs\":%d,\"rv\":%d,\"bytes\":%d,\"blocks\":%d,\"block_mask\":%u,\"crc24a\":true,"
           "\"payload_crc32\":\"%08lx\",\"first_identical_sample\":%" PRIu64 "}\n",
           t->sample, t->mcs, t->rv, t->bytes, t->blocks, t->block_mask,
           (unsigned long)crc32(0, t->payload, (uInt)t->bytes), t->first_identical_sample);
}

static void report_live_transport(void *context, const vista_rx_transport *t) {
    (void)context;
    printf("{\"event\":\"verified_transport\",\"source\":\"live\",\"sample\":%" PRIu64
           ",\"mcs\":%d,\"rv\":%d,\"bytes\":%d,\"blocks\":%d,\"block_mask\":%u,\"crc24a\":true,"
           "\"payload_crc32\":\"%08lx\",\"first_identical_sample\":%" PRIu64 "}\n",
           t->sample, t->mcs, t->rv, t->bytes, t->blocks, t->block_mask,
           (unsigned long)crc32(0, t->payload, (uInt)t->bytes), t->first_identical_sample);
    fflush(stdout);
}

static int matches_reference(void *context, uint16_t seq, const uint8_t *body, size_t bytes) {
    int directory = *(int *)context;
    char name[16];
    snprintf(name, sizeof(name), "%u.bin", (unsigned)seq);
    int fd = openat(directory, name, O_RDONLY | O_NONBLOCK);
    if (fd < 0) return 0;
    struct stat st;
    int ok = fstat(fd, &st) == 0 && S_ISREG(st.st_mode) && st.st_size == (off_t)bytes;
    uint8_t buffer[4096];
    while (ok && bytes) {
        size_t n = bytes < sizeof(buffer) ? bytes : sizeof(buffer);
        ssize_t got = read(fd, buffer, n);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0 || memcmp(buffer, body, (size_t)got)) { ok = 0; break; }
        body += got;
        bytes -= (size_t)got;
    }
    if (ok) ok = read(fd, buffer, 1) == 0;
    close(fd);
    return ok;
}

/* Publish one complete regular file. A concurrent writer, an existing file,
 * or even a dangling symlink at the destination makes link() fail closed. */
static int publish_annexb(const char *path, const uint8_t *frame, size_t bytes) {
    struct stat st;
    if (lstat(path, &st) == 0) { errno = EEXIST; return 0; }
    if (errno != ENOENT) return 0;
    const char *slash = strrchr(path, '/');
    const char *name = slash ? slash + 1 : path;
    size_t prefix = (size_t)(name - path);
    const char pattern[] = ".vistarx-XXXXXX";
    char *temp = malloc(prefix + sizeof(pattern));
    if (!temp) return 0;
    memcpy(temp, path, prefix);
    memcpy(temp + prefix, pattern, sizeof(pattern));
    if (name[0] == '.') temp[prefix] = '_'; /* temp can never be the requested name */
    int fd = mkstemp(temp);
    if (fd < 0) { free(temp); return 0; }

    int error = 0;
    while (bytes) {
        ssize_t n = write(fd, frame, bytes);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) { error = n < 0 ? errno : EIO; break; }
        frame += (size_t)n;
        bytes -= (size_t)n;
    }
    if (close(fd) < 0 && !error) error = errno;
    if (!error && link(temp, path) < 0) error = errno;
    if (unlink(temp) < 0 && !error) error = errno;
    free(temp);
    if (error) { errno = error; return 0; }
    return 1;
}

/* 1: verified (and published if requested), 0: reference/frame check failed,
 * -1: output I/O error after verification. */
static int verify_reference_frame(replay_run *run, uint16_t first, uint16_t last, const char *directory,
                                  const char *output) {
    int fd = open(directory, O_RDONLY | O_DIRECTORY);
    if (fd < 0) return 0;
    size_t capacity = 0;
    for (unsigned i = 0; i < vista_rx_records_count(run->records); ++i) {
        const vista_rx_record_info *r = vista_rx_records_at(run->records, i);
        int n = vista_record_size(&r->fragments);
        if (n > 0) capacity += (size_t)n;
    }
    size_t count = (size_t)(uint16_t)(last - first) + 1;
    uint8_t *frame = malloc(capacity ? capacity : 1);
    vista_rx_frame_info info;
    int ok = frame && vista_rx_records_frame(run->records, first, count, matches_reference, &fd,
                                              frame, capacity, &info) == VISTA_FRAME_OK;
    close(fd);
    if (ok && output && !publish_annexb(output, frame, info.bytes)) {
        perror("VistaRX: could not publish verified Annex-B file");
        free(frame);
        return -1;
    }
    if (ok) {
        printf("{\"event\":\"verified_frame\",\"source\":\"reference_checked_replay\","
               "\"first_sequence\":%u,\"last_sequence\":%u,\"bytes\":%zu,\"byte_sum\":%" PRIu32
               ",\"frame_crc32\":\"%08lx\"}\n", (unsigned)first, (unsigned)last, info.bytes,
               info.byte_sum, (unsigned long)crc32(0, frame, (uInt)info.bytes));
        ++run->verified_frames;
    }
    free(frame);
    return ok;
}

static void report_records(const replay_run *run) {
    unsigned complete = 0;
    for (unsigned i = 0; i < vista_rx_records_count(run->records); ++i) {
        const vista_rx_record_info *r = vista_rx_records_at(run->records, i);
        const vista_media_record *parts = &r->fragments;
        int size = vista_record_size(parts);
        const char *status = size < 0 ? "conflict" : size == 0 ? "incomplete" : "complete";
        printf("{\"event\":\"channel_1_record\",\"sequence\":%d,\"status\":\"%s\","
               "\"first_sample\":%" PRIu64 ",\"last_new_sample\":%" PRIu64
               ",\"fragment_observations\":%u,\"unique_fragments\":%u",
               parts->sequence, status, r->first.sample, r->last_new.sample, r->observations, r->unique_fragments);
        if (size > 0) {
            uLong crc = 0;
            for (int j = 0; j <= parts->last; ++j) crc = crc32(crc, parts->parts[j], parts->sizes[j]);
            printf(",\"bytes\":%d,\"record_crc32\":\"%08lx\"", size, (unsigned long)crc);
            ++complete;
        }
        puts("}");
    }
    printf("{\"event\":\"replay_complete\",\"grants\":%u,\"verified_transports\":%u,"
           "\"distinct_payloads\":%u,\"complete_records\":%u,\"clear_frames\":%u,\"media_source\":\"%s\"}\n",
           run->counts.grants, run->counts.verified_transports, run->counts.distinct_payloads, complete, run->verified_frames,
           run->verified_frames ? "reference_checked_replay" : "no_trusted_clear_provider");
}

static int sequence_number(const char *s, uint16_t *value) {
    if (!*s || strspn(s, "0123456789") != strlen(s)) return 0;
    errno = 0;
    unsigned long seq = strtoul(s, NULL, 10);
    if (errno || seq > UINT16_MAX) return 0;
    *value = (uint16_t)seq;
    return 1;
}

/* Live decode window: 8 ms.  The consumer only emits a grant whose start is at
 * least VISTA_SPAN_MIN_SAMPLES before the end of the requested span, so a 1 ms
 * span would accept only an offset-0 grant.  8 ms admits grants starting in
 * the first 7 ms and still fits the 32 ms handoff pool. */
#define VISTARX_LIVE_SPAN_SAMPLES (8u * VISTA_SPAN_MIN_SAMPLES)

/* Live mode: feed the platform ring source through the ring-follow producer and
 * request one span at a time from the consumer/decoder.  A span is only
 * published when the whole source interval passed the consumer checks; loss or
 * truncation discards it and advances to the next span.  Without a live source
 * (host build) this keeps the historical no_internal_source answer. */
static int live_mode(unsigned long max_spans) {
    vista_rx_live_source source;
    /* The USB reader can get ahead of the first poll; the producer then starts
     * at the current write cursor and skips a partial block.  Ask for two extra
     * spans so --spans N still yields N spans of data. */
    uint64_t want = max_spans ? (uint64_t)(max_spans + 2) * VISTARX_LIVE_SPAN_SAMPLES : 0;
    if (!vista_rx_live_source_open(&source, want)) {
        puts("{\"receiver\":\"VistaRX\",\"mode\":\"live\",\"status\":\"no_internal_source\",\"clear_frames\":0}");
        return 3;
    }

    vista_rx_handoff *queue = vista_rx_create();
    vista_rx_producer *producer = queue ? vista_rx_producer_create(queue, &source.ring, source.start_tick) : NULL;
    vista_rx_consumer *consumer = queue ? vista_rx_consumer_create(queue) : NULL;
    unsigned long spans_done = 0;
    unsigned complete = 0, losses = 0, truncated = 0;
    unsigned long grants_total = 0, loss_flags = 0;
    unsigned verified = 0;
    int rc = 1;

    if (producer && consumer) {
        const uint32_t span = VISTARX_LIVE_SPAN_SAMPLES;
        uint64_t first = 0;
        vista_rx_decoder *decoder = NULL;
        unsigned pending_loops = 0;
        const char *lane_env = getenv("VISTARX_LANE");
        const char *pilot_env = getenv("VISTARX_PILOT");
        int lane = (lane_env && lane_env[0] == '1') ? 1 : 0;
        int pilot = (pilot_env && pilot_env[0] == '0') ? 0 : 1;
        rc = 0;
        for (;;) {
            if (max_spans && spans_done >= max_spans) break;
            if (vista_rx_producer_poll(producer) < 0) { rc = 1; break; }
            if (!decoder) {
                decoder = vista_rx_decoder_create(first, span, lane, report_live_transport, NULL);
                if (!decoder ||
                    !vista_rx_consumer_begin(consumer, first, span, lane, pilot, vista_rx_decoder_on_grant, decoder)) {
                    rc = 1;
                    break;
                }
            }
            vista_rx_span_info info;
            vista_rx_span_status status = vista_rx_consumer_poll(consumer, 0, &info);
            if (status == VISTA_SPAN_PENDING) {
                /* No progress for ~30 s: stop and report what was received. */
                if (++pending_loops > 30000u) { rc = 0; break; }
                struct timespec nap = {0, 1000000}; /* 1 ms */
                nanosleep(&nap, NULL);
                continue;
            }
            pending_loops = 0;
            grants_total += info.grants;
            if (status == VISTA_SPAN_LOSS) loss_flags |= info.loss_before;
            int ok = vista_rx_decoder_finish(decoder, status, &info);
            if (ok) {
                vista_rx_decode_counts counts = {0};
                if (vista_rx_decoder_records(decoder, &counts)) verified += counts.verified_transports;
            }
            vista_rx_decoder_destroy(decoder);
            decoder = NULL;
            if (status == VISTA_SPAN_COMPLETE) {
                complete += 1;
                spans_done += 1;
                first += span;
                continue;
            }
            if (status == VISTA_SPAN_LOSS) {
                losses += 1;
                spans_done += 1;
                first += span;
                continue;
            }
            if (status == VISTA_SPAN_TRUNCATED) { truncated += 1; spans_done += 1; break; }
            rc = 1; /* VISTA_SPAN_ERROR */
            break;
        }
    }

    printf("{\"event\":\"live_complete\",\"spans\":%lu,\"complete\":%u,\"loss\":%u,\"truncated\":%u,"
           "\"grants\":%lu,\"loss_flags\":%lu,\"verified_transports\":%u,"
           "\"producer_overflows\":%llu,\"producer_dropped\":%llu,"
           "\"clear_frames\":0}\n",
           spans_done, complete, losses, truncated, grants_total, loss_flags, verified,
           (unsigned long long)vista_rx_producer_overflows(producer),
           (unsigned long long)vista_rx_producer_dropped_samples(producer));
    fflush(stdout);
    vista_rx_consumer_destroy(consumer);
    vista_rx_producer_destroy(producer);
    vista_rx_destroy(queue);
    vista_rx_live_source_close(&source);
    return rc;
}

static int usage(void) {
    fputs("Usage: vistarx live [--spans N]\n"
          "       vistarx replay [--g3rx] [--lane 0|1] [--first-slot-pilot] [--verify-frame FIRST LAST REF_DIR [--output-annexb NEW_FILE]] FILE\n"
          "       vistarx replay --packed [--verify-frame FIRST LAST REF_DIR [--output-annexb NEW_FILE]] FILE\n"
          "Default input: one paired S2 file, lane 0, +8 MHz view, second-slot pilot.\n", stderr);
    return 2;
}

int main(int argc, char **argv) {
    if (argc >= 2 && !strcmp(argv[1], "live")) {
        unsigned long spans = 0;
        for (int i = 2; i < argc; i++) {
            if (!strcmp(argv[i], "--spans") && i + 1 < argc) {
                char *end = NULL;
                errno = 0;
                spans = strtoul(argv[++i], &end, 10);
                if (errno || !end || *end || spans == 0) return usage();
            } else return usage();
        }
        return live_mode(spans);
    }
    if (argc < 3 || strcmp(argv[1], "replay")) return usage();
    int lane = 0, explicit_lane = 0, indexed = 0, pilot = 1, packed = 0;
    uint16_t first = 0, last = 0;
    const char *references = NULL;
    const char *output = NULL;
    for (int i = 2; i < argc - 1; ++i) {
        if (!strcmp(argv[i], "--packed")) packed = 1;
        else if (!strcmp(argv[i], "--g3rx")) indexed = 1;
        else if (!strcmp(argv[i], "--first-slot-pilot")) pilot = 0;
        else if (!strcmp(argv[i], "--verify-frame") && i + 3 < argc - 1 && !references) {
            if (!sequence_number(argv[i + 1], &first) || !sequence_number(argv[i + 2], &last)) return usage();
            references = argv[i + 3];
            i += 3;
        } else if (!strcmp(argv[i], "--output-annexb") && i + 1 < argc - 1 && !output) {
            output = argv[++i];
            if (!*output || !strcmp(output, "-")) return usage();
        } else if (!strcmp(argv[i], "--lane") && i + 1 < argc - 1) {
            explicit_lane = 1;
            ++i;
            if (!strcmp(argv[i], "0")) lane = 0;
            else if (!strcmp(argv[i], "1")) lane = 1;
            else return usage();
        } else return usage();
    }
    const char *path = argv[argc - 1];
    if (path[0] == '-' || (output && !references) || (packed && (indexed || explicit_lane || pilot == 0))) return usage();
    vista_rx_decoder *decoder = packed ? vista_rx_decoder_replay_packed(path, report_transport, NULL) :
        vista_rx_decoder_replay_iq(path, lane, indexed, pilot, report_transport, NULL);
    replay_run run = {0};
    run.records = vista_rx_decoder_records(decoder, &run.counts);
    int ok = run.records != NULL;
    int frame_status = 1;
    if (ok) {
        if (references) frame_status = verify_reference_frame(&run, first, last, references, output);
        report_records(&run);
        ok = fflush(stdout) == 0 && !ferror(stdout);
    }
    if (!ok) fputs("VistaRX: replay failed; no completed span.\n", stderr);
    if (!frame_status) fputs("VistaRX: frame did not pass reassembly, clear reference, and trailer checks.\n", stderr);
    vista_rx_decoder_destroy(decoder);
    return ok && frame_status > 0 ? 0 : 1;
}
