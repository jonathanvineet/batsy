#!/usr/bin/env bash
echo "Erasing the dying /batman disk on the PC (sda, 500 GB WD). Type the PC's password (bob) for sudo."; echo
ssh -t bob@10.10.10.3 'sudo bash -c "
set -e
lsblk -dno MODEL /dev/sda | grep -q WD5000 || { echo \"sda is not the WD 500 GB disk: stopping, nothing erased\"; exit 1; }
umount /batman 2>/dev/null || true
sed -i.bak \"/[[:space:]]\/batman[[:space:]]/d\" /etc/fstab
systemctl daemon-reload; systemctl reset-failed batman.mount 2>/dev/null || true
wipefs -a -f /dev/sda1 /dev/sda || true
dd if=/dev/zero of=/dev/sda bs=1M count=16 conv=fsync status=none || true
partprobe /dev/sda 2>/dev/null || true
echo; echo \"== erased; disk health:\"
command -v smartctl >/dev/null || apt-get install -y smartmontools >/dev/null 2>&1
smartctl -H -A /dev/sda | grep -E \"overall|Reallocated_Sector|Current_Pending|Offline_Uncorrect|Power_On_Hours\"
echo; lsblk -e7 -o NAME,SIZE,FSTYPE,MOUNTPOINTS
"' && touch /tmp/batsy-batman-erased.done
read -p "Press Enter to close..." _
