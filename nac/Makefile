# Builds the programs that run on the NAC (see BUILD.md).
#   make            cross-compile everything into out/
#   make test       build and run the unit tests natively (on the build machine); -j runs them side by side
#   make check-NAME one of them (TESTS below)
#   make VERSION=x  stamp the programs with a version (tools/build_nac.py passes the git commit)

CROSS     ?= arm-linux-gnueabihf-
CC        := $(CROSS)gcc
STRIP     := $(CROSS)strip
HOSTCC    ?= gcc
VERSION   ?= dev

# The NAC: i.MX6 (ARMv7, VFPv3, hard-float). Static, because its glibc (2.18)
# is far older than the build machine's.
ARCH_FLAGS := -march=armv7-a -mfpu=vfpv3-d16 -mfloat-abi=hard
CFLAGS     ?= -O2 -std=gnu99 -Wall -Wextra -Werror
NAC_CFLAGS := $(CFLAGS) $(ARCH_FLAGS) -static -DVERSION=\"$(VERSION)\"

OUT := out
PROGRAMS := $(OUT)/nac-topswipe $(OUT)/nac-hello $(OUT)/nac-vucspy $(OUT)/nac-dbusmon $(OUT)/nac-liveview $(OUT)/nac-appserver $(OUT)/nac-urlpsa \
            $(OUT)/libnac-aanav.so $(OUT)/nac-aanavmon $(OUT)/nac-aawifi $(OUT)/libnac-aawifi.so $(OUT)/nac-clustertest \
            $(OUT)/libnac-aafs.so $(OUT)/nac-securetime $(OUT)/nac-pclblob

TOPSWIPE_SRC := apps/topswipe/src/topswipe.c apps/topswipe/src/gesture.c
TOPSWIPE_HDR := apps/topswipe/src/gesture.h
LIVEVIEW_SRC := tools/liveview/liveview.c tools/liveview/deflate.c
LIVEVIEW_HDR := tools/liveview/deflate.h
BLUETOOTH_SRC := apps/appserver/src/elm327.c apps/appserver/src/elm327_api.c apps/appserver/src/elm327_diag.c apps/appserver/src/elm327_psa.c apps/appserver/src/elm327_link.c apps/appserver/src/bluetooth.c common/wire.c
BLUETOOTH_HDR := apps/appserver/src/elm327.h apps/appserver/src/elm327_api.h apps/appserver/src/elm327_diag.h apps/appserver/src/elm327_psa.h apps/appserver/src/elm327_link.h apps/appserver/src/bluetooth.h common/wire.h
APPSERVER_C   := apps/appserver/src/appserver.c apps/appserver/src/hash.c apps/appserver/src/fetch.c apps/appserver/src/spy.c apps/appserver/src/frames.c apps/appserver/src/nav.c apps/appserver/src/cluster.c apps/appserver/src/sigmap.c apps/appserver/src/navmute.c apps/appserver/src/sensor.c apps/appserver/src/speedmap.c apps/appserver/src/speedlimit.c apps/appserver/src/media.c apps/appserver/src/settings.c apps/appserver/src/logcopy.c apps/appserver/src/dump.c apps/appserver/src/logfilter.c apps/appserver/src/upload.c apps/appserver/src/dltlog.c apps/appserver/src/child.c $(BLUETOOTH_SRC)
APPSERVER_HDR := apps/appserver/src/hash.h apps/appserver/src/fetch.h apps/appserver/src/spy.h apps/appserver/src/frames.h apps/appserver/src/nav.h apps/appserver/src/cluster.h apps/appserver/src/sigmap.h apps/appserver/src/navmute.h apps/appserver/src/sensor.h apps/appserver/src/speedmap.h apps/appserver/src/speedlimit.h apps/appserver/src/media.h apps/appserver/src/settings.h apps/appserver/src/logcopy.h apps/appserver/src/dump.h apps/appserver/src/logfilter.h apps/appserver/src/upload.h apps/appserver/src/dltlog.h apps/appserver/src/child.h $(BLUETOOTH_HDR)
APPSERVER_ARM_OBJ  := $(patsubst %,$(OUT)/arm/%.o,$(APPSERVER_C))
APPSERVER_HOST_OBJ := $(patsubst %,$(OUT)/host/%.o,$(APPSERVER_C))
URLPSA_SRC := apps/appserver/src/urlpsa/urlpsa.c apps/appserver/src/urlpsa/parse.c
URLPSA_HDR := apps/appserver/src/urlpsa/parse.h
SECURETIME_SRC := tools/securetime/securetime.c tools/securetime/datetime.c
SECURETIME_HDR := tools/securetime/datetime.h
PCLBLOB_SRC := tools/pclblob/pclblob.c

.PHONY: all test clean

all: $(PROGRAMS)

$(OUT):
	mkdir -p $@

$(OUT)/nac-topswipe: $(TOPSWIPE_SRC) $(TOPSWIPE_HDR) | $(OUT)
	$(CC) $(NAC_CFLAGS) -Iapps/topswipe/src -o $@ $(TOPSWIPE_SRC)
	$(STRIP) $@

$(OUT)/nac-hello: tools/hello/hello.c | $(OUT)
	$(CC) $(NAC_CFLAGS) -o $@ $<
	$(STRIP) $@

$(OUT)/nac-vucspy: tools/vucspy/vucspy.c | $(OUT)
	$(CC) $(NAC_CFLAGS) -o $@ $<
	$(STRIP) $@

$(OUT)/nac-aawifi: apps/aawifi/src/aawifi.c apps/appserver/src/hash.c apps/appserver/src/hash.h common/wire.c common/wire.h | $(OUT)
	$(CC) $(NAC_CFLAGS) -o $@ apps/aawifi/src/aawifi.c apps/appserver/src/hash.c common/wire.c
	$(STRIP) $@

$(OUT)/nac-dbusmon: tools/dbusmon/dbusmon.c common/wire.c common/wire.h | $(OUT)
	$(CC) $(NAC_CFLAGS) -o $@ tools/dbusmon/dbusmon.c common/wire.c
	$(STRIP) $@

$(OUT)/nac-liveview: $(LIVEVIEW_SRC) $(LIVEVIEW_HDR) | $(OUT)
	$(CC) $(NAC_CFLAGS) -pthread -o $@ $(LIVEVIEW_SRC)
	$(STRIP) $@

$(OUT)/arm/%.c.o: %.c $(APPSERVER_HDR)
	mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(ARCH_FLAGS) -DVERSION=\"$(VERSION)\" -pthread -c -o $@ $<

$(OUT)/nac-appserver: $(APPSERVER_ARM_OBJ) | $(OUT)
	$(CC) $(ARCH_FLAGS) -static -pthread -o $@ $(APPSERVER_ARM_OBJ) -lm -lrt
	$(STRIP) $@

# nac-clustertest: a manual cluster-export test tool (SENSOR_INJECT_44.md). It
# reuses the appserver's media frame (cluster.c) so what it sends matches the
# Android Auto track; links the same files as the test_cluster unit test.
CLUSTERTEST_SRC := tools/clustertest/clustertest.c apps/appserver/src/cluster.c apps/appserver/src/sigmap.c apps/appserver/src/navmute.c apps/appserver/src/sensor.c apps/appserver/src/nav.c apps/appserver/src/media.c apps/appserver/src/hash.c common/wire.c
$(OUT)/nac-clustertest: $(CLUSTERTEST_SRC) $(APPSERVER_HDR) | $(OUT)
	$(CC) $(NAC_CFLAGS) -pthread -o $@ $(CLUSTERTEST_SRC)
	$(STRIP) $@

# nac-urlpsa is the exception: dynamically linked against the NAC's own
# persistence library (no static version exists). It uses no libc (the build
# machine's is too new) and links against a stub with the same soname; the NAC's
# ld.so loads the real library and its libc.
$(OUT)/stub/libpersistence_client_library.so.7: apps/appserver/src/urlpsa/pcl_stub.c | $(OUT)
	mkdir -p $(OUT)/stub
	$(CC) $(ARCH_FLAGS) -O2 -shared -fPIC -nostdlib -Wl,-soname,libpersistence_client_library.so.7 -o $@ $<

$(OUT)/nac-urlpsa: $(URLPSA_SRC) $(URLPSA_HDR) $(OUT)/stub/libpersistence_client_library.so.7 | $(OUT)
	$(CC) $(CFLAGS) $(ARCH_FLAGS) -DVERSION=\"$(VERSION)\" -ffreestanding -fno-stack-protector -fno-pie -no-pie \
	  -nostdlib -nostartfiles -o $@ $(URLPSA_SRC) -L$(OUT)/stub -l:libpersistence_client_library.so.7 -lgcc \
	  -Wl,--dynamic-linker=/lib/ld-linux-armhf.so.3 -Wl,--hash-style=sysv
	$(STRIP) $@

# nac-securetime: like nac-urlpsa, dynamically linked against the NAC's
# persistence library (reuses the same stub) and carrying no libc. Reads or sets
# the secure-time key the update verifier checks certificates against
# (SECURE_TIME_UPDATE_FIX.md).
$(OUT)/nac-securetime: $(SECURETIME_SRC) $(SECURETIME_HDR) $(OUT)/stub/libpersistence_client_library.so.7 | $(OUT)
	$(CC) $(CFLAGS) $(ARCH_FLAGS) -DVERSION=\"$(VERSION)\" -ffreestanding -fno-stack-protector -fno-pie -no-pie \
	  -nostdlib -nostartfiles -o $@ $(SECURETIME_SRC) -L$(OUT)/stub -l:libpersistence_client_library.so.7 -lgcc \
	  -Wl,--dynamic-linker=/lib/ld-linux-armhf.so.3 -Wl,--hash-style=sysv
	$(STRIP) $@

# nac-pclblob: generic PCL blob read/write (same dynamic/no-libc build as
# nac-securetime). Used to read and lower swl-manager's installed-version
# record for the SWL downgrade gate (SECURE_TIME_UPDATE_FIX.md).
$(OUT)/nac-pclblob: $(PCLBLOB_SRC) $(OUT)/stub/libpersistence_client_library.so.7 | $(OUT)
	$(CC) $(CFLAGS) $(ARCH_FLAGS) -DVERSION=\"$(VERSION)\" -ffreestanding -fno-stack-protector -fno-pie -no-pie \
	  -nostdlib -nostartfiles -o $@ $(PCLBLOB_SRC) -L$(OUT)/stub -l:libpersistence_client_library.so.7 -lgcc \
	  -Wl,--dynamic-linker=/lib/ld-linux-armhf.so.3 -Wl,--hash-style=sysv
	$(STRIP) $@

# libnac-aanav.so: an LD_PRELOAD hook for the NAC's Android Auto service (see
# ANDROID_AUTO.md). A shared library inside a firmware process can't carry its
# own libc, so it links against stubs with the NAC's sonames (common/lib_stub.c);
# the NAC's ld.so binds it to the real libc, libdl and libpthread.
AANAV_STUBS := $(OUT)/stub/libc.so.6 $(OUT)/stub/libdl.so.2 $(OUT)/stub/libpthread.so.0
$(OUT)/stub/libc.so.6: common/lib_stub.c | $(OUT)
	mkdir -p $(OUT)/stub
	$(CC) $(ARCH_FLAGS) -O2 -shared -fPIC -nostdlib -fno-builtin -w -DSTUB_LIBC -Wl,-soname,libc.so.6 -o $@ $<
$(OUT)/stub/libdl.so.2: common/lib_stub.c | $(OUT)
	mkdir -p $(OUT)/stub
	$(CC) $(ARCH_FLAGS) -O2 -shared -fPIC -nostdlib -fno-builtin -w -DSTUB_LIBDL -Wl,-soname,libdl.so.2 -o $@ $<
$(OUT)/stub/libpthread.so.0: common/lib_stub.c | $(OUT)
	mkdir -p $(OUT)/stub
	$(CC) $(ARCH_FLAGS) -O2 -shared -fPIC -nostdlib -fno-builtin -w -DSTUB_LIBPTHREAD -Wl,-soname,libpthread.so.0 -o $@ $<

$(OUT)/libnac-aanav.so: apps/aanav/src/aanav.c apps/aanav/src/navpb.c apps/aanav/src/navpb.h apps/aanav/src/nmelib.c apps/aanav/src/nmelib.h apps/aanav/src/duck.c apps/aanav/src/duck.h $(AANAV_STUBS) | $(OUT)
	$(CC) $(CFLAGS) $(ARCH_FLAGS) -DVERSION=\"$(VERSION)\" -fPIC -shared -fno-stack-protector \
	  -U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=0 -U_TIME_BITS -U_FILE_OFFSET_BITS -nostdlib \
	  -o $@ apps/aanav/src/aanav.c apps/aanav/src/navpb.c apps/aanav/src/nmelib.c apps/aanav/src/duck.c -L$(OUT)/stub -l:libc.so.6 -l:libdl.so.2 -l:libpthread.so.0 -lgcc \
	  -Wl,-soname,libnac-aanav.so -Wl,--hash-style=sysv -Wl,-z,now -Wl,-z,defs
	$(STRIP) --strip-unneeded $@

# libnac-aawifi.so: wireless Android Auto research (AA_WIRELESS.md), preloaded
# next to libnac-aanav.so; built the same way.
$(OUT)/libnac-aawifi.so: apps/aawifi/src/hook.c $(AANAV_STUBS) | $(OUT)
	$(CC) $(CFLAGS) $(ARCH_FLAGS) -fPIC -shared -fno-stack-protector \
	  -U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=0 -U_TIME_BITS -U_FILE_OFFSET_BITS -nostdlib \
	  -o $@ apps/aawifi/src/hook.c -L$(OUT)/stub -l:libc.so.6 -l:libdl.so.2 -l:libpthread.so.0 -lgcc \
	  -Wl,-soname,libnac-aawifi.so -Wl,--hash-style=sysv -Wl,-z,now -Wl,-z,defs
	$(STRIP) --strip-unneeded $@

# libnac-aafs.so: Android Auto full screen (AA_FULLSCREEN.md), preloaded into
# AndroidAutoApp by start.d/64-aafs.sh; built the same way.
$(OUT)/libnac-aafs.so: apps/aafs/src/aafs.c $(AANAV_STUBS) | $(OUT)
	$(CC) $(CFLAGS) $(ARCH_FLAGS) -fPIC -shared -fno-stack-protector \
	  -U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=0 -U_TIME_BITS -U_FILE_OFFSET_BITS -nostdlib \
	  -o $@ apps/aafs/src/aafs.c -L$(OUT)/stub -l:libc.so.6 -l:libdl.so.2 -lgcc \
	  -Wl,-soname,libnac-aafs.so -Wl,--hash-style=sysv -Wl,-z,now -Wl,-z,defs
	$(STRIP) --strip-unneeded $@

$(OUT)/nac-aanavmon: apps/aanav/src/aanavmon.c | $(OUT)
	$(CC) $(NAC_CFLAGS) -o $@ apps/aanav/src/aanavmon.c
	$(STRIP) $@

# Unit tests: the device-independent parts, built for the build machine itself
$(OUT)/test_topswipe: apps/topswipe/src/test_topswipe.c apps/topswipe/src/gesture.c $(TOPSWIPE_HDR) | $(OUT)
	$(HOSTCC) $(CFLAGS) -Iapps/topswipe/src -o $@ apps/topswipe/src/test_topswipe.c apps/topswipe/src/gesture.c

$(OUT)/test_deflate: tools/liveview/test_deflate.c tools/liveview/deflate.c $(LIVEVIEW_HDR) | $(OUT)
	$(HOSTCC) $(CFLAGS) -o $@ tools/liveview/test_deflate.c tools/liveview/deflate.c

$(OUT)/liveview-host: $(LIVEVIEW_SRC) $(LIVEVIEW_HDR) | $(OUT)
	$(HOSTCC) $(CFLAGS) -pthread -o $@ $(LIVEVIEW_SRC)

$(OUT)/host/%.c.o: %.c $(APPSERVER_HDR)
	mkdir -p $(dir $@)
	$(HOSTCC) $(CFLAGS) -pthread -c -o $@ $<

$(OUT)/appserver-host: $(APPSERVER_HOST_OBJ) | $(OUT)
	$(HOSTCC) -pthread -o $@ $(APPSERVER_HOST_OBJ) -lm -lrt

$(OUT)/vucspy-host: tools/vucspy/vucspy.c | $(OUT)
	$(HOSTCC) $(CFLAGS) -o $@ $<

$(OUT)/aanavmon-host: apps/aanav/src/aanavmon.c | $(OUT)
	$(HOSTCC) $(CFLAGS) -o $@ $<

$(OUT)/test_nmelib: apps/aanav/src/test_nmelib.c apps/aanav/src/nmelib.c apps/aanav/src/nmelib.h | $(OUT)
	$(HOSTCC) $(CFLAGS) -o $@ apps/aanav/src/test_nmelib.c apps/aanav/src/nmelib.c

$(OUT)/test_duck: apps/aanav/src/test_duck.c apps/aanav/src/duck.c apps/aanav/src/duck.h | $(OUT)
	$(HOSTCC) $(CFLAGS) -o $@ apps/aanav/src/test_duck.c apps/aanav/src/duck.c

$(OUT)/test_navpb: apps/aanav/src/test_navpb.c apps/aanav/src/navpb.c apps/aanav/src/navpb.h | $(OUT)
	$(HOSTCC) $(CFLAGS) -o $@ apps/aanav/src/test_navpb.c apps/aanav/src/navpb.c

$(OUT)/test_urlpsa: apps/appserver/src/urlpsa/test_urlpsa.c apps/appserver/src/urlpsa/parse.c $(URLPSA_HDR) | $(OUT)
	$(HOSTCC) $(CFLAGS) -o $@ apps/appserver/src/urlpsa/test_urlpsa.c apps/appserver/src/urlpsa/parse.c

$(OUT)/test_elm327: apps/appserver/src/test_elm327.c $(BLUETOOTH_SRC) $(BLUETOOTH_HDR) | $(OUT)
	$(HOSTCC) $(CFLAGS) -o $@ apps/appserver/src/test_elm327.c $(BLUETOOTH_SRC)

$(OUT)/test_cluster: apps/appserver/src/test_cluster.c apps/appserver/src/cluster.c apps/appserver/src/sigmap.c apps/appserver/src/navmute.c apps/appserver/src/sensor.c apps/appserver/src/nav.c apps/appserver/src/media.c apps/appserver/src/hash.c common/wire.c \
                     apps/appserver/src/cluster.h apps/appserver/src/sigmap.h apps/appserver/src/navmute.h apps/appserver/src/nav.h apps/appserver/src/media.h common/wire.h | $(OUT)
	$(HOSTCC) $(CFLAGS) -pthread -o $@ apps/appserver/src/test_cluster.c apps/appserver/src/cluster.c apps/appserver/src/sigmap.c apps/appserver/src/navmute.c apps/appserver/src/sensor.c apps/appserver/src/nav.c apps/appserver/src/media.c apps/appserver/src/hash.c common/wire.c

$(OUT)/test_navmute: apps/appserver/src/test_navmute.c apps/appserver/src/navmute.c apps/appserver/src/navmute.h | $(OUT)
	$(HOSTCC) $(CFLAGS) -pthread -o $@ apps/appserver/src/test_navmute.c apps/appserver/src/navmute.c

SPEEDLIMIT_TEST := apps/appserver/src/test_speedlimit.c apps/appserver/src/speedlimit.c apps/appserver/src/speedmap.c apps/appserver/src/sensor.c apps/appserver/src/navmute.c common/wire.c
$(OUT)/test_speedlimit: $(SPEEDLIMIT_TEST) $(APPSERVER_HDR) | $(OUT)
	$(HOSTCC) $(CFLAGS) -pthread -o $@ $(SPEEDLIMIT_TEST) -lm -lrt

$(OUT)/test_media: apps/appserver/src/test_media.c apps/appserver/src/media.c apps/appserver/src/hash.c common/wire.c apps/appserver/src/media.h common/wire.h | $(OUT)
	$(HOSTCC) $(CFLAGS) -pthread -o $@ apps/appserver/src/test_media.c apps/appserver/src/media.c apps/appserver/src/hash.c common/wire.c
$(OUT)/test_securetime: tools/securetime/test_securetime.c tools/securetime/datetime.c tools/securetime/datetime.h | $(OUT)
	$(HOSTCC) $(CFLAGS) -o $@ tools/securetime/test_securetime.c tools/securetime/datetime.c

# One check-NAME per test, so that they can run side by side (make -j) and tools/build_nac.py
# can run only those whose sources changed. RUN=: builds a test without running it.
$(OUT)/test_logfilter: apps/appserver/src/test_logfilter.c apps/appserver/src/logfilter.c apps/appserver/src/logfilter.h | $(OUT)
	$(HOSTCC) $(CFLAGS) -o $@ apps/appserver/src/test_logfilter.c apps/appserver/src/logfilter.c -lm

# logfilter-host: the App service's log filter for logs that were copied already, on the build machine
$(OUT)/logfilter-host: tools/logfilter/logfilter_main.c apps/appserver/src/logfilter.c apps/appserver/src/logfilter.h | $(OUT)
	$(HOSTCC) $(CFLAGS) -Iapps/appserver/src -o $@ tools/logfilter/logfilter_main.c apps/appserver/src/logfilter.c -lm

RUN ?=
TESTS := topswipe liveview appserver urlpsa elm327 cluster navmute speedlimit media navpb nmelib duck securetime logfilter
.PHONY: list $(addprefix check-,$(TESTS))
test: $(addprefix check-,$(TESTS))

check-topswipe: $(OUT)/test_topswipe
	$(RUN) $(OUT)/test_topswipe

check-liveview: $(OUT)/test_deflate $(OUT)/liveview-host
	$(RUN) python3 tools/liveview/test_liveview.py $(OUT)

check-appserver: $(OUT)/appserver-host $(OUT)/vucspy-host $(OUT)/aanavmon-host
	$(RUN) python3 apps/appserver/src/test_appserver.py $(OUT)

check-urlpsa: $(OUT)/test_urlpsa
	$(RUN) $(OUT)/test_urlpsa

check-elm327: $(OUT)/test_elm327
	$(RUN) $(OUT)/test_elm327

check-cluster: $(OUT)/test_cluster
	$(RUN) $(OUT)/test_cluster

check-navmute: $(OUT)/test_navmute
	$(RUN) $(OUT)/test_navmute

check-speedlimit: $(OUT)/test_speedlimit
	$(RUN) $(OUT)/test_speedlimit

check-media: $(OUT)/test_media
	$(RUN) $(OUT)/test_media

check-navpb: $(OUT)/test_navpb
	$(RUN) $(OUT)/test_navpb

check-nmelib: $(OUT)/test_nmelib
	$(RUN) $(OUT)/test_nmelib

check-duck: $(OUT)/test_duck
	$(RUN) $(OUT)/test_duck

check-securetime: $(OUT)/test_securetime
	$(RUN) $(OUT)/test_securetime

check-logfilter: $(OUT)/test_logfilter
	$(RUN) $(OUT)/test_logfilter

# what there is to build and test, for tools/build_nac.py
list:
	@echo programs $(notdir $(PROGRAMS))
	@echo checks $(TESTS)

clean:
	rm -rf $(OUT)
