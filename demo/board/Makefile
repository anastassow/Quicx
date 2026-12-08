# rover: the board demo. Needs MuJoCo's C library; by default the one the
# repository's Python venv installed (pip install mujoco). Point MUJOCO_DIR
# at another install that has include/ and libmujoco next to each other.
ROOT       = ../..
MUJOCO_DIR ?= $(shell $(ROOT)/.venv/bin/python -c "import mujoco, os; print(os.path.dirname(mujoco.__file__))")
MUJOCO_LIB  = $(firstword $(wildcard $(MUJOCO_DIR)/libmujoco*.dylib $(MUJOCO_DIR)/libmujoco.so*))

CFLAGS = -std=gnu11 -O2 -Wall -Wextra -I$(ROOT)/src -I$(MUJOCO_DIR)/include

.PHONY: all quicxd clean

all: rover quicxd

rover: rover.c $(ROOT)/src/client/quicx_client.c $(ROOT)/src/client/quicx_client.h
	$(CC) $(CFLAGS) rover.c $(ROOT)/src/client/quicx_client.c \
	    $(MUJOCO_LIB) -Wl,-rpath,$(MUJOCO_DIR) -lpthread -lm -o $@
ifeq ($(shell uname),Darwin)
	@# the pip build of MuJoCo names its library inside a framework; point at the file itself
	install_name_tool -change @rpath/mujoco.framework/Versions/A/$(notdir $(MUJOCO_LIB)) \
	    @rpath/$(notdir $(MUJOCO_LIB)) $@ 2>/dev/null
	codesign -f -s - $@ 2>/dev/null
endif

quicxd:
	$(MAKE) -C $(ROOT) quicxd

clean:
	rm -f rover
