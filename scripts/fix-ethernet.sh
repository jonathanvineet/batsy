#!/usr/bin/env bash
# The Dell's Realtek RTL8101 drops its link: switch off its power saving (EEE and PCIe ASPM), now and at every boot.
echo "This laptop's password (fixes the network port dropping):"
DEV=$(basename "$(readlink -f /sys/class/net/enp1s0/device)")
sudo bash -c "
ethtool --set-eee enp1s0 eee off 2>/dev/null && echo 'energy-saving ethernet: off'
for f in l1_aspm l1_1_aspm l1_2_aspm l0s_aspm; do [ -w /sys/bus/pci/devices/$DEV/link/\$f ] && echo 0 > /sys/bus/pci/devices/$DEV/link/\$f; done; echo 'PCIe power saving for the port: off'
cat > /etc/udev/rules.d/80-batsy-ethernet.rules <<R
ACTION==\"add\", SUBSYSTEM==\"net\", KERNEL==\"enp1s0\", RUN+=\"/usr/sbin/ethtool --set-eee enp1s0 eee off\"
ACTION==\"add\", SUBSYSTEM==\"pci\", KERNEL==\"$DEV\", RUN+=\"/bin/sh -c 'for f in l1_aspm l1_1_aspm l1_2_aspm l0s_aspm; do echo 0 > /sys/bus/pci/devices/$DEV/link/\\\$f 2>/dev/null; done'\"
R
nmcli connection modify 'Wired connection 1' 802-3-ethernet.wake-on-lan ignore 2>/dev/null
ip link set enp1s0 down; sleep 1; ip link set enp1s0 up
# keep sharing the internet with batcave after reboots too
echo 'net.ipv4.ip_forward = 1' > /etc/sysctl.d/91-batsy-share.conf
mkdir -p /etc/nftables.d
printf 'table ip batsy_nat {\n chain post { type nat hook postrouting priority 100; ip saddr 10.10.10.0/24 ip daddr != 10.10.10.0/24 masquerade; }\n}\n' > /etc/batsy-nat.nft
printf '[Unit]\nDescription=Batsy: share internet with batcave and the HP over the cable\nAfter=network.target\n[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/usr/sbin/nft -f /etc/batsy-nat.nft\n[Install]\nWantedBy=multi-user.target\n' > /etc/systemd/system/batsy-nat.service
nft delete table ip batsy_nat 2>/dev/null; systemctl daemon-reload; systemctl enable --now batsy-nat.service && echo 'internet sharing: permanent'
"
touch /tmp/batsy-eth.done
read -p "Done. Press Enter to close..." _
