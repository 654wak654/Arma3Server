import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
from string import Template

import local
import workshop


def mod_param(name, mods):
    return f"-{name}={';'.join(mods)}"


def env_defined(key):
    return key in os.environ and len(os.environ[key]) > 0


CONFIG_FILE = os.environ["ARMA_CONFIG"]
KEYS = "/arma3/keys"

if (
    env_defined("CLEAR_KEYS")
    and os.environ["CLEAR_KEYS"] == "true"
    and os.path.isdir(KEYS)
):
    for entry in os.listdir(KEYS):
        if entry.lower() == "a3.bikey":
            continue
        path = os.path.join(KEYS, entry)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
if not os.path.isdir(KEYS):
    if os.path.exists(KEYS):
        os.remove(KEYS)
    os.makedirs(KEYS)

if os.environ["SKIP_INSTALL"] in ["", "false"]:
    # Install Arma

    steamcmd = ["/steamcmd/steamcmd.sh"]
    steamcmd.extend(["+force_install_dir", "/arma3"])
    steamcmd.extend(["+login", os.environ["STEAM_USER"], os.environ["STEAM_PASSWORD"]])
    steamcmd.extend(["+app_update", "233780"])
    if env_defined("STEAM_BRANCH"):
        steamcmd.extend(["-beta", os.environ["STEAM_BRANCH"]])
    if env_defined("STEAM_BRANCH_PASSWORD"):
        steamcmd.extend(["-betapassword", os.environ["STEAM_BRANCH_PASSWORD"]])
    steamcmd.extend(["validate"])
    if env_defined("STEAM_ADDITIONAL_DEPOT"):
        for depot in os.environ["STEAM_ADDITIONAL_DEPOT"].split("|"):
            depot_parts = depot.split(",")
            steamcmd.extend(
                ["+login", os.environ["STEAM_USER"], os.environ["STEAM_PASSWORD"]]
            )
            steamcmd.extend(
                ["+download_depot", "233780", depot_parts[0], depot_parts[1]]
            )
    steamcmd.extend(["+quit"])
    subprocess.call(steamcmd)

if env_defined("STEAM_ADDITIONAL_DEPOT"):
    for depot in os.environ["STEAM_ADDITIONAL_DEPOT"].split("|"):
        depot_parts = depot.split(",")
        depot_dir = (
            f"/steamcmd/linux32/steamapps/content/app_233780/depot_{depot_parts[0]}/"
        )
        for file in os.listdir(depot_dir):
            shutil.copytree(depot_dir + file, "/arma3/", dirs_exist_ok=True)
            print(f"Moved {file} to /arma3")

# Mods

mods = []

if os.environ["MODS_PRESET"] != "":
    mods.extend(workshop.preset(os.environ["MODS_PRESET"]))

if os.environ["MODS_LOCAL"] == "true" and os.path.exists("mods"):
    mods.extend(local.mods("mods"))

launch = [
    os.environ["ARMA_BINARY"],
    f"-limitFPS={os.environ['ARMA_LIMITFPS']}",
    f"-world={os.environ['ARMA_WORLD']}",
]
if env_defined("ARMA_PARAMS"):
    launch.extend(shlex.split(os.environ["ARMA_PARAMS"]))
launch.append(mod_param("mod", mods))

if os.environ["ARMA_CDLC"] != "":
    for cdlc in os.environ["ARMA_CDLC"].split(";"):
        if cdlc:
            launch.append(f"-mod={cdlc}")

clients = int(os.environ["HEADLESS_CLIENTS"])
print("Headless Clients:", clients)

hc_procs = []
if clients != 0:
    with open(f"/arma3/configs/{CONFIG_FILE}") as config:
        data = config.read()
        regex = r"(.+?)(?:\s+)?=(?:\s+)?(.+?)(?:$|\/|;)"

        config_values = {}

        for match in re.finditer(regex, data, re.MULTILINE):
            config_values[match.group(1).strip().lower()] = match.group(2).strip()

        if "headlessclients[]" not in config_values:
            data += '\nheadlessclients[] = {"127.0.0.1"};\n'
        if "localclient[]" not in config_values:
            data += '\nlocalclient[] = {"127.0.0.1"};\n'

        with open("/tmp/arma3.cfg", "w") as tmp_config:
            tmp_config.write(data)
        launch.append("-config=/tmp/arma3.cfg")

    client_launch = [
        *launch,
        "-client",
        "-connect=127.0.0.1",
        f"-port={os.environ['PORT']}",
    ]
    if "password" in config_values:
        password = config_values["password"]
        if len(password) >= 2 and password[0] == '"' and password[-1] == '"':
            password = password[1:-1]
        if password:
            client_launch.append(f"-password={password}")

    for i in range(0, clients):
        hc_template = Template(
            os.environ["HEADLESS_CLIENTS_PROFILE"]
        )  # eg. '$profile-hc-$i'
        hc_name = hc_template.substitute(
            profile=os.environ["ARMA_PROFILE"],
            i=i,
            ii=i + 1,
        )

        hc_launch = [*client_launch, f"-name={hc_name}"]
        print(f"LAUNCHING ARMA CLIENT {i} WITH", shlex.join(hc_launch), flush=True)
        hc_procs.append(subprocess.Popen(hc_launch))

else:
    launch.append(f"-config=/arma3/configs/{CONFIG_FILE}")

launch.extend(
    [
        f"-port={os.environ['PORT']}",
        f"-name={os.environ['ARMA_PROFILE']}",
        "-profiles=/arma3/configs/profiles",
    ]
)

if os.path.exists("servermods"):
    server_mods = local.mods("servermods")
    if server_mods:
        launch.append(mod_param("serverMod", server_mods))

print("LAUNCHING ARMA SERVER WITH", shlex.join(launch), flush=True)
if not hc_procs:
    os.execvp(launch[0], launch)

server = subprocess.Popen(launch)


def _forward_signal(signum, _frame):
    for proc in [server, *hc_procs]:
        if proc.poll() is None:
            proc.send_signal(signum)


signal.signal(signal.SIGINT, _forward_signal)
signal.signal(signal.SIGTERM, _forward_signal)
returncode = server.wait()
for proc in hc_procs:
    if proc.poll() is None:
        proc.terminate()
sys.exit(returncode)
