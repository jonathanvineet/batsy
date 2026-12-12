#!/usr/bin/env bash
echo "Waiting for the desktop PC (10.10.10.3)... wake it up (press its power button / move its mouse)."
until timeout 2 bash -c 'echo > /dev/tcp/10.10.10.3/22' 2>/dev/null; do sleep 2; printf .; done
echo; echo "PC is up. Type bob's PC password:"
ssh-copy-id -o StrictHostKeyChecking=accept-new bob@10.10.10.3 && touch /tmp/batsy-pc-key.done
read -p "Done. Press Enter to close..." _
