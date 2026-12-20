# Builds on the host only. The G3 application processor reports arm64-v8a.
OUT ?= ../../work/native-vista
NDK ?= /opt/homebrew/share/android-ndk
API ?= 23
ANDROID_CC = $(firstword $(wildcard $(NDK)/toolchains/llvm/prebuilt/*/bin/aarch64-linux-android$(API)-clang))
CFLAGS ?= -O2 -Wall -Wextra -std=c11
SRC = vista_iq_replay.c vista_turbo.c vista_erasure.c vista_mac.c vista_replay_input.c vista_llr.c
HEADERS = vista_turbo.h vista_erasure.h vista_mac.h vista_replay_input.h vista_llr.h vista_g3rx.h

.PHONY: host g3
host: $(OUT)/vista_iq_replay_host
g3: $(OUT)/vista_iq_replay_g3

$(OUT)/vista_iq_replay_host: $(SRC) $(HEADERS) Makefile
	mkdir -p "$(OUT)"
	$(CC) $(CFLAGS) $(SRC) -lm -lz -pthread -o "$@"

$(OUT)/vista_iq_replay_g3: $(SRC) $(HEADERS) Makefile
	@test -n "$(ANDROID_CC)" || { echo 'Set NDK to the Android NDK directory.' >&2; exit 1; }
	mkdir -p "$(OUT)"
	"$(ANDROID_CC)" $(CFLAGS) $(SRC) -lm -lz -o "$@"

# Standalone app-level SPSC library; neither target links the replay decoder.
.PHONY: handoff-host handoff-g3 test-handoff
handoff-host: $(OUT)/libvista_rx_handoff_host.a
handoff-g3: $(OUT)/libvista_rx_handoff_g3.a
test-handoff: $(OUT)/test_vista_rx_handoff
	"$<"

$(OUT)/vista_rx_handoff_host.o: vista_rx_handoff.c vista_rx_handoff.h Makefile
	mkdir -p "$(OUT)"
	$(CC) $(CFLAGS) -fPIC -c $< -o "$@"

$(OUT)/vista_rx_handoff_g3.o: vista_rx_handoff.c vista_rx_handoff.h Makefile
	@test -n "$(ANDROID_CC)" || { echo 'Set NDK to the Android NDK directory.' >&2; exit 1; }
	mkdir -p "$(OUT)"
	"$(ANDROID_CC)" $(CFLAGS) -fPIC -c $< -o "$@"

$(OUT)/libvista_rx_handoff_host.a: $(OUT)/vista_rx_handoff_host.o
	$(AR) rcs "$@" "$<"

$(OUT)/libvista_rx_handoff_g3.a: $(OUT)/vista_rx_handoff_g3.o
	"$(dir $(ANDROID_CC))llvm-ar" rcs "$@" "$<"

$(OUT)/test_vista_rx_handoff: ../tests/test_vista_rx_handoff.c $(OUT)/libvista_rx_handoff_host.a vista_rx_handoff.h
	$(CC) $(CFLAGS) -I. -pthread "$<" "$(OUT)/libvista_rx_handoff_host.a" -o "$@"

# Ring-follow producer (phase 2 of the on-device producer plan).  The host test
# drives a synthetic ring; the hardware adapter owns the dump engine and the
# ring mapping and is not part of this target.
.PHONY: test-producer
test-producer: $(OUT)/test_vista_rx_producer
	"$<"

$(OUT)/test_vista_rx_producer: ../tests/test_vista_rx_producer.c vista_rx_producer.c vista_rx_producer.h vista_rx_handoff.h $(OUT)/libvista_rx_handoff_host.a
	$(CC) $(CFLAGS) -I. "$<" vista_rx_producer.c "$(OUT)/libvista_rx_handoff_host.a" -o "$@"

# App library: handoff, compact consumer, per-span decoder and file replay; no CLI main.
CONSUMER_SRC = vista_rx_consumer.c $(SRC) vista_rx_decoder.c vista_rx_frame.c vista_rx_records.c
CONSUMER_HEADERS = $(HEADERS) vista_rx_consumer.h vista_rx_handoff.h vista_rx_decoder.h vista_rx_frame.h vista_rx_records.h
CONSUMER_TEST = ../tests/test_vista_rx_consumer.c

.PHONY: consumer-host consumer-g3 test-consumer test-consumer-g3
consumer-host: $(OUT)/libvista_rx_consumer_host.a
consumer-g3: $(OUT)/libvista_rx_consumer_g3.a
test-consumer: $(OUT)/test_vista_rx_consumer
	"$<"
test-consumer-g3: $(OUT)/test_vista_rx_consumer_g3

$(OUT)/consumer-host/%.o: %.c $(CONSUMER_HEADERS) Makefile
	mkdir -p "$(@D)"
	$(CC) $(CFLAGS) -DVISTA_NO_REPLAY_CLI -fPIC -c "$<" -o "$@"

$(OUT)/consumer-g3/%.o: %.c $(CONSUMER_HEADERS) Makefile
	@test -n "$(ANDROID_CC)" || { echo 'Set NDK to the Android NDK directory.' >&2; exit 1; }
	mkdir -p "$(@D)"
	"$(ANDROID_CC)" $(CFLAGS) -DVISTA_NO_REPLAY_CLI -fPIC -c "$<" -o "$@"

$(OUT)/libvista_rx_consumer_host.a: $(CONSUMER_SRC:%.c=$(OUT)/consumer-host/%.o) $(OUT)/vista_rx_handoff_host.o
	$(AR) rcs "$@" $^

$(OUT)/libvista_rx_consumer_g3.a: $(CONSUMER_SRC:%.c=$(OUT)/consumer-g3/%.o) $(OUT)/vista_rx_handoff_g3.o
	"$(dir $(ANDROID_CC))llvm-ar" rcs "$@" $^

$(OUT)/test_vista_rx_consumer: $(CONSUMER_TEST) $(OUT)/libvista_rx_consumer_host.a
	$(CC) $(CFLAGS) -I. "$<" "$(OUT)/libvista_rx_consumer_host.a" -lm -lz -pthread -o "$@"

$(OUT)/test_vista_rx_consumer_g3: $(CONSUMER_TEST) $(OUT)/libvista_rx_consumer_g3.a
	"$(ANDROID_CC)" $(CFLAGS) -I. "$<" "$(OUT)/libvista_rx_consumer_g3.a" -lm -lz -o "$@"

# VistaRX runs in its own process. It does not load any stock modem or UI library.
.PHONY: vistarx-host vistarx-g3 test-frame
vistarx-host: $(OUT)/vistarx_host
vistarx-g3: $(OUT)/vistarx_g3

# vistarx live also links the ring-follow producer and the platform live source:
# host has none (vista_rx_live_source.c); G3 links the usbfs/ring adapter.
VISTARX_LIVE_COMMON = vista_rx_producer.c
VISTARX_LIVE_HOST = $(VISTARX_LIVE_COMMON) vista_rx_live_source.c
VISTARX_LIVE_G3 = $(VISTARX_LIVE_COMMON) vista_rx_live_source_g3.c
VISTARX_LIVE_HEADERS = vista_rx_producer.h vista_rx_live_source.h

$(OUT)/vistarx_host: vistarx.c $(CONSUMER_HEADERS) $(VISTARX_LIVE_HEADERS) $(VISTARX_LIVE_HOST) $(OUT)/libvista_rx_consumer_host.a
	$(CC) $(CFLAGS) $< $(VISTARX_LIVE_HOST) "$(OUT)/libvista_rx_consumer_host.a" -lz -lm -pthread -o "$@"

$(OUT)/vistarx_g3: vistarx.c $(CONSUMER_HEADERS) $(VISTARX_LIVE_HEADERS) $(VISTARX_LIVE_G3) $(OUT)/libvista_rx_consumer_g3.a
	"$(ANDROID_CC)" $(CFLAGS) $< $(VISTARX_LIVE_G3) "$(OUT)/libvista_rx_consumer_g3.a" -lz -lm -pthread -o "$@"

$(OUT)/test_vista_rx_frame: ../tests/test_vista_rx_frame.c vista_rx_frame.c vista_rx_frame.h
	mkdir -p "$(OUT)"
	$(CC) $(CFLAGS) -I. $< vista_rx_frame.c -o "$@"

test-frame: $(OUT)/test_vista_rx_frame
	"$<"

.PHONY: test-records
test-records: $(OUT)/test_vista_rx_records
	"$<"

$(OUT)/test_vista_rx_records: ../tests/test_vista_rx_records.c $(OUT)/libvista_rx_consumer_host.a
	$(CC) $(CFLAGS) -I. "$<" "$(OUT)/libvista_rx_consumer_host.a" -o "$@"

.PHONY: test-decoder test-decoder-g3
test-decoder: $(OUT)/test_vista_rx_decoder
	"$<" $(if $(REPLAY_02),"$(REPLAY_02)")
test-decoder-g3: $(OUT)/test_vista_rx_decoder_g3

$(OUT)/test_vista_rx_decoder: ../tests/test_vista_rx_decoder.c $(OUT)/libvista_rx_consumer_host.a
	$(CC) $(CFLAGS) -I. "$<" "$(OUT)/libvista_rx_consumer_host.a" -lz -lm -pthread -o "$@"

$(OUT)/test_vista_rx_decoder_g3: ../tests/test_vista_rx_decoder.c $(OUT)/libvista_rx_consumer_g3.a
	"$(ANDROID_CC)" $(CFLAGS) -I. "$<" "$(OUT)/libvista_rx_consumer_g3.a" -lz -lm -o "$@"
