#!/usr/bin/env python3
import os
import sys
import shutil
import argparse
import logging
import subprocess
from datetime import datetime
from pathlib import Path

# Configurazione logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger('FixDates')

# Usa le stesse estensioni del demone
SUPPORTED_EXTENSIONS = {
    '.arw', '.cr2', '.cr3', '.nef', '.dng', '.raf', '.orf', '.rw2', 
    '.jpg', '.jpeg', '.mp4', '.mov',
    '.xmp', '.xml'
}

def check_exiftool():
    """Verifica che exiftool sia presente nel sistema."""
    try:
        subprocess.run(['exiftool', '-ver'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False

def fix_file_date(file_path: Path, target_date_str: str, reorganize: bool, upload_dir: Path):
    """
    Modifica la data EXIF interna e i metadati FS del file,
    opzionalmente spostandolo in upload_dir.
    """
    # Formatta la data per exiftool (YYYY:MM:DD HH:MM:SS) e per utime
    # Usiamo 12:00:00 come orario fittizio centrale per garantire la data corretta nel fuso
    try:
        dt = datetime.strptime(f"{target_date_str} 12:00:00", "%Y-%m-%d %H:%M:%S")
    except ValueError:
        logger.error(f"Formato data non valido: {target_date_str}. Usa YYYY-MM-DD.")
        return False

    exif_date_str = dt.strftime("%Y:%m:%d %H:%M:%S")
    timestamp = dt.timestamp()

    logger.info(f"Elaborazione: {file_path.name}")

    # 1. Aggiorna EXIF con exiftool
    try:
        # -AllDates scrive DateTimeOriginal, CreateDate, e ModifyDate
        cmd = [
            'exiftool',
            f'-AllDates={exif_date_str}',
            '-overwrite_original',
            str(file_path)
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            logger.error(f"Errore exiftool su {file_path.name}: {result.stderr}")
            return False
    except Exception as e:
        logger.error(f"Eccezione durante esecuzione exiftool per {file_path.name}: {e}")
        return False

    # 2. Aggiorna mtime e atime del filesystem (così il demone, se fallback, legge 12:00:00)
    try:
        os.utime(file_path, (timestamp, timestamp))
    except Exception as e:
        logger.error(f"Errore aggiornamento mtime per {file_path.name}: {e}")
        return False

    logger.info(f"✅ Data di {file_path.name} corretta a {target_date_str} (12:00:00)")

    # 3. Reorganize (spostamento in upload)
    if reorganize:
        dest_path = upload_dir / file_path.name
        try:
            # Evitiamo collisioni immediate in upload
            if dest_path.exists():
                stem = file_path.stem
                suffix = file_path.suffix
                counter = 1
                while True:
                    candidate = upload_dir / f"{stem}_{counter}{suffix}"
                    if not candidate.exists():
                        dest_path = candidate
                        break
                    counter += 1

            shutil.move(str(file_path), str(dest_path))
            logger.info(f"Spostato in {dest_path}")
        except Exception as e:
            logger.error(f"Errore durante lo spostamento di {file_path.name}: {e}")
            return False

    return True

def main():
    parser = argparse.ArgumentParser(
        description='🚑 Script per correggere le date (EXIF e filesystem) di foto importate con orologio fotocamera azzerato.',
        epilog='Esempio: ./fix_dates.py --source /tmp/foto_sbagliate --target-date 2023-08-15 --reorganize'
    )
    
    parser.add_argument(
        '--source', '-s', 
        type=str, 
        required=True,
        help='Percorso della cartella sorgente contenente i file da correggere.'
    )
    
    parser.add_argument(
        '--target-date', '-t', 
        type=str, 
        required=True,
        help='La data corretta da impostare su tutti i file, formato YYYY-MM-DD (es. 2023-08-15).'
    )
    
    parser.add_argument(
        '--reorganize', '-r', 
        action='store_true', 
        help='Se specificato, ultimata la correzione esegue il MOVIMENTO dei file direttamente nella cartella upload/.'
    )

    args = parser.parse_args()

    # Verifica preliminare dipendenze di sistema
    if not check_exiftool():
        logger.error("Errore CRITICO: Comando 'exiftool' non trovato nel sistema.")
        if sys.platform == 'darwin':
            logger.error("Su macOS installa exiftool con: brew install exiftool")
        else:
            logger.error("Devi installare 'perl-Image-ExifTool' (dnf install perl-Image-ExifTool oppure apt install libimage-exiftool-perl) per operare le modifiche senza corrompere i file RAW.")
        sys.exit(1)

    source_dir = Path(args.source)
    if not source_dir.exists() or not source_dir.is_dir():
        logger.error(f"La cartella sorgente [{source_dir}] non esiste o non è una directory.")
        sys.exit(1)

    # Validazione stretta della sintassi data
    try:
        datetime.strptime(args.target_date, "%Y-%m-%d")
    except ValueError:
        logger.error("Formato --target-date NON valido. Deve essere rigorosamente YYYY-MM-DD.")
        sys.exit(1)

    upload_dir = Path.home() / 'Immagini' / 'upload'
    if args.reorganize:
        upload_dir.mkdir(parents=True, exist_ok=True)

    success_count = 0
    error_count = 0

    files_to_process = [f for f in source_dir.iterdir() if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS]
    
    if not files_to_process:
        logger.warning(f"Nessun file supportato trovato nella directory {source_dir}")
        sys.exit(0)

    logger.info(f"Avvio elaborazione ({len(files_to_process)} file) in {source_dir}...")

    # Processiamo
    for file_path in files_to_process:
        ok = fix_file_date(file_path, args.target_date, args.reorganize, upload_dir)
        if ok:
            success_count += 1
        else:
            error_count += 1

    logger.info("=== Riepilogo Analisi ===")
    logger.info(f"✅ File elaborati e corretti con successo: {success_count}")
    if error_count > 0:
        logger.warning(f"❌ File che hanno subito errori: {error_count}")
        
    if args.reorganize and success_count > 0:
        logger.info(f"👉 File pronti in {upload_dir}. Il demone (se attivo) li archivierà a breve.")

if __name__ == '__main__':
    main()
