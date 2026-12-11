#!/usr/bin/env bash
# Atualiza API e painel a partir do GitHub, em ordem e parando no primeiro erro.
#
#   ~/apps/autorizador/deploy/atualizar.sh            # atualiza o que mudou
#   ~/apps/autorizador/deploy/atualizar.sh --forcar   # recompila e reinicia tudo mesmo sem mudancas
#   ~/apps/autorizador/deploy/atualizar.sh --so-api   # so a API
#   ~/apps/autorizador/deploy/atualizar.sh --so-painel
#   ~/apps/autorizador/deploy/atualizar.sh --systemd  # ignora o Docker (modo antigo)
#
# Modo Docker: ligado sozinho quando existe deploy/docker/.env (criado pelo
# python3 deploy/docker/preparar.py). Monta as imagens, roda as migrations e so
# entao troca o container; se a versao nova nao responder, volta a anterior.
# Na primeira vez, desliga os servicos systemd (nfe-api/nfe-app) na troca.
#
# Seguranca: a API so e reiniciada DEPOIS de compilar sem erro (se o build
# falhar, a versao no ar continua rodando). O mesmo vale para o painel.
# Variaveis opcionais: API_URL (padrao http://127.0.0.1:5240),
# PAINEL_URL (padrao http://127.0.0.1:5241), SERVICO_API (nfe-api),
# SERVICO_PAINEL (nfe-app).
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_URL="${API_URL:-http://127.0.0.1:5240}"
PAINEL_URL="${PAINEL_URL:-http://127.0.0.1:5241}"
PAINEL_URL_FIXA="${PAINEL_URL_FIXA:-}"
SERVICO_API="${SERVICO_API:-nfe-api}"
SERVICO_PAINEL="${SERVICO_PAINEL:-nfe-app}"

FORCAR=0; FAZ_API=1; FAZ_PAINEL=1; MODO=""
for a in "$@"; do
  case "$a" in
    --forcar) FORCAR=1 ;;
    --so-api) FAZ_PAINEL=0 ;;
    --so-painel) FAZ_API=0 ;;
    --systemd) MODO=systemd ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "Opcao desconhecida: $a (use --help)"; exit 2 ;;
  esac
done

verde() { printf '\033[32m%s\033[0m\n' "$*"; }
amarelo() { printf '\033[33m%s\033[0m\n' "$*"; }
falha() { printf '\033[31mERRO: %s\033[0m\n' "$*" >&2; exit 1; }
passo() { printf '\n\033[1m== %s\033[0m\n' "$*"; }

DOCKER_DIR="$RAIZ/deploy/docker"
if [ -z "$MODO" ]; then
  if [ -f "$DOCKER_DIR/.env" ]; then MODO=docker; else MODO=systemd; fi
fi
if [ "$MODO" = docker ]; then
  command -v docker >/dev/null 2>&1 || falha "modo Docker, mas o docker nao esta instalado."
  # Porta do painel definida no preparar.py.
  PORTA_DOCKER="$(sed -n 's/^PAINEL_PORTA=//p' "$DOCKER_DIR/.env" | head -1)"
  [ -n "$PORTA_DOCKER" ] && PAINEL_URL="${PAINEL_URL_FIXA:-http://127.0.0.1:$PORTA_DOCKER}"
fi

# node/npx do nvm, quando o shell nao carregou (ex.: rodando via ssh/cron)
if ! command -v npx >/dev/null 2>&1 && [ -s "$HOME/.nvm/nvm.sh" ]; then
  # shellcheck disable=SC1091
  . "$HOME/.nvm/nvm.sh" >/dev/null
fi

cd "$RAIZ"

# Pede a senha do sudo uma vez, no inicio (nao no meio do deploy).
sudo -v || falha "sem permissao de sudo para reiniciar os servicos."
[ "$MODO" = docker ] && echo "  Modo: Docker (deploy/docker)." || echo "  Modo: systemd."

passo "1/5 Baixando do GitHub"
ANTES="$(git rev-parse HEAD)"
git pull --ff-only || falha "git pull falhou (alteracoes locais? rode 'git status')."
DEPOIS="$(git rev-parse HEAD)"
if [ "$ANTES" = "$DEPOIS" ]; then
  echo "  Codigo ja estava atualizado ($(git log -1 --format='%h %s'))."
else
  git log --format='  %h %s' "$ANTES..$DEPOIS"
fi

# Ultimo commit implantado COM SUCESSO (API e painel separados). Comparar com
# ele, e nao com o pull, faz um deploy que falhou no meio ser refeito na
# proxima execucao.
MARCA_API="$RAIZ/.git/deploy-ok-api"
MARCA_PAINEL="$RAIZ/.git/deploy-ok-painel"
BASE_API="$(cat "$MARCA_API" 2>/dev/null || true)"
BASE_PAINEL="$(cat "$MARCA_PAINEL" 2>/dev/null || true)"

# mudou BASE caminhos...: houve mudanca desde BASE (sem BASE ou --forcar = sim)
mudou() {
  local base="$1"; shift
  [ "$FORCAR" -eq 1 ] && return 0
  [ -z "$base" ] && return 0
  git cat-file -e "$base^{commit}" 2>/dev/null || return 0
  ! git diff --quiet "$base" "$DEPOIS" -- "$@"
}

PRECISA_API=0; PRECISA_PAINEL=0
[ "$FAZ_API" -eq 1 ] && mudou "$BASE_API" backend && PRECISA_API=1
[ "$FAZ_PAINEL" -eq 1 ] && mudou "$BASE_PAINEL" . ':(exclude)backend' ':(exclude)docs' && PRECISA_PAINEL=1

# ---------------------------------------------------------------- Docker
if [ "$MODO" = docker ]; then
  # docker sem sudo quando o usuario esta no grupo docker.
  if docker info >/dev/null 2>&1; then SUDO_DOCKER=(); else SUDO_DOCKER=(sudo); fi
  dk() { "${SUDO_DOCKER[@]}" docker "$@"; }
  TAG_NOVA="$(git rev-parse --short=12 "$DEPOIS")"
  curta() { [ -n "$1" ] && git rev-parse --short=12 "$1" 2>/dev/null || true; }
  TAG_API="$(curta "$BASE_API")"
  TAG_PAINEL="$(curta "$BASE_PAINEL")"
  # compose com as tags em uso (o .env e o compose.override.yml desta pasta
  # sao lidos automaticamente).
  dc() {
    (cd "$DOCKER_DIR" && "${SUDO_DOCKER[@]}" env TAG_API="${TAG_API:-latest}" \
      TAG_PAINEL="${TAG_PAINEL:-latest}" docker compose "$@")
  }
  imagem_existe() { [ -n "$2" ] && dk image inspect "$1:$2" >/dev/null 2>&1; }
  rodando() { [ -n "$(dc ps -q --status running "$1" 2>/dev/null)" ]; }
  [ -f "$DOCKER_DIR/compose.override.yml" ] || falha "falta deploy/docker/compose.override.yml: rode python3 deploy/docker/preparar.py"

  # Sem a imagem do ultimo deploy ou sem o container no ar (ex.: primeira vez
  # em Docker), precisa montar mesmo sem mudanca no codigo.
  if [ "$FAZ_API" -eq 1 ] && { ! imagem_existe autorizador-api "$TAG_API" || ! rodando api; }; then PRECISA_API=1; fi
  if [ "$FAZ_PAINEL" -eq 1 ] && { ! imagem_existe autorizador-painel "$TAG_PAINEL" || ! rodando painel; }; then PRECISA_PAINEL=1; fi

  # Primeira troca: o servico systemd ainda ocupa a porta. Desliga (sem
  # remover) para o container assumir; voltar: systemctl enable --now <servico>.
  desligar_systemd() {
    command -v systemctl >/dev/null 2>&1 || return 0
    if systemctl is-active --quiet "$1" || systemctl is-enabled --quiet "$1" 2>/dev/null; then
      amarelo "  Desligando o servico systemd $1 (o container assume a porta)."
      sudo systemctl disable --now "$1"
    fi
  }

  limpar_imagens() {  # mantem a atual e as 3 anteriores
    { dk image ls "$1" --format '{{.Tag}}' | grep -vx -e "$2" -e '<none>' | tail -n +4 |
      while read -r t; do dk rmi "$1:$t" >/dev/null 2>&1 || true; done; } || true
  }
fi
if [ "$PRECISA_API" -eq 0 ] && [ "$PRECISA_PAINEL" -eq 0 ]; then
  amarelo "API e painel ja estao no ar nesta versao. Nada a fazer (use --forcar para refazer)."
  exit 0
fi

# ---------------------------------------------------------------- API
if [ "$PRECISA_API" -eq 1 ] && [ "$MODO" = docker ]; then
  VERSAO="$(sed -n 's:.*<Version>\(.*\)</Version>.*:\1:p' backend/src/NFe.Api/NFe.Api.csproj | head -1)"
  passo "2/5 Montando a imagem da API ${VERSAO} (${TAG_NOVA})"
  dk build -t "autorizador-api:$TAG_NOVA" --build-arg COMMIT="$DEPOIS" backend \
    || falha "build da imagem da API falhou; a versao no ar NAO foi alterada."

  passo "3/5 Migrations e troca da API"
  TAG_ANTIGA="$TAG_API"; TAG_API="$TAG_NOVA"
  for etapa in --migrate-database --ensure-json-recebido-schema --ensure-api-request-audit-schema; do
    dc run --rm --no-deps api "$etapa" \
      || falha "migration ($etapa) falhou; a versao no ar NAO foi alterada."
  done
  desligar_systemd "$SERVICO_API"
  dc up -d --no-deps api
  SAUDE=""
  for _ in $(seq 1 30); do
    SAUDE="$(curl -s -m 3 "$API_URL/health" || true)"
    case "$SAUDE" in *"\"commit\":\"${DEPOIS:0:7}\""*) break ;; esac
    sleep 2
  done
  echo "  ${SAUDE:-sem resposta}"
  case "$SAUDE" in
    *"\"commit\":\"${DEPOIS:0:7}\""*)
      verde "  API no ar na versao $VERSAO (${DEPOIS:0:7})."
      echo "$DEPOIS" > "$MARCA_API"
      limpar_imagens autorizador-api "$TAG_NOVA" ;;
    *)
      dc logs --tail 40 api || true
      if imagem_existe autorizador-api "$TAG_ANTIGA"; then
        TAG_API="$TAG_ANTIGA"; dc up -d --no-deps api
        falha "a API nova nao respondeu; voltei a anterior ($TAG_ANTIGA). Logs acima."
      fi
      falha "a API nova nao respondeu em $API_URL/health. Logs acima. Para voltar ao systemd: sudo systemctl enable --now $SERVICO_API (depois de: cd deploy/docker && docker compose stop api)" ;;
  esac
elif [ "$PRECISA_API" -eq 1 ]; then
  VERSAO="$(sed -n 's:.*<Version>\(.*\)</Version>.*:\1:p' backend/src/NFe.Api/NFe.Api.csproj | head -1)"
  passo "2/5 Compilando a API ${VERSAO}"
  (cd backend && dotnet build -c Release -nologo -v q) || falha "build da API falhou; a versao no ar NAO foi alterada."

  passo "3/5 Reiniciando a API (${SERVICO_API})"
  sudo systemctl restart "$SERVICO_API"
  SAUDE=""
  for _ in $(seq 1 30); do
    SAUDE="$(curl -s -m 3 "$API_URL/health" || true)"
    [ -n "$SAUDE" ] && break
    sleep 2
  done
  [ -n "$SAUDE" ] || falha "a API nao respondeu em $API_URL/health. Veja: journalctl -u $SERVICO_API -n 50"
  echo "  $SAUDE"
  case "$SAUDE" in
    *"\"versao\":\"$VERSAO\""*) verde "  API no ar na versao $VERSAO."; echo "$DEPOIS" > "$MARCA_API" ;;
    *) falha "a API respondeu, mas nao na versao $VERSAO. Confira o ExecStart do servico." ;;
  esac
else
  passo "2-3/5 API sem mudancas: nao recompilada"
fi

# ---------------------------------------------------------------- Painel
if [ "$PRECISA_PAINEL" -eq 1 ] && [ "$MODO" = docker ]; then
  # Mesma regra do next.config.mjs: MAIOR.MENOR do package.json + n. de commits.
  MM="$(sed -n 's/^  "version": "\([0-9]*\.[0-9]*\).*/\1/p' package.json | head -1)"
  VERSAO_PAINEL="${MM:-0.0}.$(git rev-list --count "$DEPOIS")"
  passo "4/5 Montando a imagem do painel ${VERSAO_PAINEL} (${TAG_NOVA})"
  dk build -t "autorizador-painel:$TAG_NOVA" --build-arg APP_VERSION="$VERSAO_PAINEL" \
    --build-arg APP_COMMIT="$DEPOIS" . \
    || falha "build da imagem do painel falhou; a versao no ar NAO foi alterada."

  passo "5/5 Trocando o painel"
  TAG_ANTIGA="$TAG_PAINEL"; TAG_PAINEL="$TAG_NOVA"
  desligar_systemd "$SERVICO_PAINEL"
  dc up -d --no-deps painel
  CODIGO=""
  for _ in $(seq 1 30); do
    CODIGO="$(curl -s -o /dev/null -m 3 -w '%{http_code}' "$PAINEL_URL/login" || true)"
    [ "$CODIGO" = "200" ] && break
    sleep 2
  done
  if [ "$CODIGO" = "200" ]; then
    verde "  Painel no ar ($VERSAO_PAINEL)."
    echo "$DEPOIS" > "$MARCA_PAINEL"
    limpar_imagens autorizador-painel "$TAG_NOVA"
  else
    dc logs --tail 40 painel || true
    if imagem_existe autorizador-painel "$TAG_ANTIGA"; then
      TAG_PAINEL="$TAG_ANTIGA"; dc up -d --no-deps painel
      falha "o painel novo nao respondeu (HTTP $CODIGO); voltei o anterior ($TAG_ANTIGA)."
    fi
    falha "o painel nao respondeu em $PAINEL_URL/login (HTTP $CODIGO). Logs acima. Para voltar ao systemd: sudo systemctl enable --now $SERVICO_PAINEL (depois de: cd deploy/docker && docker compose stop painel)"
  fi
elif [ "$PRECISA_PAINEL" -eq 1 ]; then
  command -v npx >/dev/null 2>&1 || falha "npx nao encontrado (instale o Node ou carregue o nvm)."
  if mudou "$BASE_PAINEL" package.json pnpm-lock.yaml; then
    passo "4/5 Instalando dependencias do painel"
    npx --yes pnpm@9 install --frozen-lockfile
  fi
  passo "4/5 Compilando o painel"
  npx --yes pnpm@9 build || falha "build do painel falhou; a versao no ar NAO foi alterada."

  passo "5/5 Reiniciando o painel (${SERVICO_PAINEL})"
  sudo systemctl restart "$SERVICO_PAINEL"
  CODIGO=""
  for _ in $(seq 1 30); do
    CODIGO="$(curl -s -o /dev/null -m 3 -w '%{http_code}' "$PAINEL_URL/login" || true)"
    [ "$CODIGO" = "200" ] && break
    sleep 2
  done
  [ "$CODIGO" = "200" ] || falha "o painel nao respondeu em $PAINEL_URL/login (HTTP $CODIGO). Veja: journalctl -u $SERVICO_PAINEL -n 50"
  verde "  Painel no ar."
  echo "$DEPOIS" > "$MARCA_PAINEL"
else
  passo "4-5/5 Painel sem mudancas: nao recompilado"
fi

verde "
Deploy concluido: $(git log -1 --format='%h %s')"
