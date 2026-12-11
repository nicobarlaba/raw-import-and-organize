#!/usr/bin/env python3
"""
raw_organizer_daemon.py - Servizio di organizzazione automatica dei file RAW

Questo script è pensato per essere eseguito come servizio di sistema (systemd).
Monitora una cartella di appoggio ("upload") e, non appena trova nuovi file,
li organizza nella struttura definitiva leggendo la data di scatto dai metadati EXIF.

Struttura di destinazione:
  ~/Immagini/YYYY/YYYY-MM-DD/NOME_ORIGINALE.ARW
"""

from __future__ import annotations

import os
import sys
import time
import signal
import shutil
import logging
import argparse
import datetime
import hashlib
import threading
import fcntl
from pathlib import Path

try:
    import exifread
except ImportError:
    print("ERRORE: la libreria 'exifread' non è installata. Attiva il venv ed esegui 'pip install exifread'.")
    sys.exit(1)

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
except ImportError:
    print("ERRORE: la libreria 'watchdog' non è installata. Attiva il venv ed esegui 'pip install watchdog'.")
    sys.exit(1)

# --- Configurazione di default ---
DEFAULT_WATCH_DIR = str(Path.home() / 'Immagini' / 'upload')
DEFAULT_OUTPUT_DIR = str(Path.home() / 'Immagini')

# Estensioni RAW primarie (determinano la data di scatto)
RAW_EXTENSIONS = {
    '.arw', '.cr2', '.cr3', '.nef', '.dng', '.raf', '.orf', '.rw2',
}

# Estensioni sidecar: seguono sempre il RAW con lo stesso stem
SIDECAR_EXTENSIONS = {'.xmp', '.xml'}

# Tutte le estensioni gestite dal daemon
SUPPORTED_EXTENSIONS = RAW_EXTENSIONS | {
    # Immagini
    '.jpg', '.jpeg',
    # Video
    '.mp4', '.mov',
} | SIDECAR_EXTENSIONS

# Secondi da attendere prima di processare un file (per evitare di leggerlo mentre è ancora in copia)
FILE_STABILITY_DELAY = 2

# -------------------------------------------------------------------------
# Configurazione Logging
# -------------------------------------------------------------------------
def setup_logging(verbose: bool, log_file: str | None = None):
    """Configura il logger dell'applicazione."""
    level = logging.DEBUG if verbose else logging.INFO
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]

    if log_file:
        handlers.append(logging.FileHandler(log_file))

    logging.basicConfig(
        level=level,
        format='%(asctime)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
        handlers=handlers
    )

logger = logging.getLogger('RawOrganizer')


# -------------------------------------------------------------------------
# Utility EXIF
# -------------------------------------------------------------------------
def get_exif_datetime(file_path: Path) -> datetime.datetime | None:
    """
    Tenta di leggere il tag EXIF 'DateTimeOriginal' dal file.
    Restituisce un oggetto datetime.datetime completo (data + ora) o None.
    """
    try:
        with open(file_path, 'rb') as f:
            tags = exifread.process_file(f, stop_tag='EXIF DateTimeOriginal', details=False)

        tag = tags.get('EXIF DateTimeOriginal') or tags.get('Image DateTime')
        if tag:
            # Il formato EXIF standard è: 'YYYY:MM:DD HH:MM:SS'
            date_str = str(tag).strip()
            dt = datetime.datetime.strptime(date_str, '%Y:%m:%d %H:%M:%S')
            logger.debug(f"Data EXIF trovata per {file_path.name}: {dt}")
            return dt
    except Exception as e:
        logger.debug(f"Impossibile leggere EXIF da {file_path.name}: {e}")

    return None


def get_exif_date(file_path: Path) -> datetime.date | None:
    """Wrapper che restituisce solo la data (per retrocompatibilità)."""
    dt = get_exif_datetime(file_path)
    return dt.date() if dt else None


def get_file_datetime(file_path: Path) -> tuple[datetime.date, float]:
    """
    Restituisce (data, timestamp_unix) da usare per organizzare il file e impostare mtime.
    Priorità: 1) EXIF DateTimeOriginal  2) mtime del file (fallback)
    """
    dt = get_exif_datetime(file_path)
    if dt:
        return dt.date(), dt.timestamp()

    # Fallback: mtime del filesystem
    logger.warning(f"Nessun dato EXIF per {file_path.name}, uso la data di modifica del file.")
    mtime = file_path.stat().st_mtime
    return datetime.date.fromtimestamp(mtime), mtime


# -------------------------------------------------------------------------
# Logica di Organizzazione
# -------------------------------------------------------------------------
def build_destination(output_dir: Path, date: datetime.date, original_name: str) -> Path:
    """
    Costruisce il percorso di destinazione del file secondo la struttura:
    <output_dir>/YYYY/YYYY-MM-DD/<original_name>
    """
    year_str = date.strftime('%Y')
    date_str = date.strftime('%Y-%m-%d')
    return output_dir / year_str / date_str / original_name


def find_companion_raw(sidecar_path: Path, watch_dir: Path, output_dir: Path) -> Path | None:
    """
    Cerca il file RAW corrispondente a un sidecar (stesso stem, estensione RAW).
    Supporta sia sidecar.xmp che sidecar.ARW.xmp.
    """
    stem = sidecar_path.stem
    
    # Se lo stem finisce già con un'estensione RAW (es: DSC01.ARW), il nome del RAW è esattamente lo stem
    possible_names = []
    if any(stem.lower().endswith(e) for e in RAW_EXTENSIONS):
        possible_names.append(stem)
    
    for ext in RAW_EXTENSIONS:
        possible_names.append(f"{stem}{ext}")

    # 1. Cerca nella watch_dir
    for name in possible_names:
        candidate = watch_dir / name
        if candidate.exists():
            logger.debug(f"Companion RAW trovato in upload: {candidate.name}")
            return candidate

    # 2. Cerca nell'archivio già organizzato
    # Usiamo il primo nome possibile privo di doppia estensione per la ricerca globale
    base_stem: str = str(stem)
    for ext in RAW_EXTENSIONS:
        if base_stem.lower().endswith(ext.lower()):
            base_stem = base_stem[:-len(ext)]
            break

    for raw_path in output_dir.rglob(f"{base_stem}.*"):
        if raw_path.suffix.lower() in RAW_EXTENSIONS:
            logger.debug(f"Companion RAW trovato in archivio: {raw_path}")
            return raw_path

    return None


def calculate_sha256(file_path: Path) -> str:
    """Calcola l'hash SHA-256 di un file."""
    sha256_hash = hashlib.sha256()
    with open(file_path, "rb") as f:
        for byte_block in iter(lambda: f.read(4096), b""):
            sha256_hash.update(byte_block)
    return sha256_hash.hexdigest()


def resolve_collision(src_path: Path, dest_path: Path) -> Path | None:
    """
    Se il file di destinazione esiste già:
    - Se le dimensioni e l'hash SHA-256 coincidono, restituisce None (duplicato esatto).
    - Altrimenti aggiunge un suffisso incrementale (es: _1.ARW).
    """
    if not dest_path.exists():
        return dest_path

    # Controllo duplicato identico
    if dest_path.stat().st_size == src_path.stat().st_size:
        logger.info(f"Collisione per {dest_path.name}: dimensioni identiche. Calcolo hash SHA-256...")
        if calculate_sha256(src_path) == calculate_sha256(dest_path):
            logger.info(f"Il file {src_path.name} è già presente in archivio (stesso hash). Verrà rimosso.")
            return None
        else:
            logger.info(f"Gli hash differiscono per {dest_path.name}. Verrà rinominato.")

    stem = dest_path.stem
    suffix = dest_path.suffix
    parent = dest_path.parent
    counter = 1

    while True:  # termina sempre: lo spazio dei nomi è illimitato
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def organize_file(file_path: Path, output_dir: Path, watch_dir: Path | None = None):
    """
    Funzione principale di organizzazione: legge l'EXIF, calcola la destinazione
    e sposta il file nella struttura di cartelle definitiva.
    """
    if not file_path.exists():
        logger.debug(f"File {file_path} non trovato (già spostato?), skip.")
        return

    # Filtra per estensione supportata
    if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        logger.debug(f"Estensione non supportata per {file_path.name}, skip.")
        return

    logger.info(f"Elaborazione: {file_path.name}")

    # Attendi che il file sia stabile (non ancora in scrittura)
    try:
        size_before = file_path.stat().st_size
        time.sleep(FILE_STABILITY_DELAY)
        size_after = file_path.stat().st_size
        if size_before != size_after:
            logger.info(f"File {file_path.name} ancora in copia, attendo...")
            time.sleep(FILE_STABILITY_DELAY * 2)
    except FileNotFoundError:
        logger.warning(f"File {file_path.name} scomparso prima di essere elaborato.")
        return

    # Leggi EXIF e atime PRIMA di spostare il file (dopo shutil.move il sorgente non esiste più)
    original_atime = file_path.stat().st_atime

    # Per i file sidecar, la data è quella del RAW compagno (non del sidecar stesso)
    if file_path.suffix.lower() in SIDECAR_EXTENSIONS and watch_dir is not None:
        companion = find_companion_raw(file_path, watch_dir, output_dir)
        if companion:
            logger.info(f"Sidecar {file_path.name}: uso la data del RAW compagno ({companion.name})")
            date, target_mtime = get_file_datetime(companion)
        else:
            logger.warning(f"Sidecar {file_path.name}: nessun RAW compagno trovato, uso mtime del sidecar.")
            date, target_mtime = get_file_datetime(file_path)
    else:
        date, target_mtime = get_file_datetime(file_path)

    dest_path = build_destination(output_dir, date, file_path.name)
    resolved_dest = resolve_collision(file_path, dest_path)

    # Identico duplicato rilevato
    if resolved_dest is None:
        logger.info(f"🗑️ Eliminazione duplicato: {file_path.name}")
        file_path.unlink(missing_ok=True)
        return

    dest_path = resolved_dest

    # Crea la struttura di cartelle
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    # Sposta il file (shutil.move tenta di preservare i metadati su filesystem compatibili,
    # ma impostiamo esplicitamente i timestamp per sicurezza)
    try:
        shutil.move(str(file_path), str(dest_path))
        # Ripristina atime originale e mtime dall'EXIF (o mtime del sorgente se no EXIF)
        os.utime(dest_path, (original_atime, target_mtime))
        logger.info(f"✅ {file_path.name} -> {dest_path.relative_to(output_dir.parent)}")
    except Exception as e:
        logger.error(f"Errore durante lo spostamento di {file_path.name}: {e}")


# -------------------------------------------------------------------------
# Watchdog Handler
# -------------------------------------------------------------------------
class RawFileHandler(FileSystemEventHandler):
    """Gestisce gli eventi del filesystem sulla cartella di watch."""

    def __init__(self, output_dir: Path, watch_dir: Path):
        self.output_dir = output_dir
        self.watch_dir = watch_dir
        super().__init__()

    def _handle_event(self, event_path: str):
        """Processiamo sia created che moved."""
        file_path = Path(event_path)
        if file_path.is_file():
            # Un errore su un singolo file non deve uccidere il thread di
            # watchdog (con watchdog 4.x un'eccezione non gestita terminerebbe
            # il dispatcher lasciando il processo in vita come zombie silenzioso).
            try:
                organize_file(file_path, self.output_dir, self.watch_dir)
            except Exception as e:
                logger.error(f"Errore non gestito durante l'elaborazione di {file_path.name}: {e}")

    def on_created(self, event):
        if not event.is_directory:
            logger.debug(f"Evento: nuovo file rilevato: {event.src_path}")
            self._handle_event(event.src_path)

    def on_moved(self, event):
        if not event.is_directory:
            logger.debug(f"Evento: file spostato in cartella: {event.dest_path}")
            self._handle_event(event.dest_path)


# -------------------------------------------------------------------------
# Scansione iniziale
# -------------------------------------------------------------------------
def scan_existing_files(watch_dir: Path, output_dir: Path):
    """
    All'avvio del daemon, elabora i file già presenti nella cartella di watch
    (ad esempio se il demone era spento quando sono arrivati nuovi file).
    I file RAW vengono elaborati per primi, così i sidecar trovano già il compagno.
    """
    # Filtra solo i file (esclude sottocartelle)
    all_files = [p for p in watch_dir.iterdir() if p.is_file()]
    if not all_files:
        logger.info("La cartella di upload è vuota. In attesa di nuovi file...")
        return

    logger.info(f"Trovati {len(all_files)} file già presenti nella cartella di upload. Elaborazione iniziale...")

    # I RAW per primi, così i sidecar trovano già il compagno nell'archivio
    raws = [p for p in all_files if p.suffix.lower() in RAW_EXTENSIONS]
    sidecars = [p for p in all_files if p.suffix.lower() in SIDECAR_EXTENSIONS]
    others = [p for p in all_files if p not in raws and p not in sidecars]

    for file_path in raws + others + sidecars:
        organize_file(file_path, output_dir, watch_dir)


# -------------------------------------------------------------------------
# Entry Point
# -------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description='🗂️  Demone di organizzazione automatica dei file RAW.',
        epilog='Il servizio si avvia e rimane in ascolto sulla cartella di upload.'
    )

    parser.add_argument(
        '--watch-dir', '-w',
        type=str,
        default=DEFAULT_WATCH_DIR,
        help=f'Cartella da monitorare. Default: {DEFAULT_WATCH_DIR}'
    )

    parser.add_argument(
        '--output-dir', '-o',
        type=str,
        default=DEFAULT_OUTPUT_DIR,
        help=f'Cartella di output (radice della struttura YYYY/YYYY-MM-DD/). Default: {DEFAULT_OUTPUT_DIR}'
    )

    parser.add_argument(
        '--log-file', '-l',
        type=str,
        default=None,
        help='Percorso a un file di log. Se omesso, i log vengono scritti solo su stdout.'
    )

    parser.add_argument(
        '--verbose', '-v',
        action='store_true',
        help='Abilita output di debug prolisso.'
    )

    parser.add_argument(
        '--no-initial-scan', '-n',
        action='store_true',
        help='Salta la scansione dei file già presenti in --watch-dir al primo avvio.'
    )

    args = parser.parse_args()
    setup_logging(args.verbose, args.log_file)

    watch_dir = Path(args.watch_dir)
    output_dir = Path(args.output_dir)

    # Crea le cartelle se non esistono
    watch_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Lock per istanza singola (fcntl.flock funziona sia su Linux che su macOS).
    # Il file descriptor resta aperto per l'intera vita del processo: solo la
    # chiusura del processo rilascia il lock. Il file non ha un'estensione
    # supportata, quindi il daemon non lo organizzerà né eliminerà.
    lock_path = watch_dir / ".raw_organizer.lock"
    try:
        lock_file = open(lock_path, "w")
    except OSError as e:
        sys.exit(f"Impossibile aprire il file di lock {lock_path}: {e}. "
                 "Verifica i permessi sulla cartella di watch.")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("Un'altra istanza del demone è già in esecuzione.")

    logger.info("=" * 55)
    logger.info("  🗂️  Raw Organizer Daemon - Avvio")
    logger.info("=" * 55)
    logger.info(f"  Cartella monitorata : {watch_dir}")
    logger.info(f"  Cartella di output  : {output_dir}")
    if args.log_file:
        logger.info(f"  File di log         : {args.log_file}")
    logger.info("=" * 55)

    # Elaborazione dei file già presenti
    if not args.no_initial_scan:
        scan_existing_files(watch_dir, output_dir)

    # Avvio del monitoraggio con watchdog
    event_handler = RawFileHandler(output_dir=output_dir, watch_dir=watch_dir)
    observer = Observer()
    observer.schedule(event_handler, str(watch_dir), recursive=False)
    observer.start()
    logger.info(f"In ascolto su {watch_dir} ... (premi Ctrl+C per fermare)")

    # Handler per SIGTERM: systemd (stop) e launchd inviano SIGTERM per lo
    # spegnimento graduale. Il gestore gira nel thread principale e imposta un
    # flag checked dal loop principale; il blocco finally poi ferma l'observer.
    stop_requested = threading.Event()

    def _handle_sigterm(signum, frame):
        logger.info("Segnale SIGTERM ricevuto. Chiusura graduale richiesta...")
        stop_requested.set()

    signal.signal(signal.SIGTERM, _handle_sigterm)

    try:
        while True:
            time.sleep(1)
            if stop_requested.is_set():
                break
            # Controllo di salute del thread di watchdog: con watchdog 4.x un'
            # eccezione non gestita negli handler uccide il thread dispatcher
            # mentre il processo continua a girare (zombie silenzioso). Uscendo
            # con codice != 0 il service manager (Restart=on-failure di systemd
            # o KeepAlive di launchd) può riavviare il demone.
            if not observer.is_alive():
                logger.error("Observer thread morto; esco per consentire al service manager di riavviare.")
                sys.exit(1)
    except KeyboardInterrupt:
        logger.info("Interruzione ricevuta. Fermando il demone...")
    finally:
        observer.stop()
        observer.join()
        logger.info("Demone fermato. Arrivederci!")


if __name__ == '__main__':
    main()
