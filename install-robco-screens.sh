#!/usr/bin/env bash
# Installs the ROBCO screens: setup, monitor, hack game, files, wifi, logs, editor, security logs, saver, boot sequence, lock and the Option ===> main menu.
# Run from the folder that holds the .py files:   bash install-robco-screens.sh
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
FILES="robco_ui.py robco-setup.py robco-monitor.py robco-hack.py robco-files.py robco-wifi.py robco-journal.py robco-saver.py robco-boot.py robco-lock.py robco-edit.py robco-syslog.py robco-notes.py robco-calc.py robco-update.py robco-backup.py robco-ticker.py robco-code.py robco-sound.py robco-web.py robco-main.py"

for f in $FILES; do
  if [ ! -f "$HERE/$f" ]; then
    echo "Missing $f next to this script. Put all the files in one folder and try again."
    exit 1
  fi
done

pkill -f robco-sound.py 2>/dev/null || true   # restart the sound engine with the new version
for f in $FILES; do cp "$HERE/$f" "$HOME/$f"; done
rm -f "$HOME"/.config/robco/*-click.wav "$HOME"/.config/robco/*-clack.wav   # old per-key sound files, no longer used
chmod +x "$HOME"/robco-*.py
# NetNavigator: the built-in web sites are replaced on every install; your own ~/my-web is never overwritten
if [ -d "$HERE/web" ]; then rm -rf "$HOME/robco-web"; cp -r "$HERE/web" "$HOME/robco-web"; fi
if [ -d "$HERE/my-web-default" ]; then
  (cd "$HERE/my-web-default" && find . -type f | while read -r f; do
    [ -e "$HOME/my-web/$f" ] || { mkdir -p "$HOME/my-web/$(dirname "$f")"; cp "$f" "$HOME/my-web/$f"; }
  done)
fi
if [ -d "$HERE/guides" ]; then mkdir -p "$HOME/robco-guides"; cp "$HERE"/guides/*.txt "$HOME/robco-guides/"; fi
echo "Installed screens in your home folder."

# --- old green menu: point option 3 at the new monitor, add option 6 (setup) ---
MENU="$HOME/ibm-menu.sh"
if [ -f "$MENU" ]; then
  [ -f "$MENU.bak" ] || cp "$MENU" "$MENU.bak"
  sed -i 's|^    3) htop ;;|    3) python3 ~/robco-monitor.py ;;|' "$MENU"
  if ! grep -q "robco-setup.py" "$MENU"; then
    sed -i 's|^  echo " 5. SHUTDOWN"|&\n  echo " 6. SYSTEM SETUP"|; s|^    5) systemctl poweroff ;;|&\n    6) python3 ~/robco-setup.py ;;|' "$MENU"
  fi
  echo "Updated ~/ibm-menu.sh (it stays as your fallback menu)."
fi

# --- login: start the new main menu, fall back to the old menu if it ever crashes ---
ZP="$HOME/.zprofile"
if [ -f "$ZP" ] && grep -q "robco-main.py" "$ZP"; then
  if ! grep -q "robco-boot.py" "$ZP"; then
    [ -f "$ZP.bak" ] || cp "$ZP" "$ZP.bak"
    sed -i 's|python3 ~/robco-main.py|python3 ~/robco-boot.py; python3 ~/robco-main.py|' "$ZP"
    echo "~/.zprofile now plays the boot sequence before the menu (turn it off in Settings)."
  else
    echo "~/.zprofile already starts the boot sequence and the main menu."
  fi
elif [ -f "$ZP" ] && grep -q 'exec ~/ibm-menu.sh' "$ZP"; then
  cp "$ZP" "$ZP.bak"
  sed -i 's|exec ~/ibm-menu.sh|{ python3 ~/robco-boot.py; python3 ~/robco-main.py \&\& exit; exec ~/ibm-menu.sh; }|' "$ZP"
  if grep -q "robco-main.py" "$ZP"; then
    echo "~/.zprofile now starts the new main menu (backup: ~/.zprofile.bak)."
  else
    mv "$ZP.bak" "$ZP"
    echo "Could not patch ~/.zprofile, restored your original."
  fi
else
  echo "Did not find the menu line in ~/.zprofile, so login is unchanged."
  echo "You can start the new menu any time with:  python3 ~/robco-main.py"
fi
echo "Done."
