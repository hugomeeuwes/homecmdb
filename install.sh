#!/usr/bin/env bash
# Install or update HomeCMDB from a (private) GitHub repository into Home
# Assistant's config folder. Meant for the Terminal / SSH app on HA OS, but
# works on any system with bash, curl and tar.
#
# First install (asks for the token without echoing it):
#   read -rsp "GitHub token: " T && echo && curl -fsSL \
#     -H "Authorization: Bearer $T" -H "Accept: application/vnd.github.raw" \
#     https://api.github.com/repos/hugomeeuwes/homecmdb/contents/install.sh \
#     | HOMECMDB_TOKEN="$T" bash
#
# Update later:
#   bash /config/.homecmdb/install.sh
#
# Environment variables:
#   HOMECMDB_TOKEN   GitHub token (fine-grained, read-only Contents on this repo)
#   HOMECMDB_REF     branch or tag to install (default: latest release, else main)
#   HOMECMDB_CONFIG  Home Assistant config folder (default: /config or /homeassistant)
#   HOMECMDB_REPO    owner/name (default: hugomeeuwes/homecmdb)
set -euo pipefail

REPO="${HOMECMDB_REPO:-hugomeeuwes/homecmdb}"
DOMAIN="homecmdb"
API="https://api.github.com/repos/${REPO}"

say() { printf '%s\n' "$*"; }
fail() { printf 'FOUT: %s\n' "$*" >&2; exit 1; }

command -v curl >/dev/null || fail "curl ontbreekt."
command -v tar >/dev/null || fail "tar ontbreekt."

# --- Home Assistant config folder -------------------------------------------
CONFIG="${HOMECMDB_CONFIG:-}"
if [ -z "$CONFIG" ]; then
  for dir in /config /homeassistant; do
    if [ -f "$dir/configuration.yaml" ]; then CONFIG="$dir"; break; fi
  done
fi
[ -n "$CONFIG" ] && [ -d "$CONFIG" ] \
  || fail "Home Assistant-configmap niet gevonden. Zet HOMECMDB_CONFIG=/pad/naar/config."

STATE_DIR="$CONFIG/.homecmdb"
TOKEN_FILE="$STATE_DIR/token"
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"

# --- Token --------------------------------------------------------------------
TOKEN="${HOMECMDB_TOKEN:-}"
if [ -z "$TOKEN" ] && [ -f "$TOKEN_FILE" ]; then
  TOKEN="$(cat "$TOKEN_FILE")"
fi
if [ -z "$TOKEN" ] && [ -r /dev/tty ]; then
  printf 'GitHub-token: ' >/dev/tty
  read -rs TOKEN </dev/tty
  printf '\n' >/dev/tty
fi
[ -n "$TOKEN" ] || fail "Geen GitHub-token. Zet HOMECMDB_TOKEN of draai het script interactief."

api() {
  curl -fsSL -H "Authorization: Bearer $TOKEN" \
    -H "X-GitHub-Api-Version: 2022-11-28" "$@"
}

status="$(curl -s -o /dev/null -w '%{http_code}' \
  -H "Authorization: Bearer $TOKEN" "$API")"
case "$status" in
  200) ;;
  401) rm -f "$TOKEN_FILE"; fail "Token ongeldig of verlopen (401). Maak een nieuw token en draai de installatieregel opnieuw." ;;
  403|404) fail "Token heeft geen toegang tot $REPO ($status). Geef het token leesrecht op Contents van deze repo." ;;
  *) fail "GitHub antwoordt met $status. Controleer de internetverbinding." ;;
esac

# Save the token for later updates (only readable by this user).
( umask 077; printf '%s' "$TOKEN" >"$TOKEN_FILE" )

# --- Which version ------------------------------------------------------------
REF="${HOMECMDB_REF:-}"
if [ -z "$REF" ]; then
  REF="$(api -H "Accept: application/vnd.github+json" "$API/releases/latest" 2>/dev/null \
    | sed -n 's/^ *"tag_name": *"\([^"]*\)".*/\1/p' | head -n1 || true)"
fi
REF="${REF:-main}"

# --- Download and install ------------------------------------------------------
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

say "HomeCMDB downloaden ($REPO @ $REF)..."
api -o "$TMP/src.tar.gz" "$API/tarball/$REF" || fail "Downloaden van $REF mislukt."
mkdir "$TMP/src"
tar -xzf "$TMP/src.tar.gz" -C "$TMP/src" --strip-components=1

NEW="$TMP/src/custom_components/$DOMAIN"
[ -f "$NEW/manifest.json" ] || fail "custom_components/$DOMAIN niet gevonden in de download."
VERSION="$(sed -n 's/^ *"version": *"\([^"]*\)".*/\1/p' "$NEW/manifest.json" | head -n1)"

TARGET="$CONFIG/custom_components/$DOMAIN"
OLD_VERSION=""
if [ -f "$TARGET/manifest.json" ]; then
  OLD_VERSION="$(sed -n 's/^ *"version": *"\([^"]*\)".*/\1/p' "$TARGET/manifest.json" | head -n1)"
fi

mkdir -p "$CONFIG/custom_components"
rm -rf "$STATE_DIR/previous"
if [ -d "$TARGET" ]; then
  mv "$TARGET" "$STATE_DIR/previous"
fi
cp -R "$NEW" "$TARGET"
find "$TARGET" -name '__pycache__' -type d -prune -exec rm -rf {} +

# Keep a copy of this script for updates.
cp "$TMP/src/install.sh" "$STATE_DIR/install.sh" 2>/dev/null && chmod 700 "$STATE_DIR/install.sh" || true

if [ -n "$OLD_VERSION" ]; then
  say "HomeCMDB bijgewerkt: $OLD_VERSION -> $VERSION (vorige versie bewaard in $STATE_DIR/previous)."
else
  say "HomeCMDB $VERSION geinstalleerd in $TARGET."
fi
say "Bijwerken kan later met:  bash $STATE_DIR/install.sh"

# --- Restart -------------------------------------------------------------------
if command -v ha >/dev/null 2>&1 && [ -r /dev/tty ]; then
  printf 'Home Assistant nu herstarten? [j/N] ' >/dev/tty
  read -r answer </dev/tty || answer=""
  case "$answer" in
    j|J|y|Y) say "Herstarten..."; ha core restart ;;
    *) say "Herstart Home Assistant zelf om de nieuwe versie te laden." ;;
  esac
else
  say "Herstart Home Assistant om de nieuwe versie te laden."
fi
