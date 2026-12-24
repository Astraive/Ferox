#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from archiso v92; changed for Ferox in December 2026.
# shellcheck disable=SC2034  # mkarchiso sources this file and reads the variables.

# Every value is fixed: nothing here may depend on the build's date or host.
iso_name="ferox"
iso_version="0.1.0-alpha.1"
iso_label="FEROX_010A1"
iso_publisher="Ferox <https://github.com/Astraive/Ferox>"
iso_application="Ferox Linux live medium (prototype)"
install_dir="ferox"
arch="x86_64"
bootmodes=('bios.syslinux'
           'uefi.systemd-boot')
pacman_conf="pacman.conf"
airootfs_image_type="squashfs"
# zstd rather than xz: several times faster to build and to unpack, for a somewhat larger image.
airootfs_image_tool_options=('-comp' 'zstd' '-Xcompression-level' '15' '-b' '1M')
# mkarchiso copies the overlay without its file modes, so executables must be listed.
file_permissions=(
  ["/etc/grub.d/01_ferox_serial"]="0:0:755"
  ["/etc/grub.d/42_ferox_snapshots"]="0:0:755"
  ["/etc/initcpio/hooks/ferox-live"]="0:0:755"
  ["/etc/sudoers.d"]="0:0:750"
  ["/etc/sudoers.d/10-ferox-live"]="0:0:440"
  ["/usr/lib/ferox/compare-copy"]="0:0:755"
  ["/usr/lib/ferox/live-started"]="0:0:755"
  ["/usr/lib/ferox/rescue-login"]="0:0:755"
  ["/usr/local/bin/ferox-install"]="0:0:755"
  ["/usr/local/bin/ferox-restore"]="0:0:755"
  ["/usr/local/bin/ferox-status"]="0:0:755"
)
