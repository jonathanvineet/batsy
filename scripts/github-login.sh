#!/usr/bin/env bash
# One-time: GitHub sign-in on this laptop, so Batsy can push (batsy and the Brain vault).
echo "Installing the GitHub CLI (needs your password)..."
sudo apt-get install -y gh >/dev/null 2>&1 || sudo apt-get install -y gh
echo; echo "Sign in as jonathanvineet: pick GitHub.com, HTTPS, and 'Login with a web browser'."
gh auth login --hostname github.com --git-protocol https --web && gh auth setup-git && touch /tmp/batsy-gh.done
gh auth status
read -p "Done. Press Enter to close..." _
