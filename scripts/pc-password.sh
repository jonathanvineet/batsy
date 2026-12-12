#!/usr/bin/env bash
echo "Batsy needs the PC's password once (user bob at 10.10.10.3), sent from the HP."
echo "(The PC is blocking this laptop for a while after Batsy's failed tries.)"; echo
ssh -t jonathan@10.10.10.4 'ssh-copy-id -i ~/.ssh/id_ed25519.pub -o StrictHostKeyChecking=accept-new bob@10.10.10.3' \
  && ssh jonathan@10.10.10.4 'ssh -o BatchMode=yes bob@10.10.10.3 "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"' < ~/.ssh/id_ed25519.pub \
  && touch /tmp/batsy-pc-key.done && echo "Done: the laptop and the HP can both reach the PC now."
read -p "Press Enter to close..." _
