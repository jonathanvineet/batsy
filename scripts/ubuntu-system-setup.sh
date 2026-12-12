#!/usr/bin/env bash
# Batsy: the parts of install.sh that need root, translated for Ubuntu (26.04).
# Run in a terminal:  bash ~/batsy/scripts/ubuntu-system-setup.sh   (asks for your password once)
set -u
say() { printf '\n\033[1;35m==> %s\033[0m\n' "$*"; }
ME="${SUDO_USER:-$USER}"
sudo -v || exit 1
# keep sudo alive while this runs
( while true; do sudo -n true; sleep 50; done ) 2>/dev/null & KEEP=$!
trap 'kill $KEEP 2>/dev/null' EXIT

say "System packages"
sudo apt-get update
PKGS=(python3-pip python3-dev python3-venv build-essential portaudio19-dev libportaudio2 espeak-ng
      wireplumber pipewire-bin alsa-utils pulseaudio-utils libnotify-bin ffmpeg gnome-screenshot brightnessctl playerctl
      lm-sensors ydotool v4l-utils unzip zstd curl git jq tesseract-ocr tesseract-ocr-eng
      libxcb-cursor0 libxkbcommon-x11-0 qt6-wayland libnss3 libxcomposite1 libxdamage1 libxrandr2
      libxtst6 libxkbfile1 libxshmfence1 libgbm1 libgl1-mesa-dri libegl1
      openssh-client openssh-server sshpass wakeonlan android-tools-adb flatpak nmap avahi-utils
      gnome-shell-extension-prefs dbus-x11)
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "${PKGS[@]}" || \
  for p in "${PKGS[@]}"; do sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "$p" >/dev/null 2>&1 || echo "  (skipped $p)"; done
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y libasound2t64 || sudo apt-get install -y libasound2 || true

say "Arduino serial ports (dialout) and services that survive logout (linger)"
sudo usermod -aG dialout,input "$ME" || true
sudo loginctl enable-linger "$ME" || true
sudo systemctl enable --now ydotool 2>/dev/null || true

say "Tailscale"
if ! command -v tailscale >/dev/null; then
  curl -fsSL https://tailscale.com/install.sh | sh || {
    echo "  repo install failed; installing the static build"
    T=$(mktemp -d); curl -fL -o "$T/ts.tgz" https://pkgs.tailscale.com/stable/tailscale_latest_amd64.tgz &&
    tar xzf "$T/ts.tgz" -C "$T" && D=$(ls -d "$T"/tailscale_*/) &&
    sudo install -m755 "$D/tailscale" /usr/bin/tailscale && sudo install -m755 "$D/tailscaled" /usr/sbin/tailscaled &&
    sudo cp "$D/systemd/tailscaled.service" /etc/systemd/system/ &&
    sudo cp "$D/systemd/tailscaled.defaults" /etc/default/tailscaled && sudo systemctl daemon-reload; }
fi
sudo systemctl enable --now tailscaled

say "Spotify"
if ! command -v spotify >/dev/null; then
  curl -fsSL https://download.spotify.com/debian/pubkey_C85668DF69375001.gpg | sudo gpg --dearmor --yes -o /etc/apt/trusted.gpg.d/spotify.gpg &&
  echo "deb https://repository.spotify.com stable non-free" | sudo tee /etc/apt/sources.list.d/spotify.list >/dev/null &&
  sudo apt-get update && sudo apt-get install -y spotify-client || {
    echo "  apt repo failed; using Flathub"
    sudo flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
    sudo flatpak install -y flathub com.spotify.Client; }
fi

say "Ollama (local AI fallback)"
if ! command -v ollama >/dev/null; then curl -fsSL https://ollama.com/install.sh | sh; fi
sudo systemctl enable --now ollama 2>/dev/null || true

say "OrcaSlicer (slicing, flatpak)"
sudo flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
sudo flatpak install -y flathub com.orcaslicer.OrcaSlicer || echo "  (OrcaSlicer skipped)"

say "Signing in to Tailscale: a browser opens, sign in with cvineetjonathan's account (same as the Mac)"
sudo tailscale up --ssh --operator="$ME" --accept-routes || sudo tailscale up --operator="$ME"
sudo tailscale set --operator="$ME" || true
tailscale status | head -30

touch /tmp/batsy-system-setup.done
say "System setup finished. You can close this window."
read -r -p "Press Enter to close..." _
