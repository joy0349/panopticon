# shellcheck shell=bash
# Source this from a root wrapper:   . /usr/local/lib/panopticon/secrets.sh
#
# panopticon_secrets_run FOLDER [--optional] -- COMMAND [ARGS...]
#   Runs COMMAND with the secrets of FOLDER (for example "ticktick", "jellyfin", "immich") in its environment.
#   The command never sees the secret store's own login. With --optional a missing folder is not an error: the
#   command runs without those secrets (the importer then records that it is waiting).
#
# Where the secrets come from is SECRETS_BACKEND (environment, or a line in /etc/panopticon/site.env):
#   env        (default) a file per folder: /etc/panopticon/secrets.d/FOLDER.env, root:root 600,
#              plain KEY=value lines, no export, `#` comments allowed.
#   infisical  the Infisical folder /FOLDER in env "prod"; the login is in /etc/panopticon/identity.env
#              (INFISICAL_DOMAIN, INFISICAL_PROJECT_ID, INFISICAL_UNIVERSAL_AUTH_CLIENT_ID/_SECRET).

_pn_site() { sed -n "s/^$1=//p" /etc/panopticon/site.env 2>/dev/null | tail -n 1; }

panopticon_secrets_backend() {
  local b=${SECRETS_BACKEND:-$(_pn_site SECRETS_BACKEND)}
  b=${b//[\"\']/}
  case "${b:-env}" in env | infisical) echo "${b:-env}" ;; *) echo "unknown SECRETS_BACKEND '$b' (env or infisical)" >&2; return 1 ;; esac
}

panopticon_secrets_run() {
  local folder=$1 optional=0 backend line key val
  shift
  if [ "${1:-}" = --optional ]; then optional=1; shift; fi
  [ "${1:-}" = -- ] && shift
  [ "$#" -gt 0 ] || { echo "panopticon_secrets_run: no command" >&2; return 2; }
  case "$folder" in '' | *[!a-z0-9_-]*) echo "bad secrets folder '$folder'" >&2; return 2 ;; esac
  backend=$(panopticon_secrets_backend) || return 1

  if [ "$backend" = env ]; then
    local file=/etc/panopticon/secrets.d/$folder.env
    if [ -r "$file" ]; then
      while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in '' | '#'*) continue ;; esac
        key=${line%%=*}; val=${line#*=}
        case "$key" in '' | *[!A-Za-z0-9_]*) echo "$file: skipped a line that is not KEY=value" >&2; continue ;; esac
        case "$val" in \"*\" | \'*\') val=${val:1:${#val}-2} ;; esac
        export "$key=$val"
      done < "$file"
    elif [ "$optional" = 0 ]; then
      echo "no secrets file $file (SECRETS_BACKEND=env)" >&2
      return 1
    fi
    exec "$@"
  fi

  # infisical
  set -a; . /etc/panopticon/identity.env; set +a
  INFISICAL_TOKEN=$(/usr/local/bin/infisical login --method=universal-auth --domain="$INFISICAL_DOMAIN" --silent --plain)
  export INFISICAL_TOKEN
  local inner='unset INFISICAL_TOKEN INFISICAL_UNIVERSAL_AUTH_CLIENT_ID INFISICAL_UNIVERSAL_AUTH_CLIENT_SECRET; exec "$@"'
  local run=(/usr/local/bin/infisical run --silent --domain="$INFISICAL_DOMAIN" --projectId="$INFISICAL_PROJECT_ID" --env=prod --path="/$folder")
  # until the folder exists Infisical refuses the path
  if "${run[@]}" -- true >/dev/null 2>&1; then
    exec "${run[@]}" -- bash -c "$inner" _ "$@"
  elif [ "$optional" = 1 ]; then
    exec bash -c "$inner" _ "$@"
  fi
  echo "Infisical folder /$folder is not readable" >&2
  return 1
}
