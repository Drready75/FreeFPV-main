#include "vista_rx_live_source.h"

/* Host build: no live radio ring in this address space.  The G3 build links
 * its adapter instead of this file (phase 4). */
int vista_rx_live_source_open(vista_rx_live_source *out) {
    (void)out;
    return 0;
}

void vista_rx_live_source_close(vista_rx_live_source *source) {
    (void)source;
}
