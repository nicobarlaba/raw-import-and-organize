# macOS Portability Plan

Implementation plan to make the Raw Importer & Organizer runnable on **both Linux and macOS**, as seamlessly as possible.

Companion document: this plan stems from a full code review (Dec 2026). Findings referenced below as `C1`, `H2`, `M3`, etc. refer to that review.

---

## 1. Current status

**The project does NOT currently run on macOS.** Empirically verified on a macOS (darwin) machine:

| Component | Linux | macOS | Evidence / blocker |
|---|---|---|---|
| `raw_organizer_daemon.py` | ✅ | ❌ | System Python here is **3.9.6**; PEP 604 annotations (`str \| None`, lines 62, 83, 111, …) are evaluated at function-definition time → `TypeError`. Requires a 3.10+ venv. |
| `import_raws.py` | ✅ | ⚠️ | Code runs on 3.9, but `find_sd_cards()` (line 50) hardcodes `/run/media/{user}` (Linux udisks2 convention). On macOS removable media mounts under `/Volumes/` → auto-detection always returns `[]` and the script exits 1. |
| `fix_dates.py` | ✅ | ⚠️ | Code is portable, but `exiftool` was not installed (macOS: `brew install exiftool`); error message (line 133) only mentions `dnf`/`apt` package names. |
| Service | ✅ systemd | ❌ | systemd does not exist on macOS; no launchd configuration in the repo. |
| pip dependencies | ✅ | ✅ | `exifread` is pure Python; `watchdog` ships macOS wheels and uses the FSEvents backend (verified against upstream sources). |
| Paths (`~/Immagini`, `~/.config`) | ✅ | ✅ | `Path.home()` is cross-platform. |

**Key insight:** the daemon *code* is already ~100% portable (watchdog picks FSEvents on macOS; `os.utime`, `shutil.move`, `pathlib`, `fcntl` all work on both OSes). The real gaps are only three: **SD-card detection, service manager, Python/exiftool prerequisites**.

Additional note: `/Volumes/` on macOS contains non-removable entries (boot volume `Macintosh HD`, mounted DMGs). The existing "has a `DCIM` subfolder" filter already excludes them, so no extra volume-type detection is strictly required.

---

## 2. Implementation plan

### Phase 0 — Unblock cross-cutting issues (~15 min)

Prerequisites for everything else; these are bugs on *both* platforms.

1. **Fix the path drift (review C3).** The repo lives at `~/Documents/script/raw-import-and-organize/` (or similar), but `raw_organizer.service` (lines 8–9, 16) and the README (lines 42, 61, 84, 90, 118, 167) reference `~/script/raw_importer/`. The systemd unit cannot start as shipped. Pick one canonical location and update all references — or better, generate paths at install time (Phase 3 removes the problem entirely).
2. **Add `.gitignore`** with at least: `venv/`, `*.log`, `__pycache__/`, `.DS_Store`. The README's own setup instructions create `venv/` inside the repo and the service writes `raw_organizer.log` into it; today `git add .` would commit a virtualenv.

### Phase 1 — Python compatibility (~5 min)

- **Option A (recommended, seamless):** add `from __future__ import annotations` at the top of `raw_organizer_daemon.py`. PEP 604 annotations then become lazy strings and the daemon runs on Python **3.9** as well (verified: annotations are the only post-3.9 construct; builtin generics `list[...]`/`tuple[...]` are 3.9+). Keep recommending 3.10+ in docs.
- **Option B:** keep the 3.10+ requirement and document `brew install python@3.12` in the macOS prerequisites.
- Verify with `pip install -r requirements.txt` that `exifread` and `watchdog` accept the chosen target Python (wheels exist for 3.9+; if a future major drops it, apply A and B together).

### Phase 2 — Cross-platform SD-card detection in `import_raws.py` (~30 min)

Replace the Linux-only detection in `find_sd_cards()` (lines 47–62):

```python
import getpass
import sys

def find_sd_cards():
    """Locate mounted SD cards containing a DCIM folder (Linux + macOS)."""
    if sys.platform == 'darwin':
        roots = [Path('/Volumes')]                      # macOS mounts cards as /Volumes/<CARD_NAME>
    else:
        roots = [Path(f'/run/media/{getpass.getuser()}')]  # getuser() also fixes the USER=None case

    sources = []
    for root in roots:
        if not root.exists():
            continue
        for mount_point in root.iterdir():
            if mount_point.is_dir() and (mount_point / 'DCIM').is_dir():
                sources.append(mount_point / 'DCIM')

    # Newest mount first: iterdir() order is filesystem-dependent (fixes review M7).
    return sorted(sources, key=lambda p: p.stat().st_mtime, reverse=True)
```

- The `DCIM` filter naturally excludes the boot volume and DMGs on macOS.
- Update the `--source` help text (line 137) and the error message (line 177) so they no longer hardcode `/run/media/` (mention both `/run/media/` and `/Volumes/`).
- Optional: on macOS, prompt the user to choose when several cards are found instead of silently picking one.

### Phase 3 — macOS service via launchd (~45 min)

1. **Template plist** — add `packaging/com.raworganizer.daemon.plist` (installed as a LaunchAgent in `~/Library/LaunchAgents/`):

   - `Label`: `com.raworganizer.daemon`
   - `ProgramArguments`: `[<venv>/bin/python3, <repo>/raw_organizer_daemon.py, --log-file, <repo>/raw_organizer.log]`
   - `RunAtLoad`: `true`
   - `KeepAlive`: `{ SuccessfulExit: false }` — equivalent of `Restart=on-failure`
   - `StandardOutPath` / `StandardErrorPath`: log file paths (launchd has no journal)
   - `WorkingDirectory`: repo root

2. **Installer script** — add `install_service.sh` that makes the whole thing seamless and permanently fixes review C3:

   - Detect the OS with `uname -s`.
   - Compute all paths from the script's own location (`REPO_DIR="$(cd "$(dirname "$0")" && pwd)"`) instead of hardcoding `~/script/raw_importer`.
   - **Linux:** copy the systemd unit (with paths substituted) to `~/.config/systemd/user/`, then `systemctl --user daemon-reload && systemctl --user enable --now raw_organizer.service`; print the `loginctl enable-linger` hint and `journalctl` command.
   - **macOS:** substitute placeholders in the plist template with absolute paths, copy it to `~/Library/LaunchAgents/`, then `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.raworganizer.daemon.plist`; print the management commands (`launchctl kickstart -k gui/$UID/com.raworganizer.daemon`, `launchctl print gui/$UID/com.raworganizer.daemon`, `tail -f <repo>/raw_organizer.log`).

3. **Log viewing on macOS:** `tail -f <repo>/raw_organizer.log` (already supported via `--log-file`).

### Phase 4 — Daemon robustness for service managers (~30 min)

All of these also fix Linux-side review findings; they pay off on both platforms.

- **SIGTERM handler** → graceful shutdown (`observer.stop()` / `observer.join()`). Both systemd `stop` and launchd termination send SIGTERM; today the `finally` block never runs.
- **Health-aware main loop** (fixes review H2 zombie):

  ```python
  while True:
      time.sleep(1)
      if not observer.is_alive():
          logger.error("Observer thread died; exiting so the service manager can restart us.")
          sys.exit(1)
  ```

  With watchdog 4.x an unhandled exception in the event handler kills the dispatcher thread while the process keeps running (silent zombie, exit code 0). Exiting non-zero lets `Restart=on-failure` (systemd) and `KeepAlive` (launchd) do their job.
- **Single-instance lock** (fixes review M3; `fcntl.flock` works on Linux *and* macOS):

  ```python
  import fcntl

  lock_path = watch_dir / ".raw_organizer.lock"
  lock_fd = open(lock_path, "w")
  try:
      fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
  except OSError:
      sys.exit("Another instance of the daemon is already running.")
  ```

- Optional, same PR: wrap `_handle_event` in try/except (per-file failures must not kill the pipeline), and pin `watchdog>=4,<8` in `requirements.txt`.

### Phase 5 — Documentation (~30 min)

- **README prerequisites:** add macOS instructions — `brew install python@3.12 exiftool` (or any 3.10+ Python) and venv creation; note that `exiftool` is only needed for `fix_dates.py`.
- **README installation:** new macOS section (launchctl flow via `install_service.sh`, or manual plist install); keep the systemd section for Linux.
- **README usage:** note that auto-detection scans `/Volumes/` on macOS and `/run/media/` on Linux; document the manual `--source /Volumes/<CARD>/DCIM` fallback.
- **README accuracy fixes** (from the review): document that the daemon *deletes* exact duplicates (SHA-256 verified); document `history.json`; soften the "guarantees correctness" claim (best-effort EXIF with mtime fallback; `.cr3` not supported by `exifread`); add `fix_dates.py` to the project-structure tree.
- **`fix_dates.py` error message** (line 133): OS-aware install hint (`brew install exiftool` on darwin, `dnf`/`apt` otherwise).

### Phase 6 — Validation (~45 min)

**On macOS:**

1. Create venv with Python 3.10+ → `pip install -r requirements.txt`.
2. Run the daemon in foreground; drop a test RAW file into `~/Immagini/upload/` → verify it is organized into `~/Immagini/YYYY/YYYY-MM-DD/`.
3. Mount an SD card / USB stick containing a `DCIM` folder → run `import_raws.py` **without** `--source` → auto-detection must find it under `/Volumes/`.
4. Run `install_service.sh` → verify the LaunchAgent starts at login; `kill -9` the daemon → verify launchd restarts it.
5. Install exiftool via brew → run `fix_dates.py --help` and a smoke test on a copy folder.

**Regression on Linux:** after Phases 2 and 4, repeat the same checks on the Linux machine/server (detection path and main loop changed; daemon behavior must be unchanged).

---

## 3. Effort estimate

| Phase | Effort |
|---|---|
| 0 — Path drift + `.gitignore` | ~15 min |
| 1 — Python compatibility | ~5 min |
| 2 — Cross-platform SD detection | ~30 min |
| 3 — launchd service + installer | ~45 min |
| 4 — Daemon robustness | ~30 min |
| 5 — Documentation | ~30 min |
| 6 — Validation | ~45 min |
| **Total** | **~3–4 h** |

Phases 0–3 + 5 (~2 h) are the minimum for "runnable on Mac". Phases 2 and 4 touch the same files as the review's Critical/High data-integrity fixes (atomic copy via `.part` + `os.replace`, stability-check loop, per-file try/except) and are natural candidates for the same PRs.

---

## 4. Out of scope (tracked separately in the review)

These review findings are **not** macOS blockers but should be addressed for data safety:

- **C1** — non-atomic copy in `import_raws.py` + stability check that never re-verifies in the daemon → truncated RAW files can be archived as valid.
- **C2** — `_import` collision rename can silently overwrite a previously imported file.
- **H1** — `fix_dates.py` rewrites EXIF in place with `-overwrite_original` (no backup, no dry-run).
- **H3** — `.cr3` files get no EXIF from `exifread` → silently filed by mtime (decide: drop from `RAW_EXTENSIONS` or add an exiftool fallback).
- **H4** — files arriving during the initial scan can be missed forever (no post-start re-scan, no `EventsLostEvent` handling).
- **M1/M2** — TOCTOU + `shutil.move` overwrite semantics; non-atomic cross-device moves.
- **M4** — duplicate deletion should ideally quarantine rather than `unlink`.