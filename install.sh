#!/bin/sh
# Installs for the current user only. No root needed.
# Usage: ./install.sh [--no-autostart | --uninstall]
set -eu
NAME=jk-battery-indicator
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DATA=${XDG_DATA_HOME:-${HOME:?}/.local/share}
CONF=${XDG_CONFIG_HOME:-${HOME:?}/.config}
APP=$DATA/$NAME
MENU=$DATA/applications/$NAME.desktop
AUTO=$CONF/autostart/$NAME.desktop

case "${1:-}" in
--uninstall)
    rm -f "${MENU:?}" "${AUTO:?}"
    # Only files this installer or Python put there.
    for f in alerts config jkbms picker widget; do
        rm -f "${APP:?}/$f.py" "${APP:?}/__pycache__/$f".*.pyc
    done
    rmdir "${APP:?}/__pycache__" "${APP:?}" 2>/dev/null || true
    echo "Removed. If it is still running, choose Quit in its menu."
    echo "Your settings are still in $CONF/$NAME"
    exit ;;
""|--no-autostart) ;;
*) echo "Usage: $0 [--no-autostart | --uninstall]" >&2; exit 2 ;;
esac

if ! /usr/bin/python3 - <<'PY'
import ctypes, gi
gi.require_version("Gtk", "3.0")
gi.require_version("Notify", "0.7")
for name in ("libayatana-appindicator3.so.1", "libappindicator3.so.1"):
    try:
        ctypes.CDLL(name)
        break
    except OSError:
        pass
else:
    raise SystemExit("appindicator library not found")
PY
then
    echo "Some system packages are missing. On Ubuntu or Debian run:" >&2
    echo "  sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-notify-0.7 libayatana-appindicator3-1 bluez" >&2
    exit 1
fi

mkdir -p "$APP" "$DATA/applications"
cp "$HERE"/src/*.py "$APP/"
cat > "$MENU" <<DESKTOP
[Desktop Entry]
Type=Application
Name=JK Battery Indicator
Comment=JK BMS battery percentage in the top bar
Exec=/usr/bin/python3 "$APP/widget.py"
Icon=battery
Terminal=false
Categories=Utility;
DESKTOP
if [ "${1:-}" = --no-autostart ]; then
    rm -f "${AUTO:?}"
else
    mkdir -p "$CONF/autostart"
    cp "$MENU" "$AUTO"
fi
echo "Installed. Open \"JK Battery Indicator\" from your applications menu."
