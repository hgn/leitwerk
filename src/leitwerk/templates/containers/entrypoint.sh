#!/bin/sh
set -eu

# Bootstrap an isolated container-local keyring for agy without touching host D-Bus.
if [ "${FACTORY_START_KEYRING:-0}" = "1" ]; then
  mkdir -p "${HOME}/.local/share/keyrings"
  DBUS_SESSION_BUS_ADDRESS="$(dbus-daemon --session --print-address --fork)"
  export DBUS_SESSION_BUS_ADDRESS
  eval "$(printf 'factory-keyring\n' | gnome-keyring-daemon --unlock --components=secrets 2>/dev/null || true)"
fi

exec "$@"
