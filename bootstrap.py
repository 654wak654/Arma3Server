from concurrent.futures import ThreadPoolExecutor, as_completed
from logging import FileHandler, Formatter, StreamHandler, getLogger
import os
from os import getenv
from pathlib import Path
from shutil import copy2, copyfileobj, rmtree
from subprocess import DEVNULL, run
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

ROOT_PATH = Path(__file__).resolve().parent
DEFAULT_META_URL = "https://mts2.mcore.xyz"
USER_AGENT = "MCo-Server-Bootstrap/2.6"

logger = getLogger("bootstrap_logger")
logger.setLevel("INFO")
formatter = Formatter("[%(asctime)s] %(message)s")
for handler in (FileHandler(ROOT_PATH / "bootstrap_logs.txt"), StreamHandler(sys.stdout)):
    handler.setFormatter(formatter)
    logger.addHandler(handler)


def load_env(env_path: Path):
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


def http_download(url: str, dest: Path | None = None) -> bytes | None:
    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as resp:
                if dest is None:
                    return resp.read()
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("wb") as out:
                    copyfileobj(resp, out, length=131072)
                return None
        except urllib.error.HTTPError as err:
            if err.code == 404 or attempt == 3:
                raise
            logger.warning(f"Download retry {attempt}/3 for '{url}': {err}")
            time.sleep(attempt * 2)
        except Exception as err:
            if attempt == 3:
                raise
            logger.warning(f"Download retry {attempt}/3 for '{url}': {err}")
            time.sleep(attempt * 2)


def encode_url_path(path: str) -> str:
    return "/".join(urllib.parse.quote(seg, safe="") for seg in path.split("/"))


def pull_profiles(meta_url: str):
    temp_archive = Path("/tmp/profiles.7z")
    temp_archive.unlink(missing_ok=True)
    url = f"{meta_url.rstrip('/')}/profiles.7z"

    logger.info(f"Checking for saved server profiles at {url}...")
    try:
        http_download(url, temp_archive)
    except urllib.error.HTTPError as err:
        if err.code == 404:
            logger.info("No profiles.7z found; keeping repository configs/profiles.")
            return
        raise

    profiles_dir = ROOT_PATH / "configs" / "profiles"
    rmtree(profiles_dir, ignore_errors=True)
    profiles_dir.mkdir(parents=True, exist_ok=True)
    try:
        run(
            ["7z", "x", str(temp_archive), f"-o{profiles_dir}", "-aoa"],
            stdout=DEVNULL,
            check=True,
        )
    finally:
        temp_archive.unlink(missing_ok=True)
    logger.info("Restored configs/profiles from profiles.7z.")


def fetch_manifest(meta_url: str) -> tuple[str, list[tuple[str, int]]]:
    raw = http_download(f"{meta_url.rstrip('/')}/modfiles.dbzip")
    text = zlib.decompress(raw).decode("utf-8")
    if text == "bip":
        raise RuntimeError("Mod repository is currently updating ('bip'); aborting bootstrap.")

    lines = text.splitlines()
    headers = {}
    idx = 0
    while idx < len(lines) and lines[idx]:
        if "\t" in lines[idx]:
            k, v = lines[idx].split("\t", 1)
            headers[k] = v
        idx += 1

    base_url = headers.get("baseUrl", "").rstrip("/")
    if not base_url:
        raise RuntimeError("Manifest missing baseUrl header")

    entries = []
    for line in lines[idx + 1:]:
        if not line:
            continue
        parts = line.split("\t")
        rel_path = parts[0]
        if rel_path.startswith("@"):
            entries.append((rel_path, int(parts[2])))

    entries.sort(key=lambda item: item[1], reverse=True)
    return base_url, entries


def download_and_extract_modfile(base_url: str, rel_path: str):
    archive_rel = f"{rel_path}.7z"
    url = f"{base_url}/{encode_url_path(archive_rel)}"
    temp_path = Path("/tmp/mods") / archive_rel
    extract_path = (ROOT_PATH / "mods" / rel_path).parent

    logger.info(f"Downloading '{archive_rel}'...")
    http_download(url, temp_path)

    logger.info(f"Extracting '{archive_rel}'...")
    extract_path.mkdir(parents=True, exist_ok=True)
    try:
        run(
            ["7z", "x", str(temp_path), f"-o{extract_path}", "-aoa"],
            stdout=DEVNULL,
            check=True,
        )
    finally:
        temp_path.unlink(missing_ok=True)

    if rel_path.endswith(".bikey"):
        copy2(ROOT_PATH / "mods" / rel_path, ROOT_PATH / "keys")


if __name__ == "__main__":
    load_env(ROOT_PATH / ".env")

    # Add passwords to config
    config_file = ROOT_PATH / "configs" / "server.cfg"
    config_text = config_file.read_text(encoding="utf-8")
    config_file.write_text(
        config_text.replace(
            "SERVER_PASSWORD_REPLACE",
            getenv("ARMA_SERVER_PASSWORD", ""),
        ).replace(
            "SERVER_ADMIN_PASSWORD_REPLACE",
            getenv("ARMA_ADMIN_PASSWORD", ""),
        ),
        encoding="utf-8",
    )

    meta_url = getenv("MCO_META_URL", DEFAULT_META_URL)

    # Restore saved server profiles if available
    pull_profiles(meta_url)

    # Create keys folder
    (ROOT_PATH / "keys").mkdir(parents=True, exist_ok=True)

    # Fetch manifest and download/extract mods from R2
    base_url, mod_entries = fetch_manifest(meta_url)
    logger.info(f"Syncing {len(mod_entries)} mod files from {base_url}...")

    workers = min(8, (os.cpu_count() or 4) * 2)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(download_and_extract_modfile, base_url, rel_path)
            for rel_path, _ in mod_entries
        ]
        for future in as_completed(futures):
            future.result()

    logger.info("Bootstrap complete.")
