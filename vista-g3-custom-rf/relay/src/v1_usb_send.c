/* v1_usb_send.c - direct-cable transport, HOST side (runs on the V1 goggles).
 *
 * With the V1 goggles' USB controller switched to host mode (see scripts/v1_up.sh), the
 * G3 enumerates as a USB device exposing a bulk interface (the FunctionFS function from
 * g3_ffs_recv.c). This tool claims that interface and streams the framed H.264 from stdin
 * straight down the bulk-OUT endpoint to the G3 — no PC in the data path.
 *
 * It talks raw usbfs (USBDEVFS_BULK) so it needs no libusb. Endpoint/interface/device are
 * arguments because the exact bus/dev numbers are assigned at plug-in time; discover them
 * from `ls /sys/bus/usb/devices` once host mode is up (the G3's idVendor is 2ca3).
 *
 * usage: v1_usb_send <busdev> <iface> <ep_out_hex> [chunk]
 *   busdev      /dev/bus/usb/BBB/DDD of the attached G3
 *   iface       bulk interface number to claim (decimal)
 *   ep_out_hex  bulk OUT endpoint address, e.g. 0x01
 *   chunk       max bytes per bulk transfer (default 16384)
 *
 * build (NDK): armv7a-linux-androideabi23-clang -O2 -o v1_usb_send v1_usb_send.c
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <signal.h>
#include <sys/ioctl.h>
#include <linux/usbdevice_fs.h>

static volatile sig_atomic_t g_stop = 0;
static void on_sig(int s){ (void)s; g_stop = 1; }

int main(int argc, char **argv){
	if (argc < 4) { fprintf(stderr,"usage: %s <busdev> <iface> <ep_out_hex> [chunk]\n",argv[0]); return 2; }
	const char *dev = argv[1];
	int iface = (int)strtol(argv[2],0,0);
	unsigned ep = (unsigned)strtoul(argv[3],0,16);
	size_t chunk = (argc > 4) ? (size_t)strtoul(argv[4],0,0) : 16384;
	signal(SIGINT,on_sig); signal(SIGTERM,on_sig); signal(SIGPIPE,SIG_IGN);

	int fd = open(dev, O_RDWR);
	if (fd < 0) { perror("open usbfs dev"); return 1; }
	if (ioctl(fd, USBDEVFS_CLAIMINTERFACE, &iface) < 0) {
		/* try to detach any kernel driver first, then re-claim */
		struct usbdevfs_ioctl c = { .ifno = iface, .ioctl_code = USBDEVFS_DISCONNECT, .data = NULL };
		ioctl(fd, USBDEVFS_IOCTL, &c);
		if (ioctl(fd, USBDEVFS_CLAIMINTERFACE, &iface) < 0) { perror("claim interface"); return 1; }
	}
	fprintf(stderr,"[v1_usb_send] claimed %s iface %d ep 0x%02x chunk %zu\n", dev, iface, ep, chunk);

	uint8_t *buf = malloc(chunk);
	if (!buf) { fprintf(stderr,"oom\n"); return 1; }
	unsigned long long total = 0;
	while (!g_stop) {
		ssize_t r = read(STDIN_FILENO, buf, chunk);
		if (r == 0) { fprintf(stderr,"[v1_usb_send] stdin EOF\n"); break; }
		if (r < 0) { if (errno==EINTR) continue; perror("read stdin"); break; }
		size_t off = 0;
		while (off < (size_t)r && !g_stop) {
			struct usbdevfs_bulktransfer bt;
			memset(&bt,0,sizeof bt);
			bt.ep = ep; bt.len = (unsigned)((size_t)r - off);
			bt.timeout = 2000; bt.data = buf + off;
			int n = ioctl(fd, USBDEVFS_BULK, &bt);
			if (n < 0) { if (errno==EINTR) continue; if (errno==ETIMEDOUT) continue; perror("bulk out"); g_stop=1; break; }
			off += (size_t)n; total += (unsigned)n;
		}
	}
	ioctl(fd, USBDEVFS_RELEASEINTERFACE, &iface);
	close(fd); free(buf);
	fprintf(stderr,"[v1_usb_send] sent %llu bytes\n", total);
	return 0;
}
