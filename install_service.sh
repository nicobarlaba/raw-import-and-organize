#!/usr/bin/env bash
# Installa il servizio del Raw Organizer Daemon:
#   - Linux:   unit systemd utente (~/.config/systemd/user/raw_organizer.service)
#   - macOS:   LaunchAgent (~/Library/LaunchAgents/com.raworganizer.daemon.plist)
# I percorsi vengono generati da questo script (placeholder __REPO_DIR__ /
# __VENV_PYTHON__), così non c'è più deriva dei path hardcoded (review C3).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_PYTHON="$REPO_DIR/venv/bin/python3"

if [ ! -x "$VENV_PYTHON" ]; then
    echo "ERRORE: interprete del venv non trovato: $VENV_PYTHON" >&2
    echo "" >&2
    echo "Crea prima il venv dal repo:" >&2
    echo "  cd \"$REPO_DIR\"" >&2
    echo "  python3 -m venv venv" >&2
    echo "  venv/bin/pip install -r requirements.txt" >&2
    echo "" >&2
    echo "Poi ri-esegui: $0" >&2
    exit 1
fi

OS="$(uname -s)"

case "$OS" in
    Linux)
        UNIT_DIR="$HOME/.config/systemd/user"
        UNIT_FILE="$UNIT_DIR/raw_organizer.service"

        echo ">> Creazione $UNIT_DIR ..."
        mkdir -p "$UNIT_DIR"

        echo ">> Generazione $UNIT_FILE (sostituzione di __REPO_DIR__) ..."
        sed "s|__REPO_DIR__|$REPO_DIR|g" "$REPO_DIR/raw_organizer.service" > "$UNIT_FILE"

        echo ">> Ricarico daemon systemd utente ..."
        systemctl --user daemon-reload

        echo ">> Abilito e avvio raw_organizer.service ..."
        systemctl --user enable --now raw_organizer.service

        echo ""
        echo "Servizio systemd utente installato."
        echo "  Stato:   systemctl --user status raw_organizer.service"
        echo "  Log:     journalctl --user -u raw_organizer.service -f"
        echo "  Avvio al boot senza sessione (server headless):"
        echo "             sudo loginctl enable-linger $USER"
        ;;

    Darwin)
        PLIST_DIR="$HOME/Library/LaunchAgents"
        PLIST_FILE="$PLIST_DIR/com.raworganizer.daemon.plist"
        LABEL="com.raworganizer.daemon"

        echo ">> Creazione $PLIST_DIR ..."
        mkdir -p "$PLIST_DIR"

        echo ">> Generazione $PLIST_FILE (sostituzione di __REPO_DIR__ / __VENV_PYTHON__) ..."
        sed -e "s|__REPO_DIR__|$REPO_DIR|g" -e "s|__VENV_PYTHON__|$VENV_PYTHON|g" \
            "$REPO_DIR/packaging/com.raworganizer.daemon.plist" > "$PLIST_FILE"

        # Best-effort: rimuove un'eventuale installazione precedente (re-install idempotente)
        echo ">> Rimozione eventuale installazione precedente ..."
        launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true

        echo ">> Registrazione del LaunchAgent presso launchctl ..."
        launchctl bootstrap "gui/$(id -u)" "$PLIST_FILE"

        echo ""
        echo "LaunchAgent installato e avviato."
        echo "  Riavvio:  launchctl kickstart -k gui/$(id -u)/$LABEL"
        echo "  Stato:    launchctl print gui/$(id -u)/$LABEL"
        echo "  Stop:     launchctl bootout gui/$(id -u)/$LABEL"
        echo "  Log:      tail -f $REPO_DIR/raw_organizer.log"
        echo "            (stdout/stderr di launchd: $REPO_DIR/raw_organizer.launchd.log)"
        ;;

    *)
        echo "ERRORE: sistema operativo non supportato: $OS (attesi: Linux, Darwin)" >&2
        exit 1
        ;;
esac

echo ">> Fatto."
