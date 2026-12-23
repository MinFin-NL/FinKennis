#!/usr/bin/env bash
#
# Controleert de mounts met managed identity voordat de apps erop overstappen.
# Draait als eenmalige Container Apps-job (zie azure-pipelines.yml), met beide
# shares twee keer gemount: /oud met de accountsleutel, /nieuw met de identity.
#
#   1. Zijn alle uploads en dumps via beide mounts gelijk?
#   2. Kan de een wijzigen en verwijderen wat de ander schreef?
#   3. Proefherstel: start een tijdelijke Postgres precies zoals main.bicep dat
#      doet, met de dump van de nieuwe mount, en vergelijk met de echte database.
#      pg-restore.sh draait als gebruiker postgres, niet als root; kan die de
#      dumps niet lezen, dan zou de echte database leeg starten.
#
# Echte bestanden worden alleen gelezen. Van de echte database worden alleen rijen
# geteld. De verbinding daarvoor heet bewust LIVE_* en niet PG*: die variabelen
# zou pg_restore overnemen, en dan herstelt hij in de echte database.
set -euo pipefail
unset PGHOST PGHOSTADDR PGPORT PGUSER PGPASSWORD PGDATABASE PGSERVICE

ROOT="${CHECK_ROOT:-}"
TEST=".mount-check-$$-$RANDOM"
WACHT="${CHECK_WAIT:-5}"

ok()   { echo "OK    $*"; }
fout() { echo "FOUT  $*"; exit 1; }

lijst() { # naam en grootte van elk bestand; .partial is een dump in wording
  (cd "$1" && find . -type f ! -name '*.partial' ! -path './.mount-check-*' -printf '%s %p\n' | sort)
}
inhoud() {
  (cd "$1" && find . -type f ! -path './.mount-check-*' -print0 | sort -z | xargs -0 -r sha256sum)
}

gelijk() { # $1 = lijst|inhoud, $2 = share; gebruikers kunnen net iets wijzigen, dus drie pogingen
  local a b
  for _ in 1 2 3; do
    if a=$("$1" "$ROOT/oud/$2") && b=$("$1" "$ROOT/nieuw/$2") && [[ "$a" == "$b" ]]; then
      ok "$2: $(grep -c . <<<"$a" || true) bestanden, $1 gelijk"
      return 0
    fi
    sleep "$WACHT"
  done
  fout "$2: $1 verschilt tussen de oude en de nieuwe mount"
}

schrijf() { # tijdelijke naam en dan hernoemen, zoals pg-backup.sh
  printf '%s' "$2" > "$1.partial" && mv -f "$1.partial" "$1"
}

overdracht() { # $1 schrijft, $2 leest, vervangt en verwijdert
  local share="$3" a="$ROOT/$1/$3/$TEST" b="$ROOT/$2/$3/$TEST"
  mkdir "$a"
  schrijf "$a/f" een
  [[ "$(cat "$b/f")" == een ]]        || fout "$share: $2 leest niet wat $1 schreef"
  schrijf "$b/f" twee
  printf '+' >> "$b/f"
  [[ "$(cat "$b/f")" == twee+ ]]      || fout "$share: $2 kan een bestand van $1 niet wijzigen"
  rm -rf "$b"
  [[ ! -e "$b" ]]                     || fout "$share: $2 kan bestanden van $1 niet verwijderen"
  ok "$share: $2 leest, wijzigt en verwijdert wat $1 schreef"
}

opruimen() {
  for m in oud nieuw; do for s in uploads pgbackup; do rm -rf "$ROOT/$m/$s/${TEST:?}" 2>/dev/null || true; done; done
}

bestanden() {
  trap opruimen EXIT
  gelijk lijst uploads
  gelijk inhoud uploads
  gelijk lijst pgbackup
  for share in uploads pgbackup; do
    overdracht oud nieuw "$share"
    sleep "$WACHT"   # de mapcache van de andere mount laten verlopen
    overdracht nieuw oud "$share"
  done
}

tel() { # rijen per tabel; argumenten = hoe psql verbindt
  local t
  psql -X -At "$@" -c "select quote_ident(tablename) from pg_tables where schemaname = 'public' order by 1" |
    while read -r t; do
      echo "$t $(psql -X -At "$@" -c "select count(*) from public.$t" </dev/null)"
    done
}

vergelijk() { # $1 = echte tellingen, $2 = hersteld
  local t n m
  [[ -n "$1" ]] || fout "geen tabellen gevonden in de echte database"
  while read -r t n; do
    m=$(awk -v t="$t" '$1 == t { print $2 }' <<<"$2")
    echo "      $t: echt $n, hersteld ${m:-ontbreekt}"
    [[ -n "$m" ]]                 || fout "tabel $t ontbreekt na het proefherstel"
    [[ "$n" =~ ^[0-9]+$ && "$m" =~ ^[0-9]+$ ]] || fout "tabel $t is niet te tellen"
    [[ "$n" -eq 0 || "$m" -gt 0 ]] || fout "tabel $t is leeg na het proefherstel"
  done <<<"$1"
}

proefherstel() {
  local dir="$ROOT/nieuw/pgbackup" pid echt hersteld
  gosu postgres find "$dir" -maxdepth 1 -name '*.dump' | grep -q . || fout "gebruiker postgres ziet geen dumps op de nieuwe mount"

  printf '%s' "$PG_RESTORE_SCRIPT" > /docker-entrypoint-initdb.d/zz-restore.sh
  PG_BACKUP_DIR="$dir" PGDATA=/var/lib/postgresql/proef/pgdata POSTGRES_PASSWORD=proef \
    POSTGRES_USER="$LIVE_USER" POSTGRES_DB="$LIVE_DB" \
    docker-entrypoint.sh postgres -c listen_addresses=127.0.0.1 > /tmp/proef.log 2>&1 &
  pid=$!
  # Tijdens initdb luistert Postgres alleen op de socket; TCP betekent klaar.
  for _ in $(seq 1 240); do
    pg_isready -q -h 127.0.0.1 -U "$LIVE_USER" -d "$LIVE_DB" && break
    kill -0 "$pid" 2>/dev/null || { tail -n 30 /tmp/proef.log; fout "de tijdelijke Postgres is gestopt"; }
    sleep 5
  done
  pg_isready -q -h 127.0.0.1 -U "$LIVE_USER" -d "$LIVE_DB" || { tail -n 30 /tmp/proef.log; fout "de tijdelijke Postgres komt niet op"; }
  grep -F '[pg-restore]' /tmp/proef.log || true
  grep -qF '[pg-restore] klaar' /tmp/proef.log || fout "er is geen dump teruggezet"

  hersteld=$(tel -h 127.0.0.1 -U "$LIVE_USER" -d "$LIVE_DB")
  echt=$(PGPASSWORD="$LIVE_PASSWORD" tel -h "$LIVE_HOST" -p "$LIVE_PORT" -U "$LIVE_USER" -d "$LIVE_DB")
  vergelijk "$echt" "$hersteld"
  ok "proefherstel van de nieuwste dump geslaagd"
  kill "$pid"; wait "$pid" || true
}

# Alleen uitvoeren, niet als een test dit bestand source't.
if [[ -z "${CHECK_SOURCE_ONLY:-}" ]]; then
  for m in oud nieuw; do
    for s in uploads pgbackup; do
      grep -q " $ROOT/$m/$s " /proc/mounts || fout "/$m/$s is geen mount"
    done
  done
  bestanden
  proefherstel
  echo "CONTROLE GESLAAGD"
fi
