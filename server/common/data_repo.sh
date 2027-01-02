#!/usr/bin/env bash
# Daten-Repo des Ladelaufs „Revierdaten“: vorige Datei holen und veröffentlichen, ohne dass eine Datei durch einen Fehler verschwindet (#861).
#
#   data_repo.sh previous <Web-Adresse> <Git-Adresse> <Datei> <Ziel>
#       Nur 404 heißt „gibt es noch nicht“ (Ende 0, kein Ziel). Bei jedem anderen Fehler gilt der Git-Stand; geht auch das nicht: Ende 1.
#   data_repo.sh publish <Ordner> <Git-Adresse>
#       Veröffentlicht die JSON-Dateien des Ordners als einzigen Commit. Fehlt dort eine Datei aus KEEP oder ist sie kein gültiges JSON, kommt
#       sie aus dem bisherigen Stand. Lässt der sich nicht lesen, wird nichts veröffentlicht, und der alte Stand bleibt.
set -euo pipefail
export GIT_TERMINAL_PROMPT=0

# Nur Dateien, die das Alter ihrer Werte selbst nennen. Bei Wind, Regen und Seegang zählen App-Versionen vor #913 ab dem Herunterladen: Eine
# alte Datei gälte dort als frisch. Fehlt sie, behält die App ihre letzte mit dem richtigen Alter. Erweitern, wenn alle Geräte die neue Version haben
KEEP="water_dmi.json"

valid() { [ -s "$1" ] && python3 -c 'import json, sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$1" 2>/dev/null; }

# bisheriger Stand nach FETCH_HEAD; 0 = da, 1 = das Repo ist noch leer, 2 = nicht lesbar
fetch_state() {
  local refs
  git fetch -q --depth 1 "$1" main && return 0
  refs=$(git ls-remote "$1") || return 2
  [ -z "$refs" ] && return 1 || return 2
}

previous() {
  local web=$1 repo=$2 file=$3 target=$4 code state=0 tmp
  code=$(curl -sS --retry 2 --max-time 120 -o "$target" -w '%{http_code}' "$web/$file") || code=000
  if [ "$code" = 200 ] && valid "$target"; then return 0; fi
  rm -f "$target"
  if [ "$code" = 404 ]; then echo "$file: noch nicht veröffentlicht"; return 0; fi
  echo "::warning::$file: Abruf gescheitert ($code), nehme den Git-Stand"
  tmp=$(mktemp -d); git init -q "$tmp"; cd "$tmp"
  fetch_state "$repo" || state=$?
  if [ $state = 2 ]; then echo "::warning::$file: auch der Git-Stand ist nicht lesbar"; return 1; fi
  if [ $state = 0 ] && git cat-file -e "FETCH_HEAD:$file" 2>/dev/null; then git show "FETCH_HEAD:$file" > "$target"; fi
  return 0
}

publish() {
  local state=0 f
  cd "$1"
  git init -q -b main
  git config user.name  "wattnfreund-bot"
  git config user.email "wattnfreund-bot@users.noreply.github.com"
  fetch_state "$2" || state=$?
  if [ $state = 2 ]; then echo "::error::Bisheriger Stand des Daten-Repos nicht lesbar, es wird nichts veröffentlicht"; return 1; fi
  for f in *.json; do
    [ -e "$f" ] || continue
    valid "$f" || { echo "::warning::$f ist beschädigt"; rm -f "$f"; }
  done
  if [ $state = 0 ]; then
    for f in $KEEP; do
      [ -e "$f" ] && continue
      git cat-file -e "FETCH_HEAD:$f" 2>/dev/null || continue
      git show "FETCH_HEAD:$f" > "$f"; echo "::warning::$f: zuletzt veröffentlichte Datei bleibt"
    done
  fi
  # ohne diese vier hätte der Lauf schon vorher geendet
  for f in currents.json currents_nord.json waves.json warnings.json; do [ -s "$f" ] || { echo "::error::$f fehlt"; return 1; }; done
  git add -- *.json
  git commit -q -m "Revierdaten $(date -u +%Y-%m-%dT%H:%MZ)"
  git push -q -f "$2" main
}

"$@"
