    # 📷 Raw Importer & Organizer

Script Python per l'importazione e l'organizzazione automatica di file RAW dalla fotocamera.

## Architettura

Il progetto è composto da **due componenti** che lavorano insieme:

| Componente | Descrizione |
|---|---|
| `import_raws.py` | Lanciato manualmente; copia i RAW dalla scheda SD alla cartella di appoggio `~/Immagini/upload/` |
| `raw_organizer_daemon.py` | Servizio attivo in background; monitora `upload/` e organizza i file nella struttura definitiva |

**Struttura di destinazione finale:**
```
~/Immagini/
└── 2025/
│   └── 2025-07-15/
│       ├── DSC00001.ARW
│       └── DSC00002.ARW
└── 2026/
    └── 2026-02-10/
        └── DSC00512.ARW
```

La data usata per organizzare i file viene letta dai **metadati EXIF** (`DateTimeOriginal`) direttamente dal file RAW, garantendo la correttezza anche se i timestamp del filesystem sono stati alterati (es. dopo una copia via smartphone o scp).

---

## Prerequisiti

- **Python 3.10+**
- **pip** e **venv**

---

## Installazione

### 1. Creare e attivare il virtualenv

```bash
cd ~/script/raw_importer
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
deactivate
```

### 2. Creare le cartelle di lavoro (se non esistono)

```bash
mkdir -p ~/Immagini/upload
```

### 3. Installare il servizio systemd

Copia il file di servizio nella directory di systemd per l'utente corrente e abilitalo:

```bash
mkdir -p ~/.config/systemd/user
cp ~/script/raw_importer/raw_organizer.service ~/.config/systemd/user/

# Ricarica systemd
systemctl --user daemon-reload

# Abilita il servizio all'avvio (login del tuo utente)
systemctl --user enable raw_organizer.service

# Avvia il servizio subito
systemctl --user start raw_organizer.service
```

> **Nota:** perché il servizio utente rimanga attivo anche quando non hai sessioni grafiche aperte (es. su un server), esegui: `sudo loginctl enable-linger $USER`

---

## Utilizzo

### Importazione manuale dalla scheda SD

Con rilevamento automatico della scheda SD (cerca in `/run/media/`):

```bash
~/script/raw_importer/venv/bin/python3 ~/script/raw_importer/import_raws.py
```

Oppure con percorso sorgente manuale:

```bash
~/script/raw_importer/venv/bin/python3 ~/script/raw_importer/import_raws.py \
    --source /run/media/tuonome/TUASCHEDA/DCIM
```

**Opzioni disponibili:**

| Opzione | Descrizione |
|---|---|
| `--source, -s <path>` | Percorso sorgente (se omesso: ricerca automatica in `/run/media/`) |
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

### Avvio manuale del daemon (senza systemd)

Utile per test o per usarlo in foreground:

```bash
~/script/raw_importer/venv/bin/python3 ~/script/raw_importer/raw_organizer_daemon.py \
    --verbose
```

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

## 3. Correzione Date (Fotocamera Azzerata)

Se la macchina fotografica aveva l'orologio resettato (es. 2000-01-01) e vuoi sistemare le foto vecchie o mal formattate, puoi usare lo script di fix. Questo tool riscrive in modo sicuro i metadati EXIF originali (usando `exiftool`) e aggiorna in batch le date del file system su foto e file `.xmp` o `.xml`.

> **Importante:** Richiede `exiftool` installato nel sistema (`sudo dnf install perl-Image-ExifTool` o `sudo apt install libimage-exiftool-perl`).

```bash
./fix_dates.py --source /percorso/foto_sbagliate --target-date 2023-08-15
```

Puoi dirgli anche di inviare automaticamente le foto corrette nella cartella `~/Immagini/upload/` alla fine per delegare l'organizzazione automatica al demone (flag `--reorganize`):
```bash
./fix_dates.py --source /percorso/foto_sbagliate --target-date 2023-08-15 --reorganize
```

---

## 4. Gestione del Servizio Systemd

```bash
# Stato del servizio
systemctl --user status raw_organizer.service

# Avvia / Ferma / Riavvia
systemctl --user start raw_organizer.service
systemctl --user stop raw_organizer.service
systemctl --user restart raw_organizer.service

# Log in tempo reale (dal journal di systemd)
journalctl --user -u raw_organizer.service -f

# Oppure leggi il file di log diretto
tail -f ~/script/raw_importer/raw_organizer.log
```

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
| `watchdog` | Monitoraggio del filesystem in tempo reale |

---

## Struttura del Progetto

```
~/script/raw_importer/
├── venv/                       # Virtualenv Python (non versionato)
├── import_raws.py              # Script di importazione manuale
├── raw_organizer_daemon.py     # Daemon di organizzazione automatica
├── raw_organizer.service       # File di configurazione systemd
├── raw_organizer.log           # File di log del daemon (generato automaticamente)
├── requirements.txt            # Dipendenze Python
└── README.md                   # Questa guida
```
