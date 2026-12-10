#!/usr/bin/env bash
# Migration 0001: the host's old "life" names become "panopticon" names. Run as root on the Panopticon host,
# from the repository copy at /opt/panopticon/src, BEFORE panopticon-deploy.
#   0001-rename-life.sh            dry run (default): prints what it would do, changes nothing
#   0001-rename-life.sh --apply    does it. Additive: the old files, units and scripts stay (disabled) until --finish
#   0001-rename-life.sh --rollback puts the old timers and /opt/life back (works until --finish has run)
#   0001-rename-life.sh --finish   moves the old names to /root/life-retired-<time>/ (nothing is deleted)
# Idempotent. What it does not touch: the Immich database role life_ro (the site setting IMMICH_DB_USER keeps
# using it; rename it later with pipeline/scripts/immich-panopticon-ro.sql if you want to) and the encrypted storage itself.
set -euo pipefail
mode=${1:---dry-run}
case "$mode" in --dry-run|--apply|--rollback|--finish) ;; *) echo "usage: $0 [--dry-run|--apply|--rollback|--finish]" >&2; exit 2;; esac
R=${MIG_ROOT:-}                              # test hook: a fake filesystem root
SYSTEMCTL=${MIG_SYSTEMCTL:-systemctl}        # test hook
SRC=${MIG_SRC:-/opt/panopticon/src}
TS=$(date -u +%Y%m%dT%H%M%SZ)
[ -n "$R" ] || [ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 2; }
[ -d "$SRC/pipeline/scripts" ] || { echo "no repository copy at $SRC" >&2; exit 2; }

say() { printf '  %s\n' "$*"; }
run() { if [ "$mode" = --dry-run ]; then printf '  would: %s\n' "$*"; else printf '  do: %s\n' "$*"; "$@"; fi; }
sc() { run "$SYSTEMCTL" "$@"; }

OLD_TIMERS=(life-nightly.timer life-mail-refresh.timer)
NEW_TIMERS=(panopticon-nightly.timer panopticon-mail-refresh.timer)
SCRIPTS=(backup dbt identity mail-refresh mail-sync nightly review-transfers set-identity simplefin uncategorized)
UNITS=(nightly.service nightly.timer mail-refresh.service mail-refresh.timer timelinize.service)
SBIN=$R/usr/local/sbin
UNITDIR=$R/etc/systemd/system

busy() { [ -n "$R" ] && return 1; "$SYSTEMCTL" is-active --quiet "$1"; }

backup() {
  local out="$R/root/life-migration-backup-$TS.tgz" files=()
  for p in etc/panopticon etc/life opt/life/etc opt/life/analytics opt/life/collectors var/lib/life srv/personal-data/.life-mounted; do [ -e "$R/$p" ] && files+=("$p"); done
  for f in "$SBIN"/life-* "$UNITDIR"/life-*; do [ -e "$f" ] && files+=("${f#"$R"/}"); done
  say "backup of ${#files[@]} paths -> $out"
  if [ "$mode" != --dry-run ]; then mkdir -p "$R/root"; tar czf "$out" -C "${R:-/}" "${files[@]}"; chmod 600 "$out"; fi
}

apply() {
  echo "== preflight"
  [ -f "$R/srv/personal-data/.life-mounted" ] || [ -f "$R/srv/personal-data/.panopticon-mounted" ] || { echo "the encrypted storage does not look mounted; stopping" >&2; exit 1; }
  for u in life-nightly.service life-mail-refresh.service; do busy "$u" && { echo "$u is running; try again when it has finished" >&2; exit 1; }; done
  backup
  echo "== 1. storage marker (the units now test .panopticon-mounted)"
  [ -f "$R/srv/personal-data/.panopticon-mounted" ] || run touch "$R/srv/personal-data/.panopticon-mounted"
  echo "== 2. stop the old timers"
  for t in "${OLD_TIMERS[@]}"; do sc stop "$t" || true; sc disable "$t" || true; done
  echo "== 3. identity login moves under /etc/panopticon"
  if [ -f "$R/etc/life/identity.env" ] && [ ! -f "$R/etc/panopticon/identity.env" ]; then
    run install -d -m 750 "$R/etc/panopticon"
    run install -m 600 "$R/etc/life/identity.env" "$R/etc/panopticon/identity.env"
  else say "nothing to do"; fi
  echo "== 4. gold database file"
  if [ -f "$R/srv/local/gold/life.duckdb" ] && [ ! -f "$R/srv/local/gold/panopticon.duckdb" ]; then
    run cp -a "$R/srv/local/gold/life.duckdb" "$R/srv/local/gold/panopticon.duckdb"
  else say "nothing to do"; fi
  echo "== 5. last-run status file"
  if [ -f "$R/var/lib/life/last-run.txt" ] && [ ! -f "$R/var/lib/panopticon/last-run.txt" ]; then
    run install -d -m 755 "$R/var/lib/panopticon"
    run install -m 644 "$R/var/lib/life/last-run.txt" "$R/var/lib/panopticon/last-run.txt"
  else say "nothing to do"; fi
  echo "== 6. /opt/life becomes /opt/panopticon-pipeline (old path kept as a symlink: the venv's shebangs use it)"
  if [ -d "$R/opt/life" ] && [ ! -L "$R/opt/life" ]; then
    [ ! -e "$R/opt/panopticon-pipeline" ] || { echo "/opt/panopticon-pipeline already exists next to a real /opt/life; resolve by hand" >&2; exit 1; }
    run mv "$R/opt/life" "$R/opt/panopticon-pipeline"
    run ln -s /opt/panopticon-pipeline "$R/opt/life"
  else say "nothing to do"; fi
  echo "== 7. dbt project, profile and collectors from the repository (no deletions)"
  if [ -d "$R/opt/panopticon-pipeline" ]; then
    # the live profiles.yml holds this site's connection details: never overwritten, only its profile name follows the project's
    if [ -d "$SRC/pipeline/analytics" ]; then
      run bash -c "tar -C '$SRC/pipeline/analytics' --exclude=profiles.yml -cf - . | tar -C '$R/opt/panopticon-pipeline/analytics' -xf -"
      [ ! -f "$R/opt/panopticon-pipeline/analytics/profiles.yml" ] || ! grep -q '^life:' "$R/opt/panopticon-pipeline/analytics/profiles.yml" \
        || run sed -i 's/^life:/panopticon:/' "$R/opt/panopticon-pipeline/analytics/profiles.yml"
    fi
    [ ! -d "$SRC/pipeline/collectors" ] || run cp -a "$SRC/pipeline/collectors/." "$R/opt/panopticon-pipeline/collectors/"
  fi
  echo "== 8. site.env: keep using the existing Immich role, and follow the new file names"
  se="$R/etc/panopticon/site.env"
  if [ -f "$se" ]; then
    grep -q '^IMMICH_DB_USER=' "$se" || run bash -c "printf 'IMMICH_DB_USER=life_ro\n' >> '$se'"
    # the old mail script carried the relay host in its own config; the new one reads it from here
    if ! grep -q '^MAIL_RELAY_HOST=' "$se"; then
      h=$(sed -n 's/.*TCP4:\([^: ]*\):1143.*/\1/p' "$R/opt/life/etc/mbsyncrc" 2>/dev/null | head -n 1 || true)
      case "$h" in ''|*'$'*) say "MAIL_RELAY_HOST not found in the old mbsyncrc: set it in site.env";; *) run bash -c "printf 'MAIL_RELAY_HOST=%s\n' '$h' >> '$se'";; esac
    fi
    grep -q '^GOLD_DB=.*life\.duckdb' "$se" && run sed -i 's#/life\.duckdb#/panopticon.duckdb#' "$se"
    grep -q '^LAST_RUN_FILE=.*/var/lib/life/' "$se" && run sed -i 's#/var/lib/life/#/var/lib/panopticon/#' "$se"
  else say "no site.env: skipped"; fi
  echo "== 9. new scripts and units (the old ones stay, disabled)"
  for s in "${SCRIPTS[@]}"; do run install -m 750 "$SRC/pipeline/scripts/panopticon-$s" "$SBIN/panopticon-$s"; done
  for u in "${UNITS[@]}"; do run install -m 644 "$SRC/pipeline/scripts/panopticon-$u" "$UNITDIR/panopticon-$u"; done
  sc daemon-reload
  echo "== 10. timelinize keeps running; only its unit name changes"
  if [ -f "$UNITDIR/life-timelinize.service" ]; then
    sc stop life-timelinize.service || true; sc disable life-timelinize.service || true
    sc enable --now panopticon-timelinize.service
  fi
  echo "== 11. start the new timers"
  sc enable --now "${NEW_TIMERS[@]}"
  echo "== done. Check with: systemctl list-timers 'panopticon-*'; run panopticon-deploy next. Undo: $0 --rollback"
}

rollback() {
  echo "== rollback"
  for t in "${NEW_TIMERS[@]}"; do sc stop "$t" || true; sc disable "$t" || true; done
  sc stop panopticon-timelinize.service || true; sc disable panopticon-timelinize.service || true
  if [ -L "$R/opt/life" ] && [ -d "$R/opt/panopticon-pipeline" ]; then
    run rm "$R/opt/life"
    run mv "$R/opt/panopticon-pipeline" "$R/opt/life"
  fi
  [ -f "$UNITDIR/life-timelinize.service" ] && sc enable --now life-timelinize.service
  for t in "${OLD_TIMERS[@]}"; do [ -f "$UNITDIR/$t" ] && sc enable --now "$t"; done
  say "site.env keeps IMMICH_DB_USER=life_ro (harmless). The backup tgz in /root has the original files."
}

finish() {
  local dest="$R/root/life-retired-$TS"
  echo "== finish: old names move to $dest (nothing is deleted)"
  run mkdir -p "$dest"
  [ -L "$R/opt/life" ] && run mv "$R/opt/life" "$dest/opt-life-symlink"
  for f in "$SBIN"/life-* "$UNITDIR"/life-* "$R/etc/life" "$R/var/lib/life" "$R/srv/personal-data/.life-mounted"; do
    [ -e "$f" ] || continue
    name=${f#"$R"}; name=${name//\//_}   # unique: /etc/life and /var/lib/life must not collide
    run mv "$f" "$dest/$name"
  done
  [ ! -f "$R/srv/local/gold/life.duckdb" ] || run mv "$R/srv/local/gold/life.duckdb" "$dest/_srv_local_gold_life.duckdb"
  sc daemon-reload
}

case "$mode" in
  --dry-run|--apply) apply;;
  --rollback) [ "$mode" = --dry-run ] || rollback;;
  --finish) finish;;
esac
