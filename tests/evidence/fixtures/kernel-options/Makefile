# Added to the made-up source tree so that it has the target that the kernel has: make O=DIR olddefconfig
olddefconfig:
	awk -f scripts/olddefconfig.awk drivers/example/Kconfig $(O)/.config >$(O)/.config.new
	mv $(O)/.config.new $(O)/.config
