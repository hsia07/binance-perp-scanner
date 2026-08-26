#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_ROOT="${HOME}/.local/share/gmgn-early-radar"
BIN_DIR="${HOME}/.local/bin"
DATA_DIR="${HOME}/persistent-artifacts/gmgn-early-radar"
WRAPPER="${BIN_DIR}/gmgn-early-radar"
CRON_MARKER="# GMGN_EARLY_RADAR_M1"

mkdir -p "${INSTALL_ROOT}" "${BIN_DIR}" "${DATA_DIR}"

if ! command -v python3.10 >/dev/null 2>&1; then
  echo "ERROR: python3.10 is required (the production VM already uses it)." >&2
  exit 1
fi

if ! command -v npm >/dev/null 2>&1; then
  echo "ERROR: npm is required to install GMGN's official gmgn-cli." >&2
  exit 1
fi

export PATH="${BIN_DIR}:${PATH}"
if ! command -v gmgn-cli >/dev/null 2>&1; then
  echo "Installing official gmgn-cli into ${HOME}/.local ..."
  npm install -g gmgn-cli --prefix "${HOME}/.local"
fi

# Install a private runtime copy outside the GitHub Actions checkout. This
# avoids the minute radar racing with actions/checkout during the hourly
# production Binance workflow.
rm -rf "${INSTALL_ROOT}/gmgn_early_radar" "${INSTALL_ROOT}/scripts"
mkdir -p "${INSTALL_ROOT}/scripts"
cp -R "${REPO_ROOT}/gmgn_early_radar" "${INSTALL_ROOT}/gmgn_early_radar"
cp "${REPO_ROOT}/scripts/run_gmgn_early_radar.py" "${INSTALL_ROOT}/scripts/run_gmgn_early_radar.py"
chmod 0755 "${INSTALL_ROOT}/scripts/run_gmgn_early_radar.py"

cat > "${WRAPPER}" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PATH="${HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"
export GMGN_RADAR_DATA_DIR="${DATA_DIR}"
exec python3.10 "${INSTALL_ROOT}/scripts/run_gmgn_early_radar.py" "\$@"
EOF
chmod 0755 "${WRAPPER}"

if ! gmgn-cli config --check >/dev/null 2>&1; then
  cat >&2 <<'EOF'
GMGN CLI is installed, but the production API key is not configured yet.

Do this DIRECTLY on the VM (do not paste the key into chat or commit it):
  gmgn-cli config
  gmgn-cli config --apply <YOUR_READ_ONLY_GMGN_API_KEY>
  gmgn-cli config --check

Also whitelist this VM's public IPv4 in GMGN API Management. GMGN's CLI
documentation says IPv6 is not supported. After config --check succeeds,
run this installer again; the second run will add the one-minute cron job.
EOF
  exit 2
fi

# Smoke test before enabling cron. Public output is discarded; no secret is
# printed. The command itself is read-only.
GMGN_RADAR_CHAINS=base GMGN_RADAR_MAX_ENRICH=1 "${WRAPPER}" >/dev/null

CRON_LINE="* * * * * ${WRAPPER} >> ${DATA_DIR}/cron.log 2>&1 ${CRON_MARKER}"
TMP_CRON="$(mktemp)"
trap 'rm -f "${TMP_CRON}"' EXIT
(crontab -l 2>/dev/null || true) | grep -Fv "${CRON_MARKER}" > "${TMP_CRON}"
printf '%s\n' "${CRON_LINE}" >> "${TMP_CRON}"
crontab "${TMP_CRON}"

cat <<EOF
GMGN_EARLY_RADAR_M1 installed.
Runtime: ${INSTALL_ROOT}
State:   ${DATA_DIR}/state.json
Events:  ${DATA_DIR}/candidate_events.jsonl
Alerts:  ${DATA_DIR}/alerts.jsonl
Log:     ${DATA_DIR}/cron.log
Cadence: every 1 minute (local cron, protected by a non-overlap file lock)
Mode:    READ-ONLY / NO ORDER PLACEMENT
EOF
