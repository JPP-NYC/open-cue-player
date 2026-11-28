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

if [ ! -x .venv/bin/python ] || ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    # (also repairs a half-made environment, e.g. from a run before python3-venv was installed)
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
