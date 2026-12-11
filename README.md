# 📷 Raw Importer & Organizer

Script Python per l'importazione e l'organizzazione automatica di file RAW dalla fotocamera.
Funziona sia su **Linux** che su **macOS**.

## Architettura

Il progetto è composto da **tre componenti** che lavorano insieme:

| Componente | Descrizione |
|---|---|
| `import_raws.py` | Lanciato manualmente; copia i RAW dalla scheda SD alla cartella di appoggio `~/Immagini/upload/` |
| `raw_organizer_daemon.py` | Servizio attivo in background; monitora `upload/` e organizza i file nella struttura definitiva |
| `fix_dates.py` | Utility opzionale: corregge in batch le date EXIF dei file con l'orologio della fotocamera azzerato (richiede `exiftool`) |

**Struttura di destinazione finale:**
```
~/Immagini/
├── 2025/
│   └── 2025-07-15/
│       ├── DSC00001.ARW
│       └── DSC00002.ARW
└── 2026/
    └── 2026-02-10/
        └── DSC00512.ARW
```

La data usata per organizzare i file viene letta in modo **best-effort**: il demone tenta prima di leggere i **metadati EXIF** (`DateTimeOriginal`, con fallback su `DateTime`) dal file RAW; se la lettura non riesce, ripiega sulla data di modifica del file nel filesystem (`mtime`). Per questo la data è di solito corretta anche se i timestamp del filesystem sono stati alterati (es. dopo una copia via smartphone o scp).

> **Nota:** i file `.cr3` **non sono interpretati da `exifread`**: vengono sempre archiviati usando la data `mtime` del filesystem.

> **Attenzione — il demone elimina i duplicati:** se un file in `upload/` ha dimensione e hash **SHA-256** identici a un file già presente in archivio, viene considerato un duplicato esatto e **viene eliminato** da `upload/`. Il demone non è quindi solo un organizzatore.

---

## Prerequisiti

- **Python 3.10+** (consigliato). Grazie a `from __future__ import annotations`, il demone e gli script di importazione funzionano anche con **Python 3.9+**.
- **pip** e **venv**
- **exiftool** — serve **solo** se usi `fix_dates.py`; non è necessario per il demone né per l'importazione.

**macOS** (con [Homebrew](https://brew.sh)):

```bash
brew install python@3.12 exiftool
```

Se hai già un Python 3.10+ installato, ti basta almeno `brew install exiftool` (e solo se ti serve `fix_dates.py`).

**Linux**: installa `python3` con il modulo `venv`:

```bash
# Debian/Ubuntu
sudo apt install python3-venv python3-pip

# Fedora
sudo dnf install python3-pip
```

---

## Installazione

Tutti i comandi presuppongono di trovarsi nella radice del repository (`<repo>`):

```bash
cd <repo>   # es. ~/Documents/script/raw-import-and-organize
```

### 1. Creare e attivare il virtualenv

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
deactivate
```

### 2. Creare le cartelle di lavoro (se non esistono)

```bash
mkdir -p ~/Immagini/upload
```

### 3. Installare il servizio (consigliato: un solo comando)

`install_service.sh` rileva il sistema operativo (`uname -s`) e installa il servizio per l'utente corrente. Calcola tutti i percorsi dalla propria posizione e richiede che il venv del passaggio 1 esista già:

```bash
./install_service.sh
```

- **Linux:** installa l'unità systemd utente `raw_organizer.service` e la abilita.
- **macOS:** installa il LaunchAgent `com.raworganizer.daemon` e lo attiva con `launchctl`.

### Installazione manuale (alternativa)

#### Linux — unità systemd utente

`raw_organizer.service` è ora un **template** con segnaposto `__REPO_DIR__`, che `install_service.sh` sostituisce in fase di installazione: anche l'installazione manuale deve fare la stessa sostituzione (altrimenti conviene usare direttamente l'installer).

```bash
mkdir -p ~/.config/systemd/user
sed "s|__REPO_DIR__|$(pwd)|g" raw_organizer.service > ~/.config/systemd/user/raw_organizer.service

# Ricarica systemd
systemctl --user daemon-reload

# Abilita il servizio all'avvio (login del tuo utente)
systemctl --user enable raw_organizer.service

# Avvia il servizio subito
systemctl --user start raw_organizer.service
```

> **Nota:** perché il servizio utente rimanga attivo anche quando non hai sessioni grafiche aperte (es. su un server), esegui: `sudo loginctl enable-linger $USER`

#### macOS — launchd (LaunchAgent)

Sostituisci i segnaposto del template `packaging/com.raworganizer.daemon.plist` con i percorsi assoluti della tua installazione (repo e venv), copialo in `~/Library/LaunchAgents/` e caricalo:

```bash
mkdir -p ~/Library/LaunchAgents

# Sostituisce entrambi i segnaposto (__REPO_DIR__ e __VENV_PYTHON__)
sed -e "s|__REPO_DIR__|$(pwd)|g" -e "s|__VENV_PYTHON__|$(pwd)/venv/bin/python3|g" \
    packaging/com.raworganizer.daemon.plist \
    > ~/Library/LaunchAgents/com.raworganizer.daemon.plist

launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.raworganizer.daemon.plist
```

> Se non sei sicuro di come sostituire i segnaposto, usa `./install_service.sh`: lo fa in modo automatico e senza errori.

---

## Utilizzo

I comandi di questa sezione presuppongono di essere nella radice del repository (`<repo>`).

### Importazione manuale dalla scheda SD

Con rilevamento automatico della scheda SD:

```bash
venv/bin/python3 import_raws.py
```

Il rilevamento automatico cerca nei seguenti percorsi:

- **macOS:** `/Volumes/`
- **Linux:** `/run/media/<utente>/`

Vengono considerate schede SD i punti di montaggio che contengono una sottocartella `DCIM`. Se ne trova più di una, viene usata la più recente (e, su un terminale interattivo, ti viene chiesto di scegliere).

Oppure con percorso sorgente manuale:

```bash
# macOS
venv/bin/python3 import_raws.py --source /Volumes/<NOME_SCHEDA>/DCIM

# Linux
venv/bin/python3 import_raws.py --source /run/media/<utente>/<NOME_SCHEDA>/DCIM
```

> `import_raws.py` mantiene uno storico dei file già importati in `~/.config/raw_importer/history.json`: alle esecuzioni successive quei file vengono saltati (utile se reinserisci la stessa scheda SD senza voler re-importare tutto).

**Opzioni disponibili:**

| Opzione | Descrizione |
|---|---|
| `--source, -s <path>` | Percorso sorgente (se omesso: ricerca automatica — su macOS in `/Volumes/`, su Linux in `/run/media/<utente>/`) |
| `--dest, -d <path>` | Cartella di destinazione (default: `~/Immagini/upload`) |
| `--all, -a` | Importa tutti i file ignorando il filtro sulle estensioni |
| `--verbose, -v` | Output di debug dettagliato |
| `--help, -h` | Mostra l'help |

### Importazione da remoto (es. da telefono o tablet in viaggio)

Non devi fare nulla di speciale! Copia i file direttamente nella cartella `~/Immagini/upload/` con qualsiasi mezzo (scp, rsync, Syncthing, ecc.) e il demone li organizzerà automaticamente:

```bash
# Esempio: copia da smartphone via scp
scp /percorso/su/telefono/*.ARW tuonome@tuopc:~/Immagini/upload/
```

### Avvio manuale del daemon (senza systemd/launchd)

Utile per test o per usarlo in foreground:

```bash
venv/bin/python3 raw_organizer_daemon.py --verbose
```

Il demone crea un lock file `.raw_organizer.lock` nella cartella monitorata: non parte una seconda istanza se il demone è già in esecuzione.

**Opzioni disponibili:**

| Opzione | Descrizione |
|---|---|
| `--watch-dir, -w <path>` | Cartella da monitorare (default: `~/Immagini/upload`) |
| `--output-dir, -o <path>` | Radice della struttura di output (default: `~/Immagini`) |
| `--log-file, -l <path>` | Percorso al file di log (default: solo stdout) |
| `--no-initial-scan, -n` | Salta la scansione dei file già presenti all'avvio |
| `--verbose, -v` | Output di debug dettagliato |
| `--help, -h` | Mostra l'help |

---

## Correzione Date (Fotocamera Azzerata)

Se la macchina fotografica aveva l'orologio resettato (es. 2000-01-01) e vuoi sistemare le foto vecchie o mal formattate, puoi usare lo script di fix. Questo tool riscrive i metadati EXIF originali (usando `exiftool`, sovrascrivendo i file senza creare backup) e aggiorna in batch le date del file system su foto e file `.xmp` o `.xml`.

> **Importante:** richiede `exiftool` installato nel sistema:
> - **macOS:** `brew install exiftool`
> - **Fedora:** `sudo dnf install perl-Image-ExifTool`
> - **Debian/Ubuntu:** `sudo apt install libimage-exiftool-perl`

```bash
./fix_dates.py --source /percorso/foto_sbagliate --target-date 2023-08-15
```

Puoi dirgli anche di inviare automaticamente le foto corrette nella cartella `~/Immagini/upload/` alla fine per delegare l'organizzazione automatica al demone (flag `--reorganize`):
```bash
./fix_dates.py --source /percorso/foto_sbagliate --target-date 2023-08-15 --reorganize
```

---

## Gestione del Servizio (Linux e macOS)

### Linux (systemd)

```bash
# Stato del servizio
systemctl --user status raw_organizer.service

# Avvia / Ferma / Riavvia
systemctl --user start raw_organizer.service
systemctl --user stop raw_organizer.service
systemctl --user restart raw_organizer.service

# Log in tempo reale (dal journal di systemd)
journalctl --user -u raw_organizer.service -f
```

### macOS (launchd)

```bash
# Stato dell'agente
launchctl print gui/$UID/com.raworganizer.daemon

# Riavvia (da usare anche dopo aver modificato il plist)
launchctl kickstart -k gui/$UID/com.raworganizer.daemon

# Ferma (scarica l'agente da launchd)
launchctl bootout gui/$UID/com.raworganizer.daemon
```

### Log (entrambe le piattaforme)

Il servizio avviato da `install_service.sh` fa partire il demone con `--log-file <repo>/raw_organizer.log`:

```bash
tail -f <repo>/raw_organizer.log
```

> Il demone esce con codice di errore se il thread di monitoraggio di watchdog muore, così systemd (`Restart=on-failure`) e launchd (`KeepAlive`) lo riavviano automaticamente. Gestisce inoltre `SIGTERM` per uno spegnimento pulito.

---

## Formati di file supportati

| Categoria | Estensioni |
|---|---|
| RAW | `.arw`, `.cr2`, `.cr3`, `.nef`, `.dng`, `.raf`, `.orf`, `.rw2` |
| Immagini | `.jpg`, `.jpeg` |
| Video | `.mp4`, `.mov` |
| Metadati sidecar | `.xmp`, `.xml` |

Per importare qualsiasi formato senza filtri, usa il flag `--all` su `import_raws.py`.

---

## Dipendenze Python

| Libreria | Scopo |
|---|---|
| `exifread` | Lettura dei metadati EXIF dai file RAW |
| `watchdog` (vincolata a `>=4,<8`) | Monitoraggio del filesystem in tempo reale (inotify su Linux, FSEvents su macOS) |

---

## Struttura del Progetto

```
<repo>/
├── venv/                             # Virtualenv Python (generato, ignorato da git)
├── import_raws.py                    # Script di importazione manuale
├── raw_organizer_daemon.py           # Daemon di organizzazione automatica
├── fix_dates.py                      # Utility di correzione batch delle date EXIF (richiede exiftool)
├── install_service.sh                # Installazione one-command del servizio (Linux e macOS)
├── raw_organizer.service             # Template dell'unità systemd utente (Linux, segnaposto __REPO_DIR__)
├── packaging/
│   └── com.raworganizer.daemon.plist     # Template del LaunchAgent (macOS)
├── raw_organizer.log                 # File di log del daemon (generato, ignorato da git)
├── requirements.txt                  # Dipendenze Python
├── .gitignore                        # Regole git (venv/, *.log, __pycache__/, .DS_Store)
└── README.md                         # Questa guida
```
