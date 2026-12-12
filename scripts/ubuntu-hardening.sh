#!/usr/bin/env bash
# Batsy laptop: never sleep, lid-closed operation, and barriers against another crash. Needs your password once.
#   bash ~/batsy/scripts/ubuntu-hardening.sh
set -u
say() { printf '\n\033[1;35m==> %s\033[0m\n' "$*"; }
ME="${SUDO_USER:-$USER}"
sudo -v || exit 1
( while true; do sudo -n true; sleep 50; done ) 2>/dev/null & KEEP=$!
trap 'kill $KEEP 2>/dev/null' EXIT
REPORT=/home/$ME/.local/share/batsy/health-report.txt

say "Removing Spotify's broken apt source (Spotify runs from Flathub)"
sudo rm -f /etc/apt/sources.list.d/spotify.list /etc/apt/trusted.gpg.d/spotify.gpg
sudo apt-get update -qq

say "Tools: rsync (failover hand-back), smartmontools (disk health), thermald (heat), sqlite3"
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y rsync smartmontools thermald sqlite3 >/dev/null && echo "  installed"

say "Never sleep; closing the lid does nothing (Batsy keeps running)"
sudo mkdir -p /etc/systemd/logind.conf.d
sudo tee /etc/systemd/logind.conf.d/batsy-lid.conf >/dev/null <<'EOF'
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
IdleAction=ignore
EOF
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target
sudo systemctl kill -s HUP systemd-logind   # reloads the lid setting without logging you out

say "Crash barriers"
# a kernel panic or a hard lockup reboots by itself (then Batsy comes back) instead of sitting frozen
sudo tee /etc/sysctl.d/90-batsy.conf >/dev/null <<'EOF'
kernel.panic = 10
kernel.panic_on_oops = 1
kernel.softlockup_panic = 1
kernel.hung_task_panic = 0
vm.swappiness = 20
EOF
sudo sysctl -q --system
# the journal survives reboots, so the next crash can be read afterwards
sudo mkdir -p /var/log/journal && sudo systemd-tmpfiles --create --prefix /var/log/journal 2>/dev/null
sudo sed -i 's/^#\?Storage=.*/Storage=persistent/' /etc/systemd/journald.conf && sudo systemctl restart systemd-journald
# out of memory: the biggest offender is stopped early, not the whole desktop frozen
sudo systemctl enable --now systemd-oomd 2>/dev/null || true
# heat: Intel's thermal daemon throttles smoothly before the CPU hits its limit
sudo systemctl enable --now thermald
# SSD upkeep and the filesystem checked at every boot if anything was wrong
sudo systemctl enable --now fstrim.timer
sudo tune2fs -e remount-ro -c 20 "$(findmnt -no SOURCE /)" >/dev/null && echo "  filesystem: checked every 20 boots, read-only on errors (no silent corruption)"
# a hardware watchdog: if the whole system freezes, the chip reboots it
if ls /dev/watchdog* >/dev/null 2>&1; then
  sudo sed -i 's/^#\?RuntimeWatchdogSec=.*/RuntimeWatchdogSec=30s/; s/^#\?RebootWatchdogSec=.*/RebootWatchdogSec=2min/' /etc/systemd/system.conf
  sudo systemctl daemon-reexec && echo "  hardware watchdog on (30 s)"
fi

say "Disk health (SMART) and alerts"
DISK=$(lsblk -ndo PKNAME "$(findmnt -no SOURCE /)" | head -1)
sudo smartctl -t short "/dev/$DISK" >/dev/null 2>&1
echo "DEVICESCAN -a -o on -S on -n standby,q -s (S/../.././02|L/../../6/03) -W 4,55,65 -m root -M exec /usr/share/smartmontools/smartd-runner" | sudo tee /etc/smartd.conf >/dev/null
sudo systemctl enable --now smartmontools 2>/dev/null || sudo systemctl enable --now smartd 2>/dev/null || true
{
  echo "=== Batsy laptop health report $(date) ==="
  echo; echo "--- disk /dev/$DISK ---"; sudo smartctl -i -H -A "/dev/$DISK"
  echo; echo "--- filesystem ---"; sudo tune2fs -l "$(findmnt -no SOURCE /)" | grep -E "state|errors|Mount count|Last checked|FS Error"
  echo; echo "--- kernel errors this boot ---"; sudo journalctl -k -b -p err --no-pager | tail -40
  echo; echo "--- memory errors ---"; sudo journalctl -b --no-pager | grep -iE "EDAC|machine check|mce:|Hardware Error" | tail -10
  echo; echo "--- temperatures ---"; sensors 2>/dev/null
  echo; echo "--- battery ---"; upower -i "$(upower -e | grep BAT | head -1)" 2>/dev/null | grep -E "capacity|state|energy-full"
} > "$REPORT" 2>&1
sudo chown "$ME:$ME" "$REPORT"
echo "  report written: $REPORT"

touch /tmp/batsy-hardening.done
say "Done. You can close this window."
read -r -p "Press Enter to close..." _
