/* G3 / E3T live source adapter for `vistarx live` (phase 4).
 *
 * Opens the Sparrow2 C5 USB interface 10 (2ca3:1020; bulk OUT 0x0b, bulk IN
 * 0x8b), sends CMD_IQ_STREAM_RAW (13) and copies the returned paired int16
 * sample bytes into a local circular ring.  vista_rx_producer follows the
 * write cursor into that ring.
 *
 * The usbfs framing and constants follow ref/OpenDJI/sdr/s2_usb3_ctl.c.  This
 * is a read-only capture path: it does not tune, write registers or touch the
 * radio configuration; the operator sets tune/bw beforehand with s2_usb3_ctl.
 *
 * Bandwidth note: USB sustains about 25.5 MB/s while raw 20 MHz is 245.76 MB/s,
 * so this adapter validates the chain and measures throughput; it cannot
 * deliver real-time raw video.
 */
#define _GNU_SOURCE
#include "vista_rx_live_source.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

/* usbfs ioctls and framing (generic arm64 encoding; same as s2_usb3_ctl.c). */
#define USBDEVFS_BULK              0xc0185502UL
#define USBDEVFS_CLAIMINTERFACE    0x8004550fUL
#define USBDEVFS_RELEASEINTERFACE  0x80045510UL

struct usbdevfs_bulktransfer {
    uint32_t ep;
    uint32_t len;
    uint32_t timeout;
    uint32_t _pad;
    void *data;
};

struct odji_req {
    uint32_t magic, cmd, a0, a1, a2, a3;
} __attribute__((packed));

struct odji_rsp {
    uint32_t magic, cmd, status, len;
} __attribute__((packed));

#define ODJI_VID   0x2ca3u
#define ODJI_PID   0x1020u
#define ODJI_IFACE 10u
#define ODJI_EP_OUT 0x0bu
#define ODJI_EP_IN  0x8bu
#define ODJI_MAGIC  0x494a444fu
#define CMD_IQ_STREAM_RAW 13u

#define LIVE_RING_BYTES    (8u * 1024u * 1024u) /* 8 MiB, 34 x 1 ms blocks */
#define LIVE_READ_CHUNK    65536u
#define LIVE_DEFAULT_BYTES 0x10000000u          /* 256 MiB when no --spans */

struct g3_live_state {
    int fd;
    uint8_t *ring;
    pthread_t thread;
    int thread_started;
    volatile int stop;
    volatile int failed;
    volatile uint32_t write_cursor; /* ring offset of the next write */
    uint64_t written;               /* absolute stream bytes (writer only) */
    uint64_t remaining;             /* USB bytes still to read */
    uint64_t start_tick;
    uint32_t ticks_per_second;
    uint32_t stream_id;
    uint32_t clock_id;
};

static struct g3_live_state g_live;

static int read_text(const char *path, char *buf, size_t cap) {
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t n = read(fd, buf, cap - 1);
    close(fd);
    if (n < 0) return -1;
    buf[n] = 0;
    return 0;
}

static int find_sparrow2(char *path, size_t cap) {
    DIR *d = opendir("/sys/bus/usb/devices");
    if (!d) return 0;
    struct dirent *de;
    int found = 0;
    while ((de = readdir(d)) != NULL) {
        const char *name = de->d_name;
        if (name[0] == '.') continue;
        char p[512], buf[64];
        unsigned long vid, pid, bus, dev;
        snprintf(p, sizeof(p), "/sys/bus/usb/devices/%s/idVendor", name);
        if (read_text(p, buf, sizeof(buf)) != 0) continue;
        vid = strtoul(buf, NULL, 16);
        if (vid != ODJI_VID) continue;
        snprintf(p, sizeof(p), "/sys/bus/usb/devices/%s/idProduct", name);
        if (read_text(p, buf, sizeof(buf)) != 0) continue;
        pid = strtoul(buf, NULL, 16);
        if (pid != ODJI_PID) continue;
        snprintf(p, sizeof(p), "/sys/bus/usb/devices/%s/busnum", name);
        if (read_text(p, buf, sizeof(buf)) != 0) continue;
        bus = strtoul(buf, NULL, 10);
        snprintf(p, sizeof(p), "/sys/bus/usb/devices/%s/devnum", name);
        if (read_text(p, buf, sizeof(buf)) != 0) continue;
        dev = strtoul(buf, NULL, 10);
        snprintf(path, cap, "/dev/bus/usb/%03lu/%03lu", bus, dev);
        found = 1;
        break;
    }
    closedir(d);
    return found;
}

static int bulk_xfer(int fd, uint32_t ep, void *buf, uint32_t len, uint32_t timeout_ms) {
    struct usbdevfs_bulktransfer bt;
    memset(&bt, 0, sizeof(bt));
    bt.ep = ep;
    bt.len = len;
    bt.timeout = timeout_ms;
    bt.data = buf;
    return ioctl(fd, USBDEVFS_BULK, &bt);
}

static uint64_t now_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static int stream_start(int fd, uint32_t total_bytes, uint32_t ant_mask, uint32_t bw, uint32_t tap,
                        struct odji_rsp *rsp) {
    struct odji_req req = { ODJI_MAGIC, CMD_IQ_STREAM_RAW, total_bytes, ant_mask, bw, tap };
    int n = bulk_xfer(fd, ODJI_EP_OUT, &req, (uint32_t)sizeof(req), 3000);
    if (n != (int)sizeof(req)) return -1;

    size_t got = 0;
    int timeouts = 0;
    while (got < sizeof(*rsp)) {
        int r = bulk_xfer(fd, ODJI_EP_IN, (uint8_t *)rsp + got,
                          (uint32_t)(sizeof(*rsp) - got), 5000);
        if (r < 0) {
            if (errno == ETIMEDOUT && ++timeouts < 10) continue;
            return -1;
        }
        if (r == 0) continue;
        got += (size_t)r;
    }
    if (rsp->magic != ODJI_MAGIC || rsp->cmd != CMD_IQ_STREAM_RAW || rsp->len == 0) return -1;
    return 0;
}

static void ring_put(struct g3_live_state *s, const uint8_t *src, size_t n) {
    size_t off = (size_t)(s->written % LIVE_RING_BYTES);
    size_t first = LIVE_RING_BYTES - off;
    if (first > n) first = n;
    memcpy(s->ring + off, src, first);
    if (first < n) memcpy(s->ring, src + first, n - first);
    s->written += (uint64_t)n;
    /* Publish the new write position after the payload bytes are visible. */
    __atomic_store_n(&s->write_cursor, (uint32_t)(s->written % LIVE_RING_BYTES), __ATOMIC_RELEASE);
}

static void *g3_reader(void *arg) {
    struct g3_live_state *s = (struct g3_live_state *)arg;
    uint8_t *buf = (uint8_t *)malloc(LIVE_READ_CHUNK);
    if (!buf) {
        s->failed = 1;
        return NULL;
    }
    int first = 1;
    int timeouts = 0;
    while (!s->stop && s->remaining > 0) {
        uint32_t want = s->remaining < LIVE_READ_CHUNK ? (uint32_t)s->remaining : LIVE_READ_CHUNK;
        int n = bulk_xfer(s->fd, ODJI_EP_IN, buf, want, 500);
        if (n < 0) {
            if (errno == ETIMEDOUT) {
                if (++timeouts == 1) fputs("g3 source: bulk IN timeout (waiting for data)\n", stderr);
                continue;
            }
            fprintf(stderr, "g3 source: bulk IN error: %s\n", strerror(errno));
            s->failed = 1;
            break;
        }
        if (n == 0) continue;
        ring_put(s, buf, (size_t)n);
        s->remaining -= (uint64_t)n;
        if (first) {
            fprintf(stderr, "g3 source: first bulk read %d bytes\n", n);
            first = 0;
        }
    }
    free(buf);
    fprintf(stderr, "g3 source: reader exit written=%llu remaining=%llu failed=%d\n",
            (unsigned long long)s->written, (unsigned long long)s->remaining, s->failed);
    return NULL;
}

int vista_rx_live_source_open(vista_rx_live_source *out, uint64_t want_samples) {
    if (!out) return 0;
    memset(out, 0, sizeof(*out));
    memset(&g_live, 0, sizeof(g_live));
    g_live.fd = -1;

    char devpath[128];
    if (!find_sparrow2(devpath, sizeof(devpath))) {
        fputs("g3 source: 2ca3:1020 not found in /sys/bus/usb/devices\n", stderr);
        return 0;
    }
    int fd = open(devpath, O_RDWR | O_CLOEXEC);
    if (fd < 0) {
        fprintf(stderr, "g3 source: open %s: %s\n", devpath, strerror(errno));
        return 0;
    }
    unsigned iface = ODJI_IFACE;
    if (ioctl(fd, USBDEVFS_CLAIMINTERFACE, &iface) < 0) {
        fprintf(stderr, "g3 source: CLAIMINTERFACE(10): %s\n", strerror(errno));
        close(fd);
        return 0;
    }

    uint8_t *ring = (uint8_t *)calloc(1, LIVE_RING_BYTES);
    if (!ring) {
        ioctl(fd, USBDEVFS_RELEASEINTERFACE, &iface);
        close(fd);
        return 0;
    }

    uint32_t total = LIVE_DEFAULT_BYTES;
    if (want_samples) {
        uint64_t bytes = want_samples * VISTA_RX_SAMPLE_BYTES;
        total = bytes > 0xffffffffull ? 0xffffffffu : (uint32_t)bytes;
    }
    uint32_t ant = 0x0cu; /* ANT2+ANT3 pair; override with VISTARX_ANT (hex) */
    const char *env = getenv("VISTARX_ANT");
    if (env && *env) ant = (uint32_t)strtoul(env, NULL, 16);
    uint32_t bw = 0u; /* 0 = keep the current bandwidth */
    env = getenv("VISTARX_BW");
    if (env && *env) bw = (uint32_t)strtoul(env, NULL, 10);
    uint32_t tap = 1u; /* post-filter */
    env = getenv("VISTARX_TAP");
    if (env && *env) tap = (uint32_t)strtoul(env, NULL, 10);

    struct odji_rsp rsp;
    if (stream_start(fd, total, ant, bw, tap, &rsp) != 0) {
        fputs("g3 source: CMD_IQ_STREAM_RAW failed or bad reply\n", stderr);
        ioctl(fd, USBDEVFS_RELEASEINTERFACE, &iface);
        close(fd);
        free(ring);
        return 0;
    }
    fprintf(stderr, "g3 source: %s ring=%u want=%llu bytes reply_len=%u\n",
            devpath, (unsigned)LIVE_RING_BYTES, (unsigned long long)want_samples,
            (unsigned)rsp.len);

    g_live.fd = fd;
    g_live.ring = ring;
    g_live.remaining = rsp.len;
    g_live.ticks_per_second = 1000000000u; /* CLOCK_MONOTONIC nanoseconds */
    g_live.clock_id = 1u;
    g_live.stream_id = 1u;
    g_live.start_tick = now_ns();
    g_live.stop = 0;
    g_live.failed = 0;
    g_live.write_cursor = 0;
    g_live.written = 0;

    if (pthread_create(&g_live.thread, NULL, g3_reader, &g_live) != 0) {
        ioctl(fd, USBDEVFS_RELEASEINTERFACE, &iface);
        close(fd);
        free(ring);
        g_live.fd = -1;
        g_live.ring = NULL;
        return 0;
    }
    g_live.thread_started = 1;

    out->ring.ring = ring;
    out->ring.write_cursor = &g_live.write_cursor;
    out->ring.ring_addr = 0;
    out->ring.ring_bytes = LIVE_RING_BYTES;
    out->ring.max_block_samples = VISTA_RX_MAX_BLOCK_SAMPLES;
    out->ring.stream_id = g_live.stream_id;
    out->ring.clock_id = g_live.clock_id;
    out->ring.ticks_per_second = g_live.ticks_per_second;
    out->start_tick = g_live.start_tick;
    out->adapter = &g_live;
    return 1;
}

void vista_rx_live_source_close(vista_rx_live_source *source) {
    struct g3_live_state *s = source ? (struct g3_live_state *)source->adapter : NULL;
    if (!s) return;
    /* Let the USB reader finish the requested stream before releasing the
     * interface: stopping mid-transfer leaves the hook's USB endpoint wedged
     * (the next commands time out).  Bounded wait. */
    for (int i = 0; i < 2000 && s->thread_started && s->remaining > 0; ++i) {
        struct timespec nap = {0, 1000000};
        nanosleep(&nap, NULL);
    }
    s->stop = 1;
    if (s->thread_started) {
        pthread_join(s->thread, NULL);
        s->thread_started = 0;
    }
    if (s->fd >= 0) {
        unsigned iface = ODJI_IFACE;
        ioctl(s->fd, USBDEVFS_RELEASEINTERFACE, &iface);
        close(s->fd);
        s->fd = -1;
    }
    free(s->ring);
    s->ring = NULL;
    source->adapter = NULL;
}
