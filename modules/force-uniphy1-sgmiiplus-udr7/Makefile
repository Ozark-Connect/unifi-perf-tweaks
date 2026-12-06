ccflags-y += -I$(src)/../sfp-sgmiiplus
obj-m += force_uniphy1_sgmiiplus_udr7.o

KDIR ?= /lib/modules/$(shell uname -r)/build

all:
	$(MAKE) -C $(KDIR) M=$(PWD) modules

clean:
	$(MAKE) -C $(KDIR) M=$(PWD) clean
