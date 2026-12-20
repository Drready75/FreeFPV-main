/* g3_ffs_recv.c - direct-cable transport, DEVICE side (runs on the Goggles 3).
 *
 * The G3 stays a USB device. This registers a FunctionFS function with a single bulk-OUT
 * endpoint, then copies everything the host (the V1 goggles, see v1_usb_send.c) pushes down
 * that endpoint to stdout — which the launcher pipes into the g3_sink FIFO. A bulk-IN
 * endpoint is also declared for an optional ping back-channel (unused by default).
 *
 * The FunctionFS mount + gadget wiring is done by scripts/g3_up.sh; this program only owns
 * the endpoints. Standard FunctionFS boilerplate (descriptors + strings on ep0), no vendor
 * code reused.
 *
 * usage: g3_ffs_recv <ffs_mount_dir>
 *   ffs_mount_dir  directory where functionfs is mounted (ep0, ep1, ep2 appear here)
 *
 * build (NDK): armv7a-linux-androideabi23-clang -O2 -o g3_ffs_recv g3_ffs_recv.c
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
#include <endian.h>
#include <sys/types.h>
#include <linux/usb/functionfs.h>

static volatile sig_atomic_t g_stop = 0;
static void on_sig(int s){ (void)s; g_stop = 1; }

#define VST(x) ((__u8)(x)), ((__u8)((x) >> 8))

/* bulk OUT (host->device) ep1, bulk IN (device->host) ep2 */
static const struct {
	struct usb_functionfs_descs_head_v2 header;
	__le32 fs_count, hs_count;
	struct { struct usb_interface_descriptor intf; struct usb_endpoint_descriptor_no_audio out, in; } __attribute__((packed)) fs, hs;
} __attribute__((packed)) descriptors = {
	.header = {
		.magic  = htole32(FUNCTIONFS_DESCRIPTORS_MAGIC_V2),
		.length = htole32(sizeof descriptors),
		.flags  = htole32(FUNCTIONFS_HAS_FS_DESC | FUNCTIONFS_HAS_HS_DESC),
	},
	.fs_count = htole32(3), .hs_count = htole32(3),
	.fs = {
		.intf = { .bLength=sizeof(struct usb_interface_descriptor), .bDescriptorType=USB_DT_INTERFACE,
		          .bNumEndpoints=2, .bInterfaceClass=USB_CLASS_VENDOR_SPEC, .iInterface=1 },
		.out  = { .bLength=sizeof(struct usb_endpoint_descriptor_no_audio), .bDescriptorType=USB_DT_ENDPOINT,
		          .bEndpointAddress=1|USB_DIR_OUT, .bmAttributes=USB_ENDPOINT_XFER_BULK, .wMaxPacketSize=htole16(64) },
		.in   = { .bLength=sizeof(struct usb_endpoint_descriptor_no_audio), .bDescriptorType=USB_DT_ENDPOINT,
		          .bEndpointAddress=2|USB_DIR_IN,  .bmAttributes=USB_ENDPOINT_XFER_BULK, .wMaxPacketSize=htole16(64) },
	},
	.hs = {
		.intf = { .bLength=sizeof(struct usb_interface_descriptor), .bDescriptorType=USB_DT_INTERFACE,
		          .bNumEndpoints=2, .bInterfaceClass=USB_CLASS_VENDOR_SPEC, .iInterface=1 },
		.out  = { .bLength=sizeof(struct usb_endpoint_descriptor_no_audio), .bDescriptorType=USB_DT_ENDPOINT,
		          .bEndpointAddress=1|USB_DIR_OUT, .bmAttributes=USB_ENDPOINT_XFER_BULK, .wMaxPacketSize=htole16(512) },
		.in   = { .bLength=sizeof(struct usb_endpoint_descriptor_no_audio), .bDescriptorType=USB_DT_ENDPOINT,
		          .bEndpointAddress=2|USB_DIR_IN,  .bmAttributes=USB_ENDPOINT_XFER_BULK, .wMaxPacketSize=htole16(512) },
	},
};

#define STR "vista-g3-relay"
static const struct {
	struct usb_functionfs_strings_head header;
	struct { __le16 code; char str[sizeof STR]; } __attribute__((packed)) lang;
} __attribute__((packed)) strings = {
	.header = { .magic=htole32(FUNCTIONFS_STRINGS_MAGIC), .length=htole32(sizeof strings), .str_count=htole32(1), .lang_count=htole32(1) },
	.lang   = { htole16(0x0409), STR },
};

int main(int argc, char **argv){
	if (argc < 2) { fprintf(stderr,"usage: %s <ffs_mount_dir>\n",argv[0]); return 2; }
	const char *dir = argv[1];
	signal(SIGINT,on_sig); signal(SIGTERM,on_sig); signal(SIGPIPE,SIG_IGN);

	char path[256];
	snprintf(path,sizeof path,"%s/ep0",dir);
	int ep0 = open(path, O_RDWR);
	if (ep0 < 0) { perror("open ep0"); return 1; }
	if (write(ep0,&descriptors,sizeof descriptors) < 0) { perror("write descriptors"); return 1; }
	if (write(ep0,&strings,sizeof strings) < 0) { perror("write strings"); return 1; }
	fprintf(stderr,"[g3_ffs_recv] descriptors written; waiting for host enumeration\n");

	snprintf(path,sizeof path,"%s/ep1",dir);
	int epout = -1;
	for (int i = 0; i < 500 && epout < 0 && !g_stop; i++) { epout = open(path,O_RDONLY); if (epout<0) usleep(10000); }
	if (epout < 0) { perror("open ep1 (bulk out)"); return 1; }
	fprintf(stderr,"[g3_ffs_recv] bulk-out live; streaming to stdout\n");

	uint8_t buf[16384]; unsigned long long total = 0;
	while (!g_stop) {
		ssize_t r = read(epout, buf, sizeof buf);
		if (r == 0) { usleep(1000); continue; }
		if (r < 0) { if (errno==EINTR) continue; if (errno==ESHUTDOWN){usleep(5000);continue;} perror("read ep1"); break; }
		ssize_t off = 0;
		while (off < r) { ssize_t w = write(STDOUT_FILENO, buf+off, r-off); if (w<0){ if(errno==EINTR)continue; g_stop=1; break;} off+=w; }
		total += (unsigned long long)r;
	}
	close(epout); close(ep0);
	fprintf(stderr,"[g3_ffs_recv] received %llu bytes\n", total);
	return 0;
}
