import http.client
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from logging import FileHandler, Formatter, StreamHandler, getLogger
from os import getenv
from pathlib import Path
from shutil import copy2, copyfileobj, disk_usage, rmtree
from subprocess import DEVNULL, run

ROOT_PATH = Path(__file__).resolve().parent
TEMP_DIR = ROOT_PATH / ".tmp_bootstrap"
DEFAULT_META_URL = "https://mts2.mcore.xyz"
USER_AGENT = "MCo-Server-Bootstrap/2.6"

_tls = threading.local()
_conns_lock = threading.Lock()
_all_conns: list[http.client.HTTPConnection] = []


def _resolve_dl_dir() -> Path:
    shm = Path("/dev/shm")
    try:
        if shm.is_dir() and disk_usage(shm).free >= 4 * 1024**3:
            return shm / ".tmp_bootstrap"
    except OSError:
        pass
    return TEMP_DIR


DL_DIR = _resolve_dl_dir()

logger = getLogger("bootstrap_logger")
logger.setLevel("INFO")
formatter = Formatter("[%(asctime)s] %(message)s")
for handler in (
    FileHandler(ROOT_PATH / "bootstrap_logs.txt"),
    StreamHandler(sys.stdout),
):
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


def _get_conn(scheme: str, netloc: str) -> tuple[http.client.HTTPConnection, bool]:
    conns = getattr(_tls, "conns", None)
    if conns is None:
        conns = {}
        _tls.conns = conns
    key = (scheme, netloc)
    conn = conns.get(key)
    if conn is not None:
        return conn, True
    if scheme == "https":
        conn = http.client.HTTPSConnection(netloc, timeout=60)
    elif scheme == "http":
        conn = http.client.HTTPConnection(netloc, timeout=60)
    else:
        raise ValueError(f"Unsupported URL scheme: {scheme}")
    conns[key] = conn
    with _conns_lock:
        _all_conns.append(conn)
    return conn, False


def _drop_conn(scheme: str, netloc: str, conn: http.client.HTTPConnection):
    conns = getattr(_tls, "conns", None)
    if conns is not None and conns.get((scheme, netloc)) is conn:
        conns.pop((scheme, netloc), None)
    try:
        conn.close()
    except (OSError, http.client.HTTPException):
        pass


def _close_all_conns():
    with _conns_lock:
        conns = list(_all_conns)
        _all_conns.clear()
    for conn in conns:
        try:
            conn.close()
        except (OSError, http.client.HTTPException):
            pass


def http_download(url: str, dest: Path | None = None) -> bytes | None:
    headers = {"User-Agent": USER_AGENT, "Connection": "keep-alive"}
    for attempt in range(1, 4):
        try:
            current_url = url
            for _ in range(6):
                parsed = urllib.parse.urlsplit(current_url)
                scheme = parsed.scheme.lower()
                netloc = parsed.netloc
                if not scheme or not netloc:
                    raise ValueError(f"Invalid URL: {current_url}")
                target = parsed.path or "/"
                if parsed.query:
                    target = f"{target}?{parsed.query}"

                conn, reused = _get_conn(scheme, netloc)
                try:
                    conn.request("GET", target, headers=headers)
                    resp = conn.getresponse()
                except Exception:
                    _drop_conn(scheme, netloc, conn)
                    if not reused:
                        raise
                    conn, _ = _get_conn(scheme, netloc)
                    try:
                        conn.request("GET", target, headers=headers)
                        resp = conn.getresponse()
                    except Exception:
                        _drop_conn(scheme, netloc, conn)
                        raise

                try:
                    if resp.status in (301, 302, 303, 307, 308):
                        location = resp.getheader("Location")
                        resp.read()
                        if resp.will_close:
                            _drop_conn(scheme, netloc, conn)
                        if location:
                            current_url = urllib.parse.urljoin(current_url, location)
                            continue

                    if resp.status < 200 or resp.status >= 300:
                        resp.read()
                        if resp.will_close:
                            _drop_conn(scheme, netloc, conn)
                        raise urllib.error.HTTPError(
                            current_url, resp.status, resp.reason, resp.headers, None
                        )

                    if dest is None:
                        data = resp.read()
                        if resp.will_close:
                            _drop_conn(scheme, netloc, conn)
                        return data

                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with dest.open("wb") as out:
                        copyfileobj(resp, out, length=131072)
                    if resp.length:
                        raise http.client.IncompleteRead(b"", resp.length)
                    if resp.will_close:
                        _drop_conn(scheme, netloc, conn)
                    return None
                except urllib.error.HTTPError:
                    raise
                except Exception:
                    _drop_conn(scheme, netloc, conn)
                    if dest is not None:
                        dest.unlink(missing_ok=True)
                    raise
            raise RuntimeError(f"Too many redirects for '{url}'")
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
    return None


def encode_url_path(path: str) -> str:
    return "/".join(urllib.parse.quote(seg, safe="") for seg in path.split("/"))


def pull_profiles(meta_url: str):
    temp_archive = DL_DIR / "profiles.7z"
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


def fetch_manifest(meta_url: str) -> tuple[str, list[tuple[str, int, bool]]]:
    raw = http_download(f"{meta_url.rstrip('/')}/modfiles.dbzip")
    text = zlib.decompress(raw).decode("utf-8")
    if text == "bip":
        raise RuntimeError(
            "Mod repository is currently updating ('bip'); aborting bootstrap."
        )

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
    for line in lines[idx + 1 :]:
        if not line:
            continue
        parts = line.split("\t")
        rel_path = parts[0]
        if rel_path.startswith("@"):
            raw_size = int(parts[1])
            compressed_size = int(parts[2])
            entries.append((rel_path, compressed_size, raw_size == compressed_size))

    entries.sort(key=lambda item: item[1], reverse=True)
    return base_url, entries


def download_and_extract_modfile(base_url: str, rel_path: str, is_raw: bool):
    target_path = ROOT_PATH / "mods" / rel_path

    if is_raw:
        url = f"{base_url}/{encode_url_path(rel_path)}"
        logger.info(f"Downloading '{rel_path}'...")
        http_download(url, target_path)
    else:
        archive_rel = f"{rel_path}.7z"
        url = f"{base_url}/{encode_url_path(archive_rel)}"
        temp_path = DL_DIR / "dl" / archive_rel
        stage_dir = TEMP_DIR / "ext" / rel_path

        logger.info(f"Downloading '{archive_rel}'...")
        http_download(url, temp_path)

        logger.info(f"Extracting '{archive_rel}'...")
        rmtree(stage_dir, ignore_errors=True)
        stage_dir.mkdir(parents=True, exist_ok=True)
        try:
            run(
                ["7z", "x", str(temp_path), f"-o{stage_dir}", "-aoa"],
                stdout=DEVNULL,
                check=True,
            )
            temp_path.unlink(missing_ok=True)
            extracted = [
                p
                for p in stage_dir.iterdir()
                if p.is_file() and not p.name.lower().endswith(".chash")
            ]
            if len(extracted) != 1:
                raise RuntimeError(
                    f"Expected 1 extracted file for '{archive_rel}', got {[p.name for p in extracted]}"
                )
            target_path.parent.mkdir(parents=True, exist_ok=True)
            extracted[0].replace(target_path)
        finally:
            temp_path.unlink(missing_ok=True)
            rmtree(stage_dir, ignore_errors=True)

    if rel_path.endswith(".bikey"):
        copy2(target_path, ROOT_PATH / "keys")


def build_and_stage_curator() -> bool:
    if getenv("CURATOR_ENABLED", "true").lower() in ("0", "false", "no"):
        logger.info("CURATOR_ENABLED is disabled; skipping @mco_curator staging.")
        return False

    curator_dir = ROOT_PATH / "curator"
    if not (curator_dir / "Dockerfile").is_file():
        return False

    servermods = ROOT_PATH / "servermods"
    servermods.mkdir(parents=True, exist_ok=True)
    logger.info("Building & staging servermods/@mco_curator in parallel...")

    compose_file = ROOT_PATH / "docker-compose.yml"
    try:
        docker_ok = run(["docker", "compose", "version"], stdout=DEVNULL, stderr=DEVNULL).returncode == 0
    except OSError:
        docker_ok = False
    try:
        if docker_ok and compose_file.is_file():
            run(
                ["docker", "compose", "--file", str(compose_file), "--profile", "curator", "build", "curator"],
                check=True,
            )
            run(
                ["docker", "compose", "--file", str(compose_file), "--profile", "curator", "run", "--rm", "--no-deps", "curator", "--stage-only"],
                check=True,
            )
            logger.info("Staged servermods/@mco_curator via Docker builder.")
            return (servermods / "@mco_curator" / "mco_curator_x64.so").is_file()

        build_sh = curator_dir / "ext" / "build_linux.sh"
        if build_sh.is_file():
            run(["bash", str(build_sh)], check=True)
            staged = curator_dir / "out" / "@mco_curator"
            dest = servermods / "@mco_curator"
            rmtree(dest, ignore_errors=True)
            run(["cp", "-r", str(staged), str(dest)], check=True)
            logger.info("Staged servermods/@mco_curator via local build_linux.sh.")
            return (dest / "mco_curator_x64.so").is_file()
    except Exception as err:
        logger.warning(f"Curator build/stage failed (Arma 3 will still start without AI Curator): {err}")
        rmtree(servermods / "@mco_curator", ignore_errors=True)
    return False


def update_compose_profiles(env_path: Path, enable_curator: bool):
    lines = []
    if env_path.is_file():
        lines = [
            ln for ln in env_path.read_text(encoding="utf-8").splitlines()
            if not ln.strip().startswith("COMPOSE_PROFILES=")
        ]
    lines.append("COMPOSE_PROFILES=curator" if enable_curator else "COMPOSE_PROFILES=")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    load_env(ROOT_PATH / ".env")
    load_env(ROOT_PATH / ".env.arma3")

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
    rmtree(DL_DIR, ignore_errors=True)
    rmtree(TEMP_DIR, ignore_errors=True)
    try:
        # Restore saved server profiles if available
        pull_profiles(meta_url)

        # Create keys folder
        (ROOT_PATH / "keys").mkdir(parents=True, exist_ok=True)

        # Fetch manifest and download/extract mods from R2
        base_url, mod_entries = fetch_manifest(meta_url)
        logger.info(f"Syncing {len(mod_entries)} mod files from {base_url}...")

        workers = min(8, (os.cpu_count() or 4) * 2)
        curator_ready = False
        with ThreadPoolExecutor(max_workers=workers) as executor:
            curator_future = executor.submit(build_and_stage_curator)
            mod_futures = [
                executor.submit(
                    download_and_extract_modfile,
                    base_url,
                    rel_path,
                    is_raw,
                )
                for rel_path, _, is_raw in mod_entries
            ]
            for future in as_completed(mod_futures):
                future.result()
            curator_ready = bool(curator_future.result())
        update_compose_profiles(ROOT_PATH / ".env", curator_ready)
    finally:
        _close_all_conns()
        rmtree(DL_DIR, ignore_errors=True)
        rmtree(TEMP_DIR, ignore_errors=True)

    logger.info("Bootstrap complete.")
