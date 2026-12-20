/* procpeek.c - read ranges of another process's virtual memory via /proc/<pid>/mem (root).
 * usage: procpeek <pid> <va_hex> <len> [<va_hex> <len> ...]   -> raw bytes to stdout
 * Read-only. On this kernel /proc/<pid>/mem is only readable by a tracer, so we
 * PTRACE_SEIZE the target (non-stopping, no signal, fully reversible) then DETACH. */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/ptrace.h>
#include <sys/wait.h>

/* bionic <sys/ptrace.h> may omit these; ABI values are stable on ARM Linux. */
#ifndef PTRACE_SEIZE
#define PTRACE_SEIZE 0x4206
#endif
#ifndef PTRACE_ATTACH
#define PTRACE_ATTACH 16
#endif
#ifndef PTRACE_DETACH
#define PTRACE_DETACH 17
#endif

int main(int argc, char **argv) {
    if (argc < 4 || (argc % 2) != 0) { fprintf(stderr, "usage: %s <pid> <va> <len> [...]\n", argv[0]); return 2; }
    int pid = atoi(argv[1]);

    int mode = 0; /* 0=none 1=seize 2=attach */
    if (ptrace((int)PTRACE_SEIZE, pid, 0, 0) == 0) {
        mode = 1;
    } else {
        int se = errno;
        if (ptrace((int)PTRACE_ATTACH, pid, 0, 0) == 0) {
            int st; waitpid(pid, &st, 0); mode = 2;
        } else {
            fprintf(stderr, "seize errno=%d attach errno=%d (continuing, pread may fail)\n", se, errno);
        }
    }

    char path[64]; snprintf(path, sizeof path, "/proc/%d/mem", pid);
    int fd = open(path, O_RDONLY);
    if (fd < 0) { perror("open mem"); if (mode) ptrace((int)PTRACE_DETACH, pid, 0, 0); return 1; }

    for (int i = 2; i + 1 < argc; i += 2) {
        uint64_t va = strtoull(argv[i], 0, 16);
        size_t len = strtoull(argv[i+1], 0, 0);
        char *buf = malloc(len);
        if (!buf) { fprintf(stderr, "oom %zu\n", len); break; }
        ssize_t n = pread(fd, buf, len, (off_t)va);
        if (n < 0) { fprintf(stderr, "pread va=0x%llx len=%zu errno=%d\n", (unsigned long long)va, len, errno); }
        else { ssize_t w = write(1, buf, n); (void)w; fprintf(stderr, "va=0x%llx got %zd/%zu\n", (unsigned long long)va, n, len); }
        free(buf);
    }
    close(fd);
    if (mode) ptrace((int)PTRACE_DETACH, pid, 0, 0);
    return 0;
}
