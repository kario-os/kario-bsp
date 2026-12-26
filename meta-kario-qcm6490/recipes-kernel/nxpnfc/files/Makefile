# Both of NXP's drivers in one external build (Kbuild): oe-core's module
# class runs "make" and "make modules_install" here with KERNEL_SRC and O.
# Their Kbuild files build what the kernel's Kconfig would have chosen.
KERNEL_SRC ?= /lib/modules/$(shell uname -r)/build
OPTIONS := CONFIG_NXP_NFC_I2C=m CONFIG_NXP_ESE_P73=m

all:
	$(MAKE) -C $(KERNEL_SRC) M=$(CURDIR) $(OPTIONS) modules

modules_install:
	$(MAKE) -C $(KERNEL_SRC) M=$(CURDIR) $(OPTIONS) modules_install

clean:
	$(MAKE) -C $(KERNEL_SRC) M=$(CURDIR) $(OPTIONS) clean
