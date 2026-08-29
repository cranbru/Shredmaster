import os
import secrets
import time
import threading
import logging

from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Optional, Callable, Dict, Any


class BaseShredder(ABC):
    """Base class for all shredding algorithms."""

    def __init__(self, dry_run=False, logger=None):
        self.dry_run = dry_run
        self.logger = logger or logging.getLogger("ShredMaster")
        self.lock = threading.Lock()

    @abstractmethod
    def get_patterns(self) -> List[str]:
        """Return the overwrite patterns used by the shredding algorithm."""
        ...

    @abstractmethod
    def get_name(self) -> str:
        """Return the human-readable name of the algorithm."""
        ...

    def log(self, msg: str):
        """Thread-safe logging."""
        with self.lock:
            self.logger.info(msg)

    def overwrite_file(self, filepath: str, secure_rename=False) -> bool:
        """Overwrite a file using the configured patterns and then delete it."""
        try:
            if not os.path.exists(filepath):
                self.log(f"File not found: {filepath}")
                return False

            if self.dry_run:
                self.log(f"[DRY RUN] Would shred: {filepath}")
                return True

            size = os.path.getsize(filepath)

            # Empty file
            if size == 0:
                os.remove(filepath)
                self.log(f"Successfully deleted empty file: {filepath}")
                return True

            # Overwrite the file
            with open(filepath, "r+b") as f:
                patterns = self.get_patterns()

                for i, pattern in enumerate(patterns, 1):
                    self.log(
                        f"Pass {i}/{len(patterns)} on {filepath}"
                    )
                    self._write_pattern(f, size, pattern)

            # Optionally rename before deletion
            if secure_rename:
                filepath = self._secure_rename(filepath)

            os.remove(filepath)

            self.log(f"Successfully shredded: {filepath}")
            return True

        except Exception as e:
            self.logger.exception(
                f"Error shredding {filepath}: {e}"
            )
            return False

    def _write_pattern(self, file_obj, size: int, pattern: str):
        """Write a specific byte pattern across the entire file."""
        block = 1024 * 1024  # 1 MB

        file_obj.seek(0)
        remaining = size

        while remaining > 0:
            chunk_size = min(block, remaining)

            if pattern.upper() == "RANDOM":
                data = secrets.token_bytes(chunk_size)
            else:
                byte_val = int(pattern, 16)
                data = bytes([byte_val]) * chunk_size

            file_obj.write(data)
            remaining -= chunk_size

        file_obj.flush()
        os.fsync(file_obj.fileno())

    def _secure_rename(self, filepath: str) -> str:
        """Rename the file randomly before deletion."""
        dir_ = os.path.dirname(filepath)
        base = os.path.basename(filepath)

        randname = "".join(
            secrets.choice(
                "abcdefghijklmnopqrstuvwxyz0123456789"
            )
            for _ in range(len(base))
        )

        new_path = os.path.join(dir_, randname)

        counter = 0

        while os.path.exists(new_path):
            counter += 1
            new_path = os.path.join(
                dir_,
                f"{randname}_{counter}"
            )

        os.rename(filepath, new_path)

        self.log(
            f"Renamed {filepath} -> {new_path}"
        )

        return new_path


class SimpleShredder(BaseShredder):
    """Simple one-pass overwrite."""

    def get_patterns(self) -> List[str]:
        return ["00"]

    def get_name(self) -> str:
        return "Simple (1-pass)"


class DoDShredder(BaseShredder):
    """DoD-style three-pass overwrite."""

    def get_patterns(self) -> List[str]:
        return [
            "00",
            "FF",
            "RANDOM"
        ]

    def get_name(self) -> str:
        return "DoD 5220.22-M (3-pass)"


class GutmannShredder(BaseShredder):
    """35-pass Gutmann-style overwrite."""

    def get_patterns(self) -> List[str]:

        specific = [
            "55",
            "AA",
            "92",
            "49",
            "24",
            "00",
            "11",
            "22",
            "33",
            "44",
            "55",
            "66",
            "77",
            "88",
            "99",
            "AA",
            "BB",
            "CC",
            "DD",
            "EE",
            "FF",
        ]

        return (
            ["RANDOM"] * 4
            + specific
            + ["RANDOM"] * 10
        )

    def get_name(self) -> str:
        return "Gutmann (35-pass)"


class CustomShredder(BaseShredder):
    """User-defined shredding algorithm."""

    def __init__(
        self,
        pattern,
        passes,
        dry_run=False,
        logger=None
    ):
        super().__init__(dry_run, logger)

        self.pattern = pattern
        self.passes = passes

    def get_patterns(self) -> List[str]:

        if self.pattern:
            base = [
                p.strip().upper()
                for p in self.pattern.split(",")
                if p.strip()
            ]
        else:
            base = ["RANDOM"]

        if not base:
            base = ["RANDOM"]

        return [
            base[i % len(base)]
            for i in range(self.passes)
        ]

    def get_name(self) -> str:
        return f"Custom ({self.passes}-pass)"


class ShredMasterCore:
    """
    Core shredding engine.

    Handles:
    - Shredding algorithms
    - Threading
    - Cancellation
    - Progress reporting
    - Configuration
    """

    def __init__(self, logger=None):

        self.logger = (
            logger
            or logging.getLogger("ShredMaster")
        )

        self.cancel_flag = threading.Event()

        self.threads = 4
        self.algorithm = "simple"
        self.dry_run = False
        self.secure_rename = False

        self.custom_pattern = ""
        self.custom_passes = 3

        self._make_shredder()

    def _make_shredder(self):
        """Create the shredding algorithm based on settings."""

        alg = self.algorithm

        if alg == "simple":
            self.shredder = SimpleShredder(
                self.dry_run,
                self.logger
            )

        elif alg == "DoD":
            self.shredder = DoDShredder(
                self.dry_run,
                self.logger
            )

        elif alg == "Gutmann":
            self.shredder = GutmannShredder(
                self.dry_run,
                self.logger
            )

        else:
            self.shredder = CustomShredder(
                self.custom_pattern,
                self.custom_passes,
                self.dry_run,
                self.logger
            )

    def update_settings(
        self,
        cfg: Dict[str, Any]
    ):
        """Update configuration settings."""

        for key, value in cfg.items():
            setattr(self, key, value)

        self._make_shredder()

    def cancel(self):
        """Cancel the current shredding operation."""
        self.cancel_flag.set()

    def reset_cancel(self):
        """Reset the cancellation flag."""
        self.cancel_flag.clear()

    def shred_files(
        self,
        files: List[str],
        progress: Optional[
            Callable[[int, int], None]
        ] = None
    ):

        start = time.time()

        success = 0
        total = len(files)

        # Reset cancellation state before starting
        self.reset_cancel()

        self.logger.info(
            f"Starting shredding of {total} file(s) "
            f"using {self.shredder.get_name()}"
        )

        if total == 0:
            self.logger.info(
                "No files selected for shredding."
            )
            return 0, 0, 0.0

        with ThreadPoolExecutor(
            max_workers=self.threads
        ) as executor:

            future_to_file = {
                executor.submit(
                    self.shredder.overwrite_file,
                    filepath,
                    self.secure_rename
                ): filepath
                for filepath in files
            }

            done = 0

            for future in as_completed(
                future_to_file
            ):

                filepath = future_to_file[future]

                if self.cancel_flag.is_set():

                    self.logger.info(
                        "Operation cancelled by user."
                    )

                    # Cancel futures that haven't started
                    for pending_future in future_to_file:
                        if not pending_future.done():
                            pending_future.cancel()

                    break

                try:

                    if future.result():
                        success += 1

                except Exception as e:

                    self.logger.exception(
                        f"Failed to shred {filepath}: {e}"
                    )

                done += 1

                if progress:
                    progress(done, total)

        elapsed = time.time() - start

        self.logger.info(
            f"Done: {success}/{total} files "
            f"in {elapsed:.2f}s"
        )

        return success, total, elapsed