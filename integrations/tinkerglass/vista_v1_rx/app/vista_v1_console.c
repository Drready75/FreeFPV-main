/*
 * vista_v1_console -- fail-closed status app for native Vista / Air Unit V1
 * receiver research on DJI Goggles 3.
 *
 * This binary deliberately has no DUSS, USB-radio, modem, network, pairing,
 * or firmware-control code.  It is an installable UI/lifecycle boundary that
 * remains useful while the PHY is recovered offline.  A future live backend
 * must be a separately reviewed process with a positive receive-only command
 * surface; it must not be added to this app by a generic command channel.
 *
 * SPDX-License-Identifier: AGPL-3.0-or-later
 */
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "tg_contract.h"
#include "tg_status.h"
#include "tg_ui.h"

static volatile sig_atomic_t g_exit;

static void on_signal(int sig) {
    (void)sig;
    g_exit = 1;
}

static const char *run_dir(void) {
    const char *dir = getenv("TG_RUN_DIR");
    return dir && *dir ? dir : TG_PATH_RUN "/vista_v1_rx";
}

static void status_path(char *out, size_t cap) {
    snprintf(out, cap, "%s/%s", run_dir(), TG_HOME_STATUS);
}

static void status_write(const char *value, const char *detail, const char *tone) {
    char path[256], text[TG_HOME_STATUS_MAX];
    int n = tg_status_self(text, sizeof text);
    if (n < 0 || (size_t)n >= sizeof text) return;
    int written = snprintf(text + n, sizeof text - (size_t)n,
                           "tone=%s\nvalue=%s\ndetail=%s\nshort=Research\n"
                           "tag=RX only\npill=signal %s - 0\n",
                           tone, value, detail, tone);
    if (written < 0 || (size_t)written >= sizeof text - (size_t)n) return;
    status_path(path, sizeof path);
    (void)tg_status_store(path, text);
}

static void draw(tg_ui *ui, const char *note) {
    tg_ui_gradient(ui, 0xff101927u, 0xff071018u);
    tg_ui_rect(ui, 180, 124, 1560, 832, 36, 0xee14263bu);
    tg_ui_outline(ui, 180, 124, 1560, 832, 36, 2, 0xff2d5a79u);

    tg_ui_text(ui, TG_FONT_TITLE, 276, 208, "VISTA / AIR UNIT V1", 0xffffffffu);
    tg_ui_text(ui, TG_FONT_STRONG, 276, 288, "Native receiver research", TG_UI_DOT_BLUE);
    tg_ui_rect(ui, 276, 362, 1368, 2, 0, 0xff2d5a79u);

    tg_ui_text(ui, TG_FONT_STRONG, 276, 420, "Current gate", 0xffffffffu);
    tg_ui_text(ui, TG_FONT_BODY, 276, 472,
               "PHY decoder not validated. Live RF remains disabled.", TG_UI_DOT_AMBER);
    tg_ui_text(ui, TG_FONT_BODY, 276, 526,
               "This release cannot tune, pair, scan, transmit, or write radio memory.", 0xffc4d4e0u);

    tg_ui_text(ui, TG_FONT_STRONG, 276, 624, "Offline progress", 0xffffffffu);
    tg_ui_text(ui, TG_FONT_BODY, 276, 676,
               "20 MHz LTE-like timing and a candidate PUSCH-style reference root recovered.", 0xffc4d4e0u);
    tg_ui_text(ui, TG_FONT_BODY, 276, 728,
               "Channel/reference validation, rate matching, and deframing remain required.", 0xffc4d4e0u);

    tg_ui_text(ui, TG_FONT_SMALL, 276, 848,
               note ? note : "BACK: return to the stock UI", TG_UI_DOT_GREY);
    (void)tg_ui_present(ui);
}

int main(void) {
    signal(SIGTERM, on_signal);
    signal(SIGINT, on_signal);

    status_write("PHY blocked", "Live RF disabled until receiver validation", "amber");
    tg_ui *ui = tg_ui_open("vista_v1_rx");
    if (!ui) {
        status_write("UI unavailable", "No radio action was taken", "red");
        return 1;
    }

    draw(ui, NULL);
    while (!g_exit) {
        int key = tg_ui_key(ui, 500);
        if (key == TG_UI_BACK || key == TG_UI_EXIT) break;
        if (key == TG_UI_OK) {
            draw(ui, "No live backend is linked. This release is intentionally fail-closed.");
        }
    }

    tg_ui_close(ui);
    char path[256];
    status_path(path, sizeof path);
    unlink(path);
    return 0;
}
