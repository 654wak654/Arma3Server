#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

OUT_MOD="../out/@mco_curator"
mkdir -p build-linux "${OUT_MOD}/addons"

echo "[1/3] Building mco_curator_x64.so..."
g++ -std=c++17 -O2 -Wall -Wextra -fPIC -fvisibility=hidden -fvisibility-inlines-hidden -ffunction-sections -fdata-sections -pthread -shared \
    -static-libstdc++ -static-libgcc \
    -Wl,--gc-sections \
    -Wl,--exclude-libs,ALL \
    -Wl,--version-script=src/exports.map \
    -Wl,--wrap=__isoc23_strtoul \
    -o build-linux/mco_curator_x64.so \
    src/main.cpp src/http_linux.cpp \
    -ldl -pthread -s

cp -f build-linux/mco_curator_x64.so "${OUT_MOD}/mco_curator_x64.so"

echo "[2/3] Checking exported RVExtension symbols, static C++ runtime, and Debian Bookworm ABI..."
readelf -Ws --wide "${OUT_MOD}/mco_curator_x64.so" | grep -E 'RVExtension'

needed_libs="$(readelf -d "${OUT_MOD}/mco_curator_x64.so" | grep -E '\(NEEDED\)' || true)"
echo "${needed_libs}"
if echo "${needed_libs}" | grep -qE 'libstdc\+\+|libgcc_s'; then
    echo "ERROR: mco_curator_x64.so still dynamically links libstdc++ or libgcc_s!" >&2
    exit 1
fi

max_glibc="$(readelf --dyn-syms --wide "${OUT_MOD}/mco_curator_x64.so" | grep -oE 'GLIBC_[0-9]+\.[0-9]+(\.[0-9]+)?' | sort -Vu | tail -n 1 || true)"
max_glibcxx="$(readelf --dyn-syms --wide "${OUT_MOD}/mco_curator_x64.so" | grep -oE '(GLIBCXX|CXXABI)_[0-9]+\.[0-9]+(\.[0-9]+)?' | sort -Vu | tail -n 1 || true)"
echo "Highest required GLIBC   : ${max_glibc:-none}"
echo "Highest required GLIBCXX : ${max_glibcxx:-none}"

if [ -n "${max_glibc}" ]; then
    ver="${max_glibc#GLIBC_}"
    if [ "$(printf '%s\n2.36\n' "${ver}" | sort -V | tail -n 1)" != "2.36" ]; then
        echo "ERROR: ${max_glibc} is newer than Debian Bookworm's GLIBC_2.36!" >&2
        exit 1
    fi
fi

if [ -n "${max_glibcxx}" ]; then
    echo "ERROR: Unexpected dynamic C++ runtime symbol requirement: ${max_glibcxx}" >&2
    exit 1
fi

echo "[3/3] Packing mco_curator.pbo..."
python3 ../tools/pack_pbo.py ../addon/mco_curator "${OUT_MOD}/addons/mco_curator.pbo"

cat > "${OUT_MOD}/mod.cpp" << 'EOF'
name = "[MCo] AI Curator";
author = "MCo";
tooltip = "MCo AI Curator & Remote Script Fetcher (Server-Only)";
EOF

echo "Done! Staged: ${OUT_MOD}"
