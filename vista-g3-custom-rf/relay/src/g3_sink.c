/* g3_sink.c - G3 display sink for the relay (runs on the rooted DJI Goggles 3).
 *
 * Reads the relay framing (frame_proto.h) from an input fd (default stdin, or a FIFO path)
 * and plays the H.264 onto the goggles' screen using DJI's OWN hardware video pipeline via
 * the standard OpenMAX IL C API:
 *
 *     [relay framing] -> OMX.dji.video_decoder.avc.vc8000d (HW AVC decoder)
 *                        --OMX tunnel-->
 *                        OMX.dji.iv_renderer.yuv.overlay   (HW display-plane sink, plane 4)
 *
 * This reuses the stock silicon decoder and display plane that DJI ships. It is an
 * independent re-implementation against the documented OMX component names and the
 * standardised Khronos IL ABI (omx_il_min.h) — it links to the device's libOmxCore.so at
 * runtime (dlsym of the C entrypoints), it does NOT copy any GPL/AGPL project's source.
 * The component names and the decode->render-onto-plane-4 topology are facts about DJI's
 * firmware; see research/openg3_notes.md for how they were established.
 *
 * Must run with permission to reach the media/decoder/display stack (DJI's dji_services
 * SELinux domain) — see README §Launch. Read-only w.r.t. flash; no /system writes.
 *
 * usage: g3_sink [in_path] [width height]
 *   in_path       framed H.264 input (default: - = stdin)
 *   width height  coded dimensions hint (default 1280 720 to match the Vista re-encode)
 *
 * build (NDK): armv7a-linux-androideabi23-clang -O2 -o g3_sink g3_sink.c -ldl -lpthread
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
#include <pthread.h>
#include <dlfcn.h>
#include "frame_proto.h"
#include "omx_il_min.h"

/* DJI OMX component names (from firmware pipeline JSON; see research/openg3_notes.md). */
#define DEC_NAME "OMX.dji.video_decoder.avc.vc8000d"
#define REN_NAME "OMX.dji.iv_renderer.yuv.overlay"

/* Standard IL port indexing: decoder in=0 out=1, renderer in=0. If the device build bases
 * ports elsewhere, query OMX_IndexParamVideoInit for the start index (see README §Finalize). */
#define DEC_IN   0
#define DEC_OUT  1
#define REN_IN   0

#define IN_BUFS  8     /* decoder input buffers we own and feed */

static OMX_ERRORTYPE (*p_OMX_Init)(void);
static OMX_ERRORTYPE (*p_OMX_Deinit)(void);
static OMX_ERRORTYPE (*p_OMX_GetHandle)(OMX_HANDLETYPE*, OMX_STRING, OMX_PTR, OMX_CALLBACKTYPE*);
static OMX_ERRORTYPE (*p_OMX_FreeHandle)(OMX_HANDLETYPE);
static OMX_ERRORTYPE (*p_OMX_SetupTunnel)(OMX_HANDLETYPE, OMX_U32, OMX_HANDLETYPE, OMX_U32);

static volatile sig_atomic_t g_stop = 0;
static void on_sig(int s){ (void)s; g_stop = 1; }

/* ---- input-buffer free list, refilled by EmptyBufferDone ---- */
static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t  g_cv = PTHREAD_COND_INITIALIZER;
static OMX_BUFFERHEADERTYPE *g_free[IN_BUFS]; static int g_nfree = 0;

static void push_free(OMX_BUFFERHEADERTYPE *b){
	pthread_mutex_lock(&g_mu);
	if (g_nfree < IN_BUFS) g_free[g_nfree++] = b;
	pthread_cond_signal(&g_cv); pthread_mutex_unlock(&g_mu);
}
static OMX_BUFFERHEADERTYPE* pop_free(void){
	pthread_mutex_lock(&g_mu);
	while (g_nfree == 0 && !g_stop) pthread_cond_wait(&g_cv, &g_mu);
	OMX_BUFFERHEADERTYPE *b = g_nfree ? g_free[--g_nfree] : NULL;
	pthread_mutex_unlock(&g_mu); return b;
}

/* ---- state-change completion wait ---- */
static pthread_mutex_t g_smu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t  g_scv = PTHREAD_COND_INITIALIZER;
static volatile int g_cmd_done = 0;

static OMX_ERRORTYPE ev_handler(OMX_HANDLETYPE h, OMX_PTR app, OMX_U32 e,
                                OMX_U32 d1, OMX_U32 d2, OMX_PTR edata){
	(void)h;(void)app;(void)d1;(void)d2;(void)edata;
	if (e == 0 /*OMX_EventCmdComplete*/) {
		pthread_mutex_lock(&g_smu); g_cmd_done = 1;
		pthread_cond_broadcast(&g_scv); pthread_mutex_unlock(&g_smu);
	}
	return OMX_ErrorNone;
}
static OMX_ERRORTYPE ebd(OMX_HANDLETYPE h, OMX_PTR app, OMX_BUFFERHEADERTYPE *b){
	(void)h;(void)app; push_free(b); return OMX_ErrorNone;
}
static OMX_ERRORTYPE fbd(OMX_HANDLETYPE h, OMX_PTR app, OMX_BUFFERHEADERTYPE *b){
	(void)h;(void)app;(void)b; return OMX_ErrorNone;
}
static OMX_CALLBACKTYPE g_cb = { ev_handler, ebd, fbd };

static void wait_cmd(OMX_HANDLETYPE h, OMX_STATETYPE want){
	/* Wait for the component to actually reach the target state. */
	for (int i = 0; i < 500 && !g_stop; i++) {
		OMX_STATETYPE st = OMX_StateInvalid;
		if (OMX_GetState(h, &st) == OMX_ErrorNone && st == want) return;
		usleep(2000);
	}
}

static int resolve_core(void){
	const char *cands[] = { "libOmxCore.so", "libOMX_Core.so", "libomxil-core.so", NULL };
	void *lib = NULL;
	for (int i = 0; cands[i]; i++) { lib = dlopen(cands[i], RTLD_NOW|RTLD_GLOBAL); if (lib) break; }
	if (!lib) { fprintf(stderr, "[g3_sink] dlopen libOmxCore failed: %s\n", dlerror()); return -1; }
	p_OMX_Init        = dlsym(lib, "OMX_Init");
	p_OMX_Deinit      = dlsym(lib, "OMX_Deinit");
	p_OMX_GetHandle   = dlsym(lib, "OMX_GetHandle");
	p_OMX_FreeHandle  = dlsym(lib, "OMX_FreeHandle");
	p_OMX_SetupTunnel = dlsym(lib, "OMX_SetupTunnel");
	if (!p_OMX_Init || !p_OMX_GetHandle || !p_OMX_FreeHandle || !p_OMX_SetupTunnel) {
		fprintf(stderr, "[g3_sink] missing OMX entrypoints\n"); return -1;
	}
	return 0;
}

static int read_n(int fd, void *buf, size_t n){
	uint8_t *p = buf; size_t got = 0;
	while (got < n) {
		ssize_t r = read(fd, p+got, n-got);
		if (r == 0) return 0;                 /* EOF */
		if (r < 0) { if (errno==EINTR) continue; return -1; }
		got += (size_t)r;
	}
	return 1;
}

int main(int argc, char **argv){
	const char *in_path = (argc > 1) ? argv[1] : "-";
	uint32_t W = (argc > 3) ? (uint32_t)strtoul(argv[2],0,0) : 1280;
	uint32_t H = (argc > 3) ? (uint32_t)strtoul(argv[3],0,0) : 720;
	signal(SIGINT,on_sig); signal(SIGTERM,on_sig); signal(SIGPIPE,SIG_IGN);

	int in = (strcmp(in_path,"-")==0) ? STDIN_FILENO : open(in_path, O_RDONLY);
	if (in < 0) { perror("open in"); return 1; }
	if (resolve_core() < 0) return 1;

	OMX_ERRORTYPE e = p_OMX_Init();
	if (e != OMX_ErrorNone) { fprintf(stderr,"[g3_sink] OMX_Init=%d\n",e); return 1; }

	OMX_HANDLETYPE dec = NULL, ren = NULL;
	if (p_OMX_GetHandle(&dec, (OMX_STRING)DEC_NAME, NULL, &g_cb) != OMX_ErrorNone || !dec) {
		fprintf(stderr,"[g3_sink] GetHandle %s failed\n", DEC_NAME); return 1; }
	if (p_OMX_GetHandle(&ren, (OMX_STRING)REN_NAME, NULL, &g_cb) != OMX_ErrorNone || !ren) {
		fprintf(stderr,"[g3_sink] GetHandle %s failed\n", REN_NAME); return 1; }

	/* Decoder input port: AVC at the coded dimensions. */
	OMX_PARAM_PORTDEFINITIONTYPE pd; OMX_INIT_STRUCT(pd); pd.nPortIndex = DEC_IN;
	OMX_GetParameter(dec, OMX_IndexParamPortDefinition, &pd);
	pd.format.video.nFrameWidth  = W;
	pd.format.video.nFrameHeight = H;
	pd.format.video.eCompressionFormat = OMX_VIDEO_CodingAVC;
	pd.format.video.eColorFormat = OMX_COLOR_FormatUnused;
	if (pd.nBufferCountActual < IN_BUFS) pd.nBufferCountActual = IN_BUFS;
	OMX_SetParameter(dec, OMX_IndexParamPortDefinition, &pd);
	OMX_U32 in_bufsize = pd.nBufferSize ? pd.nBufferSize : FP_MAX_AU;
	OMX_U32 in_count   = pd.nBufferCountActual;
	if (in_count > IN_BUFS) in_count = IN_BUFS;

	/* Decoder output -> renderer input: YUV420 planar, tunnelled. */
	OMX_PARAM_PORTDEFINITIONTYPE od; OMX_INIT_STRUCT(od); od.nPortIndex = DEC_OUT;
	OMX_GetParameter(dec, OMX_IndexParamPortDefinition, &od);
	od.format.video.eColorFormat = OMX_COLOR_FormatYUV420Planar;
	OMX_SetParameter(dec, OMX_IndexParamPortDefinition, &od);

	if (p_OMX_SetupTunnel(dec, DEC_OUT, ren, REN_IN) != OMX_ErrorNone)
		fprintf(stderr,"[g3_sink] WARN: SetupTunnel failed (confirm port indices at install)\n");

	/* Loaded -> Idle. The decoder input port is non-tunnelled, so we allocate its buffers
	 * here; the tunnelled dec-out/ren-in ports are supplied by the components themselves. */
	g_cmd_done = 0;
	OMX_SendCommand(ren, OMX_CommandStateSet, OMX_StateIdle, NULL);
	OMX_SendCommand(dec, OMX_CommandStateSet, OMX_StateIdle, NULL);

	OMX_BUFFERHEADERTYPE *ibuf[IN_BUFS]; memset(ibuf,0,sizeof ibuf);
	for (OMX_U32 i = 0; i < in_count; i++) {
		if (OMX_AllocateBuffer(dec, &ibuf[i], DEC_IN, NULL, in_bufsize) != OMX_ErrorNone) {
			fprintf(stderr,"[g3_sink] AllocateBuffer %u failed\n", i); return 1; }
		push_free(ibuf[i]);
	}
	wait_cmd(dec, OMX_StateIdle); wait_cmd(ren, OMX_StateIdle);

	/* Idle -> Executing. */
	OMX_SendCommand(ren, OMX_CommandStateSet, OMX_StateExecuting, NULL);
	OMX_SendCommand(dec, OMX_CommandStateSet, OMX_StateExecuting, NULL);
	wait_cmd(dec, OMX_StateExecuting); wait_cmd(ren, OMX_StateExecuting);
	fprintf(stderr,"[g3_sink] pipeline running (%ux%u); feeding AUs\n", W, H);

	/* Feed loop. */
	int64_t pts = 0; const int64_t STEP = 1000000/25;   /* 25 fps default */
	uint64_t fed = 0;
	while (!g_stop) {
		struct fp_hdr fh;
		int r = read_n(in, &fh, sizeof fh);
		if (r <= 0) { if (r==0) fprintf(stderr,"[g3_sink] input EOF\n"); break; }
		if (fh.size == 0) continue;                      /* ping: no payload to decode */
		if (fh.size > FP_MAX_AU) { fprintf(stderr,"[g3_sink] oversize AU %u\n", fh.size); break; }

		OMX_BUFFERHEADERTYPE *b = pop_free();
		if (!b) break;
		if (fh.size > b->nAllocLen) { fprintf(stderr,"[g3_sink] AU %u > bufsize %u\n", fh.size, b->nAllocLen); push_free(b); continue; }
		if (read_n(in, b->pBuffer, fh.size) <= 0) { push_free(b); break; }
		b->nFilledLen = fh.size; b->nOffset = 0;
		b->nTimeStamp = pts; pts += STEP;
		b->nFlags = OMX_BUFFERFLAG_SYNCFRAME;            /* AU-aligned complete frame */
		if (OMX_EmptyThisBuffer(dec, b) != OMX_ErrorNone) { fprintf(stderr,"[g3_sink] EmptyThisBuffer failed\n"); push_free(b); break; }
		if ((++fed % 100) == 0) fprintf(stderr,"[g3_sink] fed %llu AUs\n",(unsigned long long)fed);
	}

	/* Teardown: per the field note (research/openg3_notes.md §4) DJI's media server can
	 * crash on an explicit pipeline teardown; drive to Idle best-effort and let process
	 * exit reclaim. */
	g_stop = 1; pthread_cond_broadcast(&g_cv);
	OMX_SendCommand(dec, OMX_CommandStateSet, OMX_StateIdle, NULL);
	OMX_SendCommand(ren, OMX_CommandStateSet, OMX_StateIdle, NULL);
	usleep(50000);
	if (in != STDIN_FILENO) close(in);
	fprintf(stderr,"[g3_sink] stopped after %llu AUs\n",(unsigned long long)fed);
	return 0;
}
