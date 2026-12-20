#include "vista_rx_live_source.h"

/* Host build: no live radio ring in this address space.  The G3 build links
 * vista_rx_live_source_g3.c instead of this file (phase 4). */
int vista_rx_live_source_open(vista_rx_live_source *out, uint64_t want_samples) {
    (void)out;
    (void)want_samples;
    return 0;
}

void vista_rx_live_source_close(vista_rx_live_source *source) {
    (void)source;
}
