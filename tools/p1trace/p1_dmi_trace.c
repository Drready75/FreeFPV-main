/* p1_dmi_trace.c - read-only LD_PRELOAD tracer for DJI "Pigeon"/P1 DMI boundaries.
 *
 * Interposes the libc calls a stock DJI media/modem process uses to move data across the
 * CP<->AP DMI shared-memory boundary, and logs — WITHOUT altering any argument, return value,
 * or timing-visible behavior — enough to answer: which process opens which /dev/dmi_* device,
 * what ioctls it issues (CLAIM/RELEASE packet descriptors), and the exact bytes it reads out of
 * each claimed/mmap'd ring. It copies payloads only; it never writes to the device, never changes
 * a command, and passes every call straight through to the real libc function.
 *
 * Load it via the wtfos modloader preload.d mechanism into the stock process (dji_glasses on the
 * V1 goggles; the camera/transmit service on the Vista). Fully volatile: remove the preload entry
 * and restart the process (or power-cycle) to revert.
 *
 * Config via env:
 *   P1T_OUT    output path prefix (default /data/local/tmp/p1trace)   -> .txt (control) + .bin (payloads)
 *   P1T_CAP    max bytes dumped per read/region record (default 131072)
 *   P1T_MAX    max total payload bytes before dumping stops (default 268435456 = 256 MiB)
 *   P1T_MATCH  substring a device path must contain to be traced (default "dmi_")
 *
 * build: armv7a-linux-androideabi23-clang -O2 -fPIC -shared -o p1_dmi_trace.so p1_dmi_trace.c -ldl
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stdarg.h>
#include <unistd.h>
#include <fcntl.h>
#include <dlfcn.h>
#include <pthread.h>
#include <time.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <sys/uio.h>

/* ---- real libc fn pointers (lazily resolved) ---- */
static int   (*real_open)(const char *, int, ...);
static int   (*real_openat)(int, const char *, int, ...);
static int   (*real_close)(int);
static int   (*real_ioctl)(int, int, ...);
static void *(*real_mmap)(void *, size_t, int, int, int, off_t);
static int   (*real_munmap)(void *, size_t);
static ssize_t (*real_read)(int, void *, size_t);
static ssize_t (*real_readv)(int, const struct iovec *, int);

#define RESOLVE(p, name) do { if (!(p)) *(void **)(&(p)) = dlsym(RTLD_NEXT, name); } while (0)

/* ---- recursion guard (our own logging uses libc; don't trace ourselves) ---- */
static __thread int in_hook;

/* ---- config ---- */
static char  g_out[256];
static size_t g_cap = 131072;
static uint64_t g_max = 268435456ULL;
static char  g_match[32] = "dmi_";

/* ---- state ---- */
static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static int   g_txt = -1, g_bin = -1;
static uint64_t g_written = 0;

#define MAXFD 4096
static char *g_fdname[MAXFD];           /* fd -> traced device path (NULL if untraced) */

#define MAXMAP 256
static struct { void *addr; size_t len; int fd; off_t off; } g_map[MAXMAP];

static uint64_t now_ns(void) {
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + ts.tv_nsec;
}

static void ensure_open(void) {
    if (g_txt >= 0) return;
    RESOLVE(real_open, "open");
    char p[300];
    snprintf(p, sizeof p, "%s.txt", g_out);
    g_txt = real_open ? real_open(p, O_WRONLY | O_CREAT | O_APPEND, 0644) : -1;
    snprintf(p, sizeof p, "%s.bin", g_out);
    g_bin = real_open ? real_open(p, O_WRONLY | O_CREAT | O_APPEND, 0644) : -1;
}

static void logf(const char *fmt, ...) {
    if (g_txt < 0) return;
    char buf[512];
    va_list ap; va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    if (n > 0) { ssize_t w = write(g_txt, buf, (size_t)n); (void)w; }
}

/* dump a payload record: [ 'P1DM' | u32 reclen | u64 ts | u32 pid | u8 namelen | name
 *                          | u32 kind | u32 len | bytes ]  kind: 0=read 1=munmap-region 2=readv */
static void dump_payload(const char *name, uint32_t kind, const void *data, size_t len) {
    if (g_bin < 0 || len == 0) return;
    pthread_mutex_lock(&g_mu);
    if (g_written >= g_max) { pthread_mutex_unlock(&g_mu); return; }
    if (len > g_cap) len = g_cap;
    uint8_t nl = (uint8_t)strnlen(name, 31);
    uint32_t reclen = 8 + 4 + 1 + nl + 4 + 4 + (uint32_t)len;
    uint8_t hdr[64]; size_t o = 0;
    memcpy(hdr + o, "P1DM", 4); o += 4;
    memcpy(hdr + o, &reclen, 4); o += 4;
    uint64_t ts = now_ns(); memcpy(hdr + o, &ts, 8); o += 8;
    uint32_t pid = (uint32_t)getpid(); memcpy(hdr + o, &pid, 4); o += 4;
    hdr[o++] = nl; memcpy(hdr + o, name, nl); o += nl;
    memcpy(hdr + o, &kind, 4); o += 4;
    uint32_t l32 = (uint32_t)len; memcpy(hdr + o, &l32, 4); o += 4;
    ssize_t w1 = write(g_bin, hdr, o); (void)w1;
    ssize_t w2 = write(g_bin, data, len); (void)w2;
    g_written += len;
    pthread_mutex_unlock(&g_mu);
}

__attribute__((constructor))
static void init(void) {
    const char *e;
    if ((e = getenv("P1T_OUT"))) snprintf(g_out, sizeof g_out, "%s", e);
    else snprintf(g_out, sizeof g_out, "/data/local/tmp/p1trace");
    if ((e = getenv("P1T_CAP"))) g_cap = (size_t)strtoull(e, 0, 0);
    if ((e = getenv("P1T_MAX"))) g_max = strtoull(e, 0, 0);
    if ((e = getenv("P1T_MATCH"))) snprintf(g_match, sizeof g_match, "%s", e);
    ensure_open();
    logf("# p1_dmi_trace start pid=%d out=%s cap=%zu match=%s\n", getpid(), g_out, g_cap, g_match);
}

static void track_fd(int fd, const char *path) {
    if (fd < 0 || fd >= MAXFD || !path) return;
    if (!strstr(path, g_match)) return;
    pthread_mutex_lock(&g_mu);
    free(g_fdname[fd]);
    g_fdname[fd] = strdup(path);
    pthread_mutex_unlock(&g_mu);
    logf("%llu OPEN pid=%d fd=%d %s\n", (unsigned long long)now_ns(), getpid(), fd, path);
}

/* ---- interposers ---- */
int open(const char *path, int flags, ...) {
    RESOLVE(real_open, "open");
    mode_t m = 0;
    if (flags & O_CREAT) { va_list ap; va_start(ap, flags); m = (mode_t)va_arg(ap, int); va_end(ap); }
    int fd = real_open(path, flags, m);
    if (!in_hook) { in_hook = 1; track_fd(fd, path); in_hook = 0; }
    return fd;
}

int openat(int dfd, const char *path, int flags, ...) {
    RESOLVE(real_openat, "openat");
    mode_t m = 0;
    if (flags & O_CREAT) { va_list ap; va_start(ap, flags); m = (mode_t)va_arg(ap, int); va_end(ap); }
    int fd = real_openat(dfd, path, flags, m);
    if (!in_hook) { in_hook = 1; track_fd(fd, path); in_hook = 0; }
    return fd;
}

int ioctl(int fd, int req, ...) {
    RESOLVE(real_ioctl, "ioctl");
    void *arg; va_list ap; va_start(ap, req); arg = va_arg(ap, void *); va_end(ap);
    int r = real_ioctl(fd, req, arg);
    if (!in_hook && fd >= 0 && fd < MAXFD && g_fdname[fd]) {
        in_hook = 1;
        /* log the 3 words a bridge_io_pkt {paddr,size,notify} would occupy, if arg is readable */
        uint32_t w[3] = {0, 0, 0};
        if (arg) memcpy(w, arg, sizeof w);
        logf("%llu IOCTL pid=%d fd=%d %s req=0x%x arg0=0x%x arg1=0x%x arg2=0x%x\n",
             (unsigned long long)now_ns(), getpid(), fd, g_fdname[fd], (unsigned)req, w[0], w[1], w[2]);
        in_hook = 0;
    }
    return r;
}

void *mmap(void *addr, size_t len, int prot, int flags, int fd, off_t off) {
    RESOLVE(real_mmap, "mmap");
    void *p = real_mmap(addr, len, prot, flags, fd, off);
    if (!in_hook && p != MAP_FAILED && fd >= 0 && fd < MAXFD && g_fdname[fd]) {
        in_hook = 1;
        pthread_mutex_lock(&g_mu);
        for (int i = 0; i < MAXMAP; i++)
            if (!g_map[i].addr) { g_map[i].addr = p; g_map[i].len = len; g_map[i].fd = fd; g_map[i].off = off; break; }
        pthread_mutex_unlock(&g_mu);
        logf("%llu MMAP  pid=%d fd=%d %s addr=%p len=%zu off=0x%llx\n",
             (unsigned long long)now_ns(), getpid(), fd, g_fdname[fd], p, len, (unsigned long long)off);
        in_hook = 0;
    }
    return p;
}

int munmap(void *addr, size_t len) {
    RESOLVE(real_munmap, "munmap");
    if (!in_hook) {
        in_hook = 1;
        int hit = -1; char name[64] = "";
        pthread_mutex_lock(&g_mu);
        for (int i = 0; i < MAXMAP; i++)
            if (g_map[i].addr == addr) { hit = i;
                if (g_map[i].fd >= 0 && g_map[i].fd < MAXFD && g_fdname[g_map[i].fd])
                    snprintf(name, sizeof name, "%s", g_fdname[g_map[i].fd]);
                g_map[i].addr = 0; break; }
        pthread_mutex_unlock(&g_mu);
        if (hit >= 0 && name[0]) {
            /* snapshot the ring contents right before they go away (read-only copy) */
            dump_payload(name, 1 /*region*/, addr, len);
            logf("%llu UNMAP pid=%d %s addr=%p len=%zu dumped\n",
                 (unsigned long long)now_ns(), getpid(), name, addr, len);
        }
        in_hook = 0;
    }
    return real_munmap(addr, len);
}

ssize_t read(int fd, void *buf, size_t n) {
    RESOLVE(real_read, "read");
    ssize_t r = real_read(fd, buf, n);
    if (!in_hook && r > 0 && fd >= 0 && fd < MAXFD && g_fdname[fd]) {
        in_hook = 1;
        dump_payload(g_fdname[fd], 0 /*read*/, buf, (size_t)r);
        logf("%llu READ  pid=%d fd=%d %s n=%zd\n", (unsigned long long)now_ns(), getpid(), fd, g_fdname[fd], r);
        in_hook = 0;
    }
    return r;
}

ssize_t readv(int fd, const struct iovec *iov, int cnt) {
    RESOLVE(real_readv, "readv");
    ssize_t r = real_readv(fd, iov, cnt);
    if (!in_hook && r > 0 && fd >= 0 && fd < MAXFD && g_fdname[fd]) {
        in_hook = 1;
        size_t left = (size_t)r;
        for (int i = 0; i < cnt && left; i++) {
            size_t take = iov[i].iov_len < left ? iov[i].iov_len : left;
            dump_payload(g_fdname[fd], 2 /*readv*/, iov[i].iov_base, take);
            left -= take;
        }
        logf("%llu READV pid=%d fd=%d %s n=%zd\n", (unsigned long long)now_ns(), getpid(), fd, g_fdname[fd], r);
        in_hook = 0;
    }
    return r;
}

int close(int fd) {
    RESOLVE(real_close, "close");
    if (!in_hook && fd >= 0 && fd < MAXFD && g_fdname[fd]) {
        in_hook = 1;
        pthread_mutex_lock(&g_mu);
        free(g_fdname[fd]); g_fdname[fd] = 0;
        pthread_mutex_unlock(&g_mu);
        in_hook = 0;
    }
    return real_close(fd);
}
