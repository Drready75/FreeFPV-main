/* dvtap.c - DJI DMI video tap for V1 goggles (Pigeon/P1).
 *
 * Replicates the msp-osd "recorder" media path: open the DMI media-control and
 * video-transfer char devices, start the ground "store" (DVR) stream, then
 * claim/mmap/release bridge IO packets in a loop, writing each frame's payload
 * to an output file. The store stream is the encoded H.264 elementary stream
 * the goggles would normally persist to the SD card. On V1 that payload may be
 * AES-256-CTR ciphertext (decrypt offline with the recovered br_key).
 *
 * Read-only w.r.t. the device filesystem; it only drives the media command bus
 * and reads shared DMA packets. Does not touch /system or any flash partition.
 *
 * usage: dvtap <out.bin> [max_frames] [cmd_id]
 *   out.bin     output file for concatenated frame payloads
 *   max_frames  stop after N frames (default: run until SIGINT)
 *   cmd_id      start command (default 102 = GND_STO_START; 0 = GND_LV_START)
 *
 * build (NDK): armv7a-linux-androideabi23-clang -O2 -static -o dvtap dvtap.c
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>
#include <fcntl.h>
#include <signal.h>
#include <time.h>
#include <sys/ioctl.h>
#include <sys/mman.h>

#define MEDIA_CONTROL_PATH "/dev/dmi_media_control"
#define MEDIA_VIDEO_PATH   "/dev/dmi_media_video"

#define CLAIM_BRIDGE_IO_PKT   0x800c4207u
#define RELEASE_BRIDGE_IO_PKT 0x400c4208u

#define CMD_GND_LV_START   0
#define CMD_GND_LV_STOP    1
#define CMD_GND_STO_START  102
#define CMD_GND_STO_STOP   103

/* 16-byte control message written to the media-control channel. */
struct media_apcp_cmd {
	int8_t   magic[4];   /* "mdia" */
	uint32_t cmd_id;
	uint32_t param1;     /* CLOCK_MONOTONIC tv_sec */
	uint32_t param2;
};

/* 12-byte bridge packet descriptor exchanged via ioctl. */
struct bridge_io_pkt {
	uint32_t paddr;
	uint32_t size;
	uint32_t notify;
};

/* Packet header fields (byte offsets within the claimed packet buffer). */
#define H_MSGTYPE   0x08   /* 1 = begin, 3 = end, else = frame        */
#define H_DATAOFF   0x0c   /* payload offset relative to packet base  */
#define H_FRAMELEN  0x10   /* payload length in bytes                 */
#define H_FRAMECTR  0x18   /* frame counter                           */

static volatile sig_atomic_t g_stop = 0;
static void on_sigint(int s) { (void)s; g_stop = 1; }

static int send_cmd(int ctl_fd, uint32_t cmd_id)
{
	struct media_apcp_cmd c;
	struct timespec ts;
	memset(&c, 0, sizeof c);
	c.magic[0] = 'm'; c.magic[1] = 'd'; c.magic[2] = 'i'; c.magic[3] = 'a';
	c.cmd_id = cmd_id;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	c.param1 = (uint32_t)ts.tv_sec;
	ssize_t n = write(ctl_fd, &c, sizeof c);
	fprintf(stderr, "[dvtap] sent cmd %u -> write()=%zd\n", cmd_id, n);
	return (n == (ssize_t)sizeof c) ? 0 : -1;
}

int main(int argc, char **argv)
{
	if (argc < 2) {
		fprintf(stderr, "usage: %s <out.bin> [max_frames] [cmd_id]\n", argv[0]);
		return 2;
	}
	const char *out_path = argv[1];
	long max_frames = (argc > 2) ? strtol(argv[2], NULL, 0) : 0;
	uint32_t start_cmd = (argc > 3) ? (uint32_t)strtoul(argv[3], NULL, 0)
	                                : CMD_GND_STO_START;
	uint32_t stop_cmd;
	if (start_cmd == CMD_GND_LV_START) stop_cmd = CMD_GND_LV_STOP;
	else if (start_cmd == 2u) stop_cmd = 3u; /* UAV live-view mirror */
	else stop_cmd = CMD_GND_STO_STOP;

	signal(SIGINT, on_sigint);
	signal(SIGTERM, on_sigint);

	/* Control channel may be held exclusively by dji_glasses. If so, it has
	 * already issued the live-view start, so we can tap the transfer channel
	 * passively without sending any command of our own. */
	int ctl_fd = open(MEDIA_CONTROL_PATH, O_RDWR);
	if (ctl_fd < 0) {
		perror("open media_control (continuing in passive tap mode)");
		ctl_fd = -1;
	}
	const char *vid_path = getenv("DVTAP_DEV");
	if (!vid_path || !*vid_path) vid_path = MEDIA_VIDEO_PATH;
	int vid_fd = open(vid_path, O_RDWR);
	if (vid_fd < 0) { vid_fd = open(vid_path, O_RDONLY); }
	if (vid_fd < 0) { perror("open video dev"); return 1; }
	fprintf(stderr, "[dvtap] tap device = %s\n", vid_path);

	FILE *out = fopen(out_path, "wb");
	if (!out) { perror("fopen out"); return 1; }

	/* Optional: dump each packet's header bytes (everything before dataoff)
	 * to a sidecar file for offline analysis (codec config / counters). */
	FILE *hdr = NULL;
	const char *hdr_path = getenv("DVTAP_HDR");
	if (hdr_path && *hdr_path) { hdr = fopen(hdr_path, "wb"); }
	FILE *meta = NULL;  /* begin/config packet */
	const char *meta_path = getenv("DVTAP_META");
	if (meta_path && *meta_path) { meta = fopen(meta_path, "wb"); }

	long page = sysconf(_SC_PAGESIZE);
	if (page <= 0) page = 4096;

	if (ctl_fd >= 0) {
		if (send_cmd(ctl_fd, start_cmd) != 0)
			fprintf(stderr, "[dvtap] warning: start cmd short write\n");
	} else {
		fprintf(stderr, "[dvtap] passive mode: no control channel, tapping existing stream\n");
	}

	fprintf(stderr, "[dvtap] tapping %s (start=%u stop=%u); Ctrl-C to stop\n",
	        MEDIA_VIDEO_PATH, start_cmd, stop_cmd);

	long frames = 0, begins = 0, ends = 0, empty = 0;
	uint64_t bytes = 0;

	while (!g_stop) {
		struct bridge_io_pkt pkt;
		memset(&pkt, 0, sizeof pkt);
		if (ioctl(vid_fd, CLAIM_BRIDGE_IO_PKT, &pkt) < 0) {
			if (g_stop) break;
			if (++empty > 2000) { fprintf(stderr, "[dvtap] no packets (2000 EAGAIN)\n"); break; }
			usleep(1500);
			continue;
		}
		if (pkt.size == 0) { ioctl(vid_fd, RELEASE_BRIDGE_IO_PKT, &pkt); usleep(1500); continue; }

		uint32_t aligned = pkt.paddr & ~(uint32_t)(page - 1);
		uint32_t slack = pkt.paddr - aligned;
		size_t map_len = (size_t)slack + pkt.size;

		uint8_t *m = mmap(NULL, map_len, PROT_READ | PROT_WRITE, MAP_SHARED,
		                  vid_fd, (off_t)aligned);
		if (m == MAP_FAILED) {
			perror("mmap");
			ioctl(vid_fd, RELEASE_BRIDGE_IO_PKT, &pkt);
			usleep(1500);
			continue;
		}
		uint8_t *base = m + slack;

		uint32_t msgtype  = *(volatile uint32_t *)(base + H_MSGTYPE);
		uint32_t dataoff  = *(volatile uint32_t *)(base + H_DATAOFF);
		uint32_t framelen = *(volatile uint32_t *)(base + H_FRAMELEN);
		uint32_t framectr = *(volatile uint32_t *)(base + H_FRAMECTR);

		if (msgtype == 1) {
			begins++;
			/* begin packet carries codec config (SPS/PPS). Dump it whole. */
			if (meta) {
				size_t n = ((size_t)dataoff + framelen <= map_len && framelen) ? dataoff + framelen : pkt.size;
				if (n > map_len) n = map_len;
				fwrite(base, 1, n, meta);
				fprintf(stderr, "[dvtap] BEGIN pkt dumped %zu bytes (dataoff=%u len=%u)\n", n, dataoff, framelen);
			}
		} else if (msgtype == 3) {
			ends++;
		} else {
			/* frame: payload is framelen bytes at base+dataoff */
			if ((size_t)dataoff + framelen <= map_len && framelen > 0) {
				if (hdr && dataoff > 0 && dataoff <= map_len)
					fwrite(base, 1, dataoff, hdr);
				fwrite(base + dataoff, 1, framelen, out);
				bytes += framelen;
				if (frames < 8 || (frames % 100) == 0)
					fprintf(stderr, "[dvtap] frame %ld ctr=%u len=%u off=%u\n",
					        frames, framectr, framelen, dataoff);
				frames++;
			} else {
				fprintf(stderr, "[dvtap] bad frame hdr: off=%u len=%u maplen=%zu\n",
				        dataoff, framelen, map_len);
			}
		}

		munmap(m, map_len);
		ioctl(vid_fd, RELEASE_BRIDGE_IO_PKT, &pkt);
		empty = 0;

		if (max_frames && frames >= max_frames) break;
		usleep(1500);
	}

	if (ctl_fd >= 0) { send_cmd(ctl_fd, stop_cmd); close(ctl_fd); }
	fclose(out);
	if (hdr) fclose(hdr);
	if (meta) fclose(meta);
	close(vid_fd);

	fprintf(stderr, "[dvtap] done: %ld frames, %llu bytes, begins=%ld ends=%ld -> %s\n",
	        frames, (unsigned long long)bytes, begins, ends, out_path);
	return 0;
}
