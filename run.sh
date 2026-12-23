#!/usr/bin/env bash
# Open Cue Player launcher for Linux and macOS.
# First run sets up a private Python environment in .venv (needs internet once).
# After that it only reinstalls when requirements.txt actually changes.
set -e
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"

if [ "$(uname)" = "Darwin" ]; then
    # let python-mpv find Homebrew's libmpv
    export DYLD_FALLBACK_LIBRARY_PATH="/opt/homebrew/lib:/usr/local/lib:${DYLD_FALLBACK_LIBRARY_PATH}"
fi
# Don't let the audio library try to launch a JACK server on start-up.
export JACK_NO_START_SERVER=1

# ./run.sh --install-launcher   adds Open Cue Player, with its icon, to the
# applications menu and the desktop (Linux). Run it again after moving the folder.
if [ "$1" = "--install-launcher" ]; then
    if [ "$(uname)" = "Darwin" ]; then
        echo "On a Mac, use the Mac app from the Releases page: it has its icon."
        exit 1
    fi
    HERE="$(pwd)"
    DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
    for n in 16 24 32 48 64 128 256 512; do
        mkdir -p "$DATA/icons/hicolor/${n}x${n}/apps"
        cp "opencue/icons/open-cue-player-$n.png" "$DATA/icons/hicolor/${n}x${n}/apps/open-cue-player.png"
    done
    mkdir -p "$DATA/icons/hicolor/scalable/apps" "$DATA/applications"
    cp opencue/icons/open-cue-player.svg "$DATA/icons/hicolor/scalable/apps/open-cue-player.svg"
    ENTRY="$DATA/applications/open-cue-player.desktop"
    cat > "$ENTRY" <<EOF
[Desktop Entry]
Type=Application
Name=Open Cue Player
GenericName=Cue Player
Comment=Play sound and video cues for theater and live shows
Exec="$HERE/run.sh" %f
Path=$HERE
Icon=open-cue-player
Terminal=false
Categories=AudioVideo;Audio;Video;Player;
StartupWMClass=OpenCuePlayer
EOF
    chmod +x "$ENTRY"
    echo "Added to the applications menu."
    DESK="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
    [ -n "$DESK" ] || DESK="$HOME/Desktop"
    if [ -d "$DESK" ]; then
        cp "$ENTRY" "$DESK/open-cue-player.desktop"
        chmod +x "$DESK/open-cue-player.desktop"
        # GNOME: mark it trusted so it opens on double-click
        gio set "$DESK/open-cue-player.desktop" metadata::trusted true 2>/dev/null || true
        echo "Added to the desktop ($DESK)."
    fi
    update-desktop-database -q "$DATA/applications" 2>/dev/null || true
    exit 0
fi

new_enough() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; }

if [ ! -x .venv/bin/python ] || ! new_enough .venv/bin/python \
        || ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    # (also repairs a half-made environment, e.g. from a run before python3-venv was installed,
    # and replaces one made with a Python that is now too old)
    if ! new_enough "$PY"; then
        echo "Open Cue Player needs Python 3.12 or newer. This is: $("$PY" --version 2>&1)"
        echo "If you have a newer one, name it, for example:  PYTHON=python3.12 ./run.sh"
        exit 1
    fi
    rm -rf .venv
    echo "First run: setting up Open Cue Player (one time only)..."
    if ! "$PY" -m venv .venv; then
        echo
        echo "Could not create the Python environment."
        echo "On Ubuntu:  sudo apt install python3-venv"
        exit 1
    fi
fi

WANT="$(cksum < requirements.txt)"
if [ "$(cat .venv/.installed 2>/dev/null)" != "$WANT" ]; then
    echo "Installing the Python parts (only after the first download or an update that needs it)..."
    .venv/bin/python -m pip install -r requirements.txt --quiet --disable-pip-version-check
    echo "$WANT" > .venv/.installed
    # Friendly checks for the two system libraries pip can't install (only here, not every launch).
    if ! .venv/bin/python -c "import sounddevice" 2>/dev/null; then
        echo "NOTE: PortAudio is missing, so there will be no sound."
        echo "      On Ubuntu:  sudo apt install libportaudio2"
    fi
    if ! .venv/bin/python -c "import mpv" 2>/dev/null; then
        echo "NOTE: libmpv is missing, so video cues are disabled."
        echo "      On Ubuntu:  sudo apt install libmpv2      (macOS: brew install mpv)"
    fi
fi

exec .venv/bin/python -m opencue "$@"
