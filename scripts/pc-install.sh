#!/usr/bin/env bash
# 1) this laptop shares its internet over the cable (the installer downloads Debian through it)
echo "1/2  THIS LAPTOP's password (shares the internet over the cable to the PC):"
sudo sysctl -q -w net.ipv4.ip_forward=1 && sudo nft -f - <<'N' && echo "     internet sharing on"
table ip batsy_nat
delete table ip batsy_nat
table ip batsy_nat {
  chain post { type nat hook postrouting priority 100; ip saddr 10.10.10.0/24 ip daddr != 10.10.10.0/24 masquerade; }
}
N
echo; echo "2/2  Waiting for the PC to come back into its old Ubuntu (reboot it if it still shows the failed installer)..."
until timeout 3 bash -c '</dev/tcp/10.10.10.3/22' 2>/dev/null; do sleep 3; done; sleep 5
echo "     PC is up. Type the PC's password (bob) for sudo:"
ssh -t bob@10.10.10.3 'wget -qO /tmp/arm.sh http://10.10.10.2:8780/arm.sh && sudo bash /tmp/arm.sh'; touch /tmp/batsy-pc-armed.done
read -p "Press Enter to close..." _
