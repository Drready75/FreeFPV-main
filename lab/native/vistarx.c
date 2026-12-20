/* Standalone receiver diagnostics. One invocation owns one input span. */
#define _POSIX_C_SOURCE 200809L
#include "vista_rx_decoder.h"

#include <inttypes.h>
#include <fcntl.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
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

static int usage(void) {
    fputs("Usage: vistarx live\n"
          "       vistarx replay [--g3rx] [--lane 0|1] [--first-slot-pilot] [--verify-frame FIRST LAST REF_DIR [--output-annexb NEW_FILE]] FILE\n"
          "       vistarx replay --packed [--verify-frame FIRST LAST REF_DIR [--output-annexb NEW_FILE]] FILE\n"
          "Default input: one paired S2 file, lane 0, +8 MHz view, second-slot pilot.\n", stderr);
    return 2;
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "live")) {
        puts("{\"receiver\":\"VistaRX\",\"mode\":\"live\",\"status\":\"no_internal_source\",\"clear_frames\":0}");
        return 3;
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
