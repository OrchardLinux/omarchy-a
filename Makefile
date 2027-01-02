# Omarchy A's own files, as the omarchy-a package installs them. The recipe
# (OrchardLinux/packages, packages/omarchy-a/arch/PKGBUILD) fetches the pinned
# sources and runs, in this tree:
#
#   make WVKBD=<wvkbd 0.20 source> WTYPE=<wtype 0.4 source>
#   make install DESTDIR=<root> OMARCHY=<upstream Omarchy at desktop/upstream.lock>
#
# The compiles include the CS42L75 microphone filter, the on-screen keyboard (wvkbd with this repository's
# patches) and its controller, the startup cursor helper (wtype), the
# mute-switch and power-control helpers, the rotation and auto-brightness
# daemons, the shell's socket client (omarchy-shell-ipc), the app scope helper
# (omarchy-uwsm-app, against libsystemd), the Bluetooth
# pairing helper, the power daemon and the Wi-Fi search after sleep
# (omarchy-bluetooth-pair, omarchy-powerd and omarchy-wifi-wake, against
# libsystemd's sd-bus: the recipe's makedepends); desktop/install-tree puts every file in place.

BUILD ?= build
CC ?= cc
CFLAGS ?= -O2
# Arm's Cortex-A53 needs it (erratum 843419), and Arch Linux ARM's gcc leaves it out.
# Packed relative relocations move the code after ld has looked for the sequence.
ifneq ($(filter aarch64%,$(shell $(CC) -dumpmachine)),)
override LDFLAGS += -Wl,--fix-cortex-a53-843419 -Wl,-z,nopack-relative-relocs
export LDFLAGS
endif
PKG_CONFIG ?= pkg-config

all: $(BUILD)/cs42l75-microphone.so $(BUILD)/xr-hapticsd $(BUILD)/wvkbd-mobintl $(BUILD)/wtype $(BUILD)/omarchy-powerd $(BUILD)/omarchy-powerprofilesd $(BUILD)/powerprofilesctl $(BUILD)/omarchy-bluetooth-pair $(BUILD)/omarchy-wifi-wake $(BUILD)/omarchy-mute-switch $(BUILD)/omarchy-powerctl $(BUILD)/omarchy-keyboard $(BUILD)/arch-ipad-rotate-output $(BUILD)/arch-ipad-auto-brightness $(BUILD)/omarchy-nightlight $(BUILD)/omarchy-desktop-ready $(BUILD)/omarchy-rotation-lock $(BUILD)/omarchy-launcher-recent-files $(BUILD)/omarchy-render-labwc-theme $(BUILD)/omarchy-render-labwc-buttons $(BUILD)/omarchy-shell-ipc $(BUILD)/uwsm-app-fast

# Keep the roundings of the individual EQ, gain and limiter nodes.
$(BUILD)/cs42l75-microphone.so: desktop/configuration/cs42l75-microphone.c desktop/configuration/cs42l75-ladspa.h
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c99 -Wall -Wextra -Werror -fPIC -fvisibility=hidden \
		-fno-fast-math -ffp-contract=off -fno-math-errno -shared $< $(LDFLAGS) -Wl,-z,defs -lm -o $@

$(BUILD)/xr-hapticsd: desktop/configuration/xr-hapticsd.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $$($(PKG_CONFIG) --cflags --libs libpipewire-0.3) -lm $(LDFLAGS) -o $@

$(BUILD)/omarchy-powerd: desktop/configuration/powerd.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 -DHAVE_SD_BUS $< \
		$$($(PKG_CONFIG) --cflags --libs libsystemd) -lpthread -lm $(LDFLAGS) -o $@

$(BUILD)/omarchy-powerprofilesd: desktop/configuration/powerprofilesd.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< \
		$$($(PKG_CONFIG) --cflags --libs libsystemd) $(LDFLAGS) -o $@

$(BUILD)/powerprofilesctl: desktop/configuration/powerprofilesctl.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< \
		$$($(PKG_CONFIG) --cflags --libs libsystemd) $(LDFLAGS) -o $@

$(BUILD)/omarchy-bluetooth-pair: desktop/configuration/bluetooth-pair.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< \
		$$($(PKG_CONFIG) --cflags --libs libsystemd) $(LDFLAGS) -o $@

$(BUILD)/omarchy-wifi-wake: desktop/configuration/wifi-wake.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< \
		$$($(PKG_CONFIG) --cflags --libs libsystemd) $(LDFLAGS) -o $@

$(BUILD)/omarchy-mute-switch: desktop/configuration/mute-switch.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -std=c99 desktop/configuration/mute-switch.c $(LDFLAGS) -o $@

$(BUILD)/omarchy-powerctl: desktop/configuration/powerctl.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -std=c99 desktop/configuration/powerctl.c $(LDFLAGS) -o $@

$(BUILD)/omarchy-keyboard: desktop/configuration/keyboard.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< $(LDFLAGS) -o $@

$(BUILD)/arch-ipad-rotate-output: desktop/configuration/rotate-output.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< $(LDFLAGS) -lm -o $@

$(BUILD)/arch-ipad-auto-brightness: desktop/configuration/auto-brightness.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< $(LDFLAGS) -lm -o $@

$(BUILD)/omarchy-nightlight: desktop/configuration/nightlight.c desktop/configuration/protocols/wlr-gamma-control-unstable-v1.xml
	mkdir -p $(BUILD)/nightlight-protocol
	wayland-scanner client-header desktop/configuration/protocols/wlr-gamma-control-unstable-v1.xml $(BUILD)/nightlight-protocol/wlr-gamma-control-unstable-v1-client-protocol.h
	wayland-scanner private-code desktop/configuration/protocols/wlr-gamma-control-unstable-v1.xml $(BUILD)/nightlight-protocol/wlr-gamma-control-unstable-v1-protocol.c
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 -I$(BUILD)/nightlight-protocol $< \
		$(BUILD)/nightlight-protocol/wlr-gamma-control-unstable-v1-protocol.c \
		$$($(PKG_CONFIG) --cflags --libs wayland-client) $(LDFLAGS) -lm -o $@

$(BUILD)/omarchy-desktop-ready: desktop/configuration/desktop-ready.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< $(LDFLAGS) -o $@

$(BUILD)/omarchy-rotation-lock: desktop/configuration/rotation-lock.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< $(LDFLAGS) -o $@

$(BUILD)/omarchy-launcher-recent-files: desktop/configuration/launcher-recent-files.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< $(LDFLAGS) -o $@

$(BUILD)/omarchy-render-labwc-theme: desktop/configuration/render-labwc-theme.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< $(LDFLAGS) -o $@

$(BUILD)/omarchy-render-labwc-buttons: desktop/configuration/render-labwc-buttons.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) -Wall -Wextra -Werror -std=c99 $< $(LDFLAGS) -o $@

$(BUILD)/omarchy-shell-ipc: desktop/ipc/client.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $(LDFLAGS) -o $@

$(BUILD)/uwsm-app-fast: desktop/shell/src/uwsm-app-fast.c
	mkdir -p $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $< $$($(PKG_CONFIG) --cflags --libs libsystemd) $(LDFLAGS) -o $@

$(BUILD)/wvkbd-mobintl:
	@test -d "$(WVKBD)" || { echo 'Set WVKBD to the wvkbd v0.20 source' >&2; exit 1; }
	@grep -q preferred_buffer_scale /usr/include/wayland-client-protocol.h || \
		{ echo 'Wayland headers lack the required surface scale events' >&2; exit 1; }
	rm -rf $(BUILD)/wvkbd
	mkdir -p $(BUILD)
	cp -R "$(WVKBD)" $(BUILD)/wvkbd
	patch --batch --fuzz=0 -d $(BUILD)/wvkbd -p1 < desktop/keyboard/wvkbd-0.20.patch
	patch --batch --fuzz=0 -d $(BUILD)/wvkbd -p1 < desktop/keyboard/wvkbd-0.20-layout.patch
	patch --batch --fuzz=0 -d $(BUILD)/wvkbd -p1 < desktop/keyboard/wvkbd-0.20-feedback.patch
	$(MAKE) -C $(BUILD)/wvkbd wvkbd-mobintl
	cp $(BUILD)/wvkbd/wvkbd-mobintl $@

$(BUILD)/wtype:
	@test -d "$(WTYPE)" || { echo 'Set WTYPE to the wtype 0.4 source' >&2; exit 1; }
	rm -rf $(BUILD)/wtype-source
	mkdir -p $(BUILD)
	cp -R "$(WTYPE)" $(BUILD)/wtype-source
	cd $(BUILD)/wtype-source && \
		wayland-scanner private-code protocol/virtual-keyboard-unstable-v1.xml virtual-keyboard-unstable-v1-protocol.c && \
		wayland-scanner client-header protocol/virtual-keyboard-unstable-v1.xml virtual-keyboard-unstable-v1-client-protocol.h && \
		$(CC) $(CPPFLAGS) $(CFLAGS) '-DVERSION="0.4"' -I. main.c virtual-keyboard-unstable-v1-protocol.c \
			$$($(PKG_CONFIG) --cflags --libs wayland-client wayland-cursor xkbcommon) -lrt $(LDFLAGS) -o ../wtype
	# Its license, with the virtual keyboard protocol's notice.
	{ cat $(BUILD)/wtype-source/LICENSE; printf '\nVirtual keyboard protocol:\n\n'; \
	  sed -n '/<copyright>/,/<\/copyright>/{/copyright>/d;s/^[[:space:]]*//;p;}' \
	    $(BUILD)/wtype-source/protocol/virtual-keyboard-unstable-v1.xml; } > $(BUILD)/wtype.LICENSE

install: all
	@test -n "$(DESTDIR)" || { echo 'Set DESTDIR' >&2; exit 1; }
	desktop/install-tree "$(DESTDIR)" "$(BUILD)" "$(OMARCHY)" "$(DBUS_NEXT)"

clean:
	rm -rf $(BUILD)

.PHONY: all install clean
