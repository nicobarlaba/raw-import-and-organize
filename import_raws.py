#!/usr/bin/env python3
import os
import sys
import shutil
import getpass
import argparse
import logging
import json
from pathlib import Path

# Configurazione logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger('ImportRaws')

# Formati di file comuni che vogliamo importare (RAW, JPEG, Video, Metadati)
SUPPORTED_EXTENSIONS = {
    # RAW
    '.arw', '.cr2', '.cr3', '.nef', '.dng', '.raf', '.orf', '.rw2', 
    # Immagini / Video
    '.jpg', '.jpeg', '.mp4', '.mov',
    # Metadati
    '.xmp', '.xml'
}
# File di storico per ricordare i file già importati
HISTORY_FILE = Path.home() / '.config' / 'raw_importer' / 'history.json'

def load_history() -> dict:
    if HISTORY_FILE.exists():
        try:
            with open(HISTORY_FILE, 'r') as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"Impossibile leggere lo storico: {e}")
    return {}

def save_history(history: dict):
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(HISTORY_FILE, 'w') as f:
            json.dump(history, f)
    except Exception as e:
        logger.warning(f"Impossibile salvare lo storico: {e}")

def find_sd_cards():
    """Tenta di trovare automaticamente schede SD montate che contengono una cartella DCIM (Linux + macOS)."""
    if sys.platform == 'darwin':
        # macOS monta le schede come /Volumes/<NOME_SCHEDA>
        roots = [Path('/Volumes')]
    else:
        # getpass.getuser() risolve anche il caso in cui la variabile USER non sia impostata
        roots = [Path(f'/run/media/{getpass.getuser()}')]

    sources = []
    for root in roots:
        # Saltiamo le radici inesistenti
        if not root.exists():
            continue
        for mount_point in root.iterdir():
            # Il filtro DCIM esclude naturalmente il volume di avvio e i DMG montati su macOS
            if mount_point.is_dir() and (mount_point / 'DCIM').is_dir():
                sources.append(mount_point / 'DCIM')

    # Prima i montaggi più recenti: l'ordine di iterdir() dipende dal filesystem (fix M7)
    return sorted(sources, key=lambda p: p.stat().st_mtime, reverse=True)

def select_source(potential_sources):
    """Se ci sono più schede e lo stdin è un terminale, chiede all'utente quale usare."""
    if len(potential_sources) == 1:
        return potential_sources[0]

    # Uso non interattivo/scriptato: mantieni il comportamento precedente (prima voce = la più recente)
    if not sys.stdin.isatty():
        logger.warning(f"Trovate {len(potential_sources)} schede SD. Utilizzo la prima (la più recente): {potential_sources[0]}")
        for p in potential_sources[1:]:
            logger.info(f"Ignorata: {p}")
        return potential_sources[0]

    logger.info(f"Trovate {len(potential_sources)} schede SD. Scegli quale importare:")
    for i, p in enumerate(potential_sources, start=1):
        logger.info(f"  [{i}] {p}")

    while True:
        try:
            choice = input("Numero della scheda da importare (Invio = la più recente): ").strip()
        except (EOFError, KeyboardInterrupt):
            logger.warning("Nessuna scelta valida: utilizzo la scheda più recente.")
            return potential_sources[0]
        if not choice:
            return potential_sources[0]
        if choice.isdigit() and 1 <= int(choice) <= len(potential_sources):
            return potential_sources[int(choice) - 1]
        logger.warning(f"Scelta non valida: {choice}")

def import_files(source_dir, destination_dir):
    """Copia i file dalla source_dir alla destination_dir, preservando i metadati."""
    source_path = Path(source_dir)
    dest_path = Path(destination_dir)
    
    # Creiamo la cartella di destinazione se non esiste
    dest_path.mkdir(parents=True, exist_ok=True)
    
    if not source_path.exists() or not source_path.is_dir():
        logger.error(f"La directory sorgente {source_dir} non esiste o non è una cartella. Controlla il percorso.")
        sys.exit(1)
        
    logger.info(f"Inizio ricerca file in: {source_path}")
    copied_count = 0
    skipped_count = 0
    history = load_history()
    
    for root, _, files in os.walk(source_path):
        for file in files:
            file_path = Path(root) / file
            
            # Controllo dell'estensione (o accettiamo tutto se SUPPORTED_EXTENSIONS è vuoto)
            if not SUPPORTED_EXTENSIONS or file_path.suffix.lower() in SUPPORTED_EXTENSIONS:
                try:
                    file_size = file_path.stat().st_size
                except Exception as e:
                    logger.error(f"Impossibile leggere info di {file_path}: {e}")
                    continue

                # Controllo storico (per evitare re-importazioni se il demone ha già spostato il file)
                history_key = f"{file}_{file_size}"
                if history.get(history_key):
                    logger.debug(f"File {file} già importato in precedenza (storico). Lo salto.")
                    skipped_count += 1
                    continue

                dest_file_path = dest_path / file
                
                # Evitiamo di sovrascrivere file con lo stesso nome ancora presenti in upload/
                if dest_file_path.exists():
                    # Confrontiamo le dimensioni per capire se è lo stesso file
                    if dest_file_path.stat().st_size == file_size:
                        logger.debug(f"File {file} già presente nella destinazione, lo salto.")
                        skipped_count += 1
                        history[history_key] = True  # Aggiorniamo comunque lo storico
                        continue
                    else:
                        logger.warning(f"File {file} esiste già ma con dimensione diversa! Lo copio rinominandolo.")
                        dest_file_path = dest_path / f"{file_path.stem}_import{file_path.suffix}"
                
                logger.info(f"Copia di {file} in corso...")
                try:
                    # shutil.copy2 copia il file e tenta di preservare tutti i metadati (mtime, atime)
                    shutil.copy2(file_path, dest_file_path)
                    copied_count += 1
                    history[history_key] = True
                except Exception as e:
                    logger.error(f"Errore durante la copia di {file}: {e}")
                    
    save_history(history)
    logger.info(f"Importazione completata con SUCCESSO!")
    logger.info(f"- File copiati: {copied_count}")
    logger.info(f"- File saltati (già presenti): {skipped_count}")

def main():
    parser = argparse.ArgumentParser(
        description='🎬 Importa in modo sicuro foto e file RAW da una scheda SD alla cartella di appoggio locale.',
        epilog='Esempio: ./import_raws.py --all --verbose'
    )
    
    parser.add_argument(
        '--source', '-s', 
        type=str, 
        help='Percorso della cartella sorgente (es. /Volumes/DISK/DCIM su macOS oppure /run/media/<utente>/DISK/DCIM su Linux). Se omesso, verrà tentata la ricerca automatica in /Volumes/ (macOS) o /run/media/<utente>/ (Linux).'
    )
    
    parser.add_argument(
        '--dest', '-d', 
        type=str, 
        default=str(Path.home() / 'Immagini' / 'upload'), 
        help='Percorso della cartella di destinazione, di default: ~/Immagini/upload'
    )
    
    parser.add_argument(
        '--all', '-a', 
        action='store_true', 
        help='Importa TUTTI i file ignorando il filtro sulle estensioni (utile per nuovi formati non ancora supportati)'
    )
    
    parser.add_argument(
        '--verbose', '-v', 
        action='store_true', 
        help='Abilita output prolisso (debug)'
    )
    
    args = parser.parse_args()
    
    if args.verbose:
        logger.setLevel(logging.DEBUG)
        
    global SUPPORTED_EXTENSIONS
    if args.all:
        SUPPORTED_EXTENSIONS = set()  # Svuotare il set disabilita il filtro
        logger.info("Filtro estensioni disabilitato: verranno importati tutti i file.")
        
    source_dir = args.source
    
    # Se non è specificata una sorgente, proviamo la ricerca automatica
    if not source_dir:
        logger.info("Nessuna sorgente specificata. Ricerca automatica di schede SD...")
        potential_sources = find_sd_cards()
        
        if not potential_sources:
            logger.error("Nessuna scheda SD (con cartella DCIM) trovata automaticamente in /Volumes/ (macOS) o /run/media/<utente>/ (Linux).")
            logger.error("Usa il flag --source per specificare il percorso manualmente.")
            sys.exit(1)

        source_dir = select_source(potential_sources)
        logger.info(f"Sorgente automatica selezionata: {source_dir}")
        
    import_files(source_dir, args.dest)

if __name__ == '__main__':
    main()
