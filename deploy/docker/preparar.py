#!/usr/bin/env python3
"""Prepara este servidor para rodar API e painel em Docker.

Roda UMA vez por servidor (e de novo se mudar pasta, porta ou arquivo de
segredos). Le a configuracao dos servicos systemd atuais (nfe-api e nfe-app) e
gera, nesta pasta:

  .env                  usuario, portas e pastas (sem segredos)
  compose.override.yml  arquivos de segredos e pastas montados nos containers

Os segredos NAO sao copiados: os arquivos que o systemd usa hoje sao montados
somente-leitura dentro dos containers. Os dois arquivos gerados ficam fora do
git.

Uso:
  python3 deploy/docker/preparar.py
  python3 deploy/docker/preparar.py --pasta /mnt/hdbackup/API   # pasta extra
  SERVICO_API=aprovador-nfe SERVICO_PAINEL=aprovador-painel python3 ...

Nada e parado nem reiniciado aqui; a troca acontece no deploy/atualizar.sh.
"""
from __future__ import annotations

import argparse
import json
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parent.parent

# Variaveis do systemd que nao fazem sentido dentro do container.
IGNORAR_INLINE = {"PATH", "HOME", "DOTNET_ROOT", "NODE_ENV", "TZ", "PORT", "HOSTNAME"}


def avisar(msg: str) -> None:
    print(f"  ! {msg}")


def systemctl_show(servico: str, prop: str) -> str:
    if not shutil.which("systemctl"):
        return ""
    r = subprocess.run(
        ["systemctl", "show", servico, "-p", prop, "--value"],
        capture_output=True, text=True,
    )
    return r.stdout.strip() if r.returncode == 0 else ""


def unidade_existe(servico: str) -> bool:
    return systemctl_show(servico, "LoadState") == "loaded"


def ler_env(caminho: Path) -> dict[str, str]:
    """Le KEY=valor no mesmo formato aceito pela API e pelo Next."""
    valores: dict[str, str] = {}
    try:
        linhas = caminho.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        avisar(f"nao consegui ler {caminho}: {e} (rode com sudo?)")
        return valores
    for bruta in linhas:
        linha = bruta.strip()
        if not linha or linha.startswith("#"):
            continue
        if linha.startswith("export "):
            linha = linha[7:].lstrip()
        if "=" not in linha:
            continue
        k, v = linha.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        valores.setdefault(k, v)
    return valores


class Servico:
    """Configuracao efetiva de um servico systemd (ou o padrao do repo)."""

    def __init__(self, nome: str, wd_padrao: Path):
        self.nome = nome
        self.existe = unidade_existe(nome)
        wd = systemctl_show(nome, "WorkingDirectory") if self.existe else ""
        self.wd = Path(wd.lstrip("-!")) if wd and wd != "/" else wd_padrao
        self.exec_start = systemctl_show(nome, "ExecStart") if self.existe else ""
        self.user = systemctl_show(nome, "User") if self.existe else ""

        arquivos = systemctl_show(nome, "EnvironmentFiles") if self.existe else ""
        # Formato: "/etc/x.env (ignore_errors=no)", um por linha.
        self.env_files = [
            Path(l.split(" (")[0].lstrip("-")) for l in arquivos.splitlines() if l.strip()
        ]
        if len(self.env_files) > 1:
            avisar(f"{nome}: mais de um EnvironmentFile; uso so o primeiro "
                   f"({self.env_files[0]}), como o deploy-nfe-api.sh.")
        self.env_file = self.env_files[0] if self.env_files else None

        inline = systemctl_show(nome, "Environment") if self.existe else ""
        self.inline: dict[str, str] = {}
        for par in shlex.split(inline):
            if "=" in par:
                k, v = par.split("=", 1)
                if k not in IGNORAR_INLINE:
                    self.inline[k] = v

    def arg(self, *nomes: str) -> str | None:
        """Valor de um argumento do ExecStart (ex.: --urls, -p)."""
        for n in nomes:
            m = re.search(rf"(?:^|\s){re.escape(n)}(?:=|\s+)(\S+)", self.exec_start)
            if m:
                return m.group(1).rstrip(";")
        return None


def dotenv_da_api(inicio: Path) -> Path | None:
    """Mesmo criterio do DotEnv.Load da API: sobe ate 6 niveis."""
    d = inicio
    for _ in range(7):
        for nome in (".env.local", ".env"):
            if (d / nome).is_file():
                return d / nome
        if d.parent == d:
            break
        d = d.parent
    return None


def absoluto(valor: str, base: Path) -> Path:
    p = Path(valor)
    return p if p.is_absolute() else (base / p).resolve()


def pastas_das_empresas(conn: str | None) -> list[str]:
    """Pastas de XML configuradas por empresa no painel (empresa.pasta_xml_backup)."""
    if not conn:
        return []
    if not shutil.which("mysql"):
        avisar("cliente mysql nao encontrado; pastas das empresas nao lidas do banco "
               "(informe com --pasta).")
        return []
    partes = {}
    for item in conn.split(";"):
        if "=" in item:
            k, v = item.split("=", 1)
            partes[k.strip().lower().replace(" ", "")] = v.strip()
    host = partes.get("server") or partes.get("host") or "127.0.0.1"
    porta = partes.get("port", "3306")
    usuario = partes.get("userid") or partes.get("user") or partes.get("uid") or partes.get("username")
    banco = partes.get("database")
    senha = partes.get("password") or partes.get("pwd") or ""
    if not usuario or not banco:
        return []
    r = subprocess.run(
        ["mysql", "-h", host, "-P", porta, "-u", usuario, "-N", "-B", banco, "-e",
         "SELECT DISTINCT pasta_xml_backup FROM empresa "
         "WHERE pasta_xml_backup IS NOT NULL AND pasta_xml_backup <> ''"],
        capture_output=True, text=True, env={**os.environ, "MYSQL_PWD": senha},
    )
    if r.returncode != 0:
        avisar(f"nao consegui ler as pastas das empresas no banco: {r.stderr.strip()[:200]}")
        return []
    pastas = []
    for linha in r.stdout.splitlines():
        p = linha.strip()
        if "{" in p:  # modelo com {data}/{tipo}: monta a parte fixa
            p = p[: p.index("{")].rsplit("/", 1)[0]
        if p.startswith("/"):
            pastas.append(p.rstrip("/") or "/")
    return pastas


def sem_aninhadas(pastas: list[Path]) -> list[Path]:
    unicas = sorted({p for p in pastas}, key=lambda p: len(p.parts))
    final: list[Path] = []
    for p in unicas:
        if not any(p == f or f in p.parents for f in final):
            final.append(p)
    return final


def yaml_str(valor: str) -> str:
    # JSON e YAML valido; "$" vira "$$" para o compose nao interpolar.
    return json.dumps(valor.replace("$", "$$"), ensure_ascii=False)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pasta", action="append", default=[],
                    help="pasta extra a montar na API (pode repetir)")
    args = ap.parse_args()

    api = Servico(os.environ.get("SERVICO_API", "nfe-api"), RAIZ / "backend")
    painel = Servico(os.environ.get("SERVICO_PAINEL", "nfe-app"), RAIZ)

    print("== Lendo a configuracao atual")
    for s in (api, painel):
        estado = "encontrado" if s.existe else "nao existe (uso o padrao do repositorio)"
        print(f"  servico {s.nome}: {estado}; pasta de trabalho {s.wd}")

    # ---------------------------------------------------------------- usuario
    nome_usuario = api.user or painel.user or os.environ.get("SUDO_USER") or pwd.getpwuid(os.getuid()).pw_name
    try:
        info = pwd.getpwnam(nome_usuario)
    except KeyError:
        print(f"ERRO: usuario '{nome_usuario}' nao existe.", file=sys.stderr)
        return 1
    if info.pw_uid == 0:
        avisar("os containers vao rodar como root (servico sem User=). "
               "Prefira um usuario comum: SUDO_USER ou User= no servico.")

    # ---------------------------------------------------------------- API
    api_volumes: list[str] = []
    api_env: dict[str, str] = dict(api.inline)
    api_vals: dict[str, str] = {}
    api_vals.update(api.inline)
    if api.env_file:
        if not api.env_file.is_file():
            print(f"ERRO: EnvironmentFile da API nao encontrado: {api.env_file}", file=sys.stderr)
            return 1
        api_volumes.append(f"{api.env_file}:/config/servico.env:ro")
        api_env["NFE_ENV_FILE"] = "/config/servico.env"
        for k, v in ler_env(api.env_file).items():
            api_vals.setdefault(k, v)
    dotenv_api = dotenv_da_api(api.wd)
    if dotenv_api:
        api_volumes.append(f"{dotenv_api}:/app/.env.local:ro")
        for k, v in ler_env(dotenv_api).items():
            api_vals.setdefault(k, v)
    if not api.env_file and not dotenv_api:
        print(f"ERRO: nao achei os segredos da API (EnvironmentFile do servico ou "
              f".env.local a partir de {api.wd}).", file=sys.stderr)
        return 1
    for obrig in ("MYSQL_CONNECTION_STRING", "NFE_CERT_MASTER_KEY", "NFE_API_TOKEN"):
        if not api_vals.get(obrig):
            avisar(f"{obrig} nao aparece nos arquivos da API; confira antes de trocar.")

    urls = api.arg("--urls") or api_vals.get("ASPNETCORE_URLS") or "http://0.0.0.0:5240"
    api_env.pop("ASPNETCORE_URLS", None)
    xml_dir = absoluto(api_vals.get("NFE_XML_DIR") or "xmls", api.wd)
    api_env.pop("NFE_XML_DIR", None)

    pastas_api: list[Path] = [xml_dir]
    schemas = api_vals.get("NFE_SCHEMAS_DIR")
    if schemas:
        sd = absoluto(schemas, api.wd)
        if sd.is_dir():
            api_volumes.append(f"{sd}:{sd}:ro")
            api_env["NFE_SCHEMAS_DIR"] = str(sd)
    for p in pastas_das_empresas(api_vals.get("MYSQL_CONNECTION_STRING")) + args.pasta:
        pastas_api.append(Path(p))

    montadas = []
    if not xml_dir.exists():
        xml_dir.mkdir(parents=True)
        os.chown(xml_dir, info.pw_uid, info.pw_gid)
    for p in sem_aninhadas(pastas_api):
        if not p.exists():
            try:
                p.mkdir(parents=True)
                os.chown(p, info.pw_uid, info.pw_gid)
                print(f"  pasta criada: {p}")
            except OSError as e:
                avisar(f"pasta {p} nao existe e nao consegui criar ({e}); fica de fora.")
                continue
        if p != xml_dir:
            api_volumes.append(f"{p}:{p}")
        montadas.append(p)

    # ---------------------------------------------------------------- Painel
    painel_volumes: list[str] = []
    painel_env: dict[str, str] = dict(painel.inline)
    painel_vals: dict[str, str] = dict(painel.inline)
    nomes_next = [".env.production.local", ".env.local", ".env.production", ".env"]
    usados = set()
    for nome in nomes_next:
        f = painel.wd / nome
        if f.is_file():
            painel_volumes.append(f"{f}:/app/{nome}:ro")
            usados.add(nome)
            for k, v in ler_env(f).items():
                painel_vals.setdefault(k, v)
    if painel.env_file:
        if not painel.env_file.is_file():
            print(f"ERRO: EnvironmentFile do painel nao encontrado: {painel.env_file}", file=sys.stderr)
            return 1
        if ".env.production.local" in usados:
            avisar("o painel tem EnvironmentFile e tambem .env.production.local; "
                   "o EnvironmentFile fica de fora. Junte os dois antes de trocar.")
        else:
            painel_volumes.append(f"{painel.env_file}:/app/.env.production.local:ro")
            vals = ler_env(painel.env_file)
            if any("$" in v for v in vals.values()):
                avisar(f"{painel.env_file} tem '$' em algum valor: no Next isso e lido "
                       "como variavel e o valor muda. Troque cada $ por \\$ nesse arquivo.")
            painel_vals = {**painel_vals, **{k: v for k, v in vals.items() if k not in painel.inline}}
    if not painel_volumes:
        avisar(f"nenhum arquivo de configuracao do painel encontrado em {painel.wd}.")

    porta_painel = painel.arg("-p", "--port") or painel_vals.get("PORT") or "5241"
    host_painel = painel.arg("-H", "--hostname") or "0.0.0.0"
    data_dir = absoluto(painel_vals.get("PAINEL_DATA_DIR") or ".painel-data", painel.wd)
    painel_env.pop("PAINEL_DATA_DIR", None)
    if not data_dir.exists():
        data_dir.mkdir(parents=True)
        os.chown(data_dir, info.pw_uid, info.pw_gid)
    painel_volumes.append(f"{data_dir}:{data_dir}")

    # Os containers rodam com o usuario do servidor: ele precisa ler os
    # arquivos de segredos montados (ex.: /etc/x.env com dono root e 600).
    for vol in api_volumes + painel_volumes:
        origem = Path(vol.split(":")[0])
        if not vol.endswith(":ro") or not origem.is_file():
            continue
        st = origem.stat()
        legivel = (st.st_uid == info.pw_uid and st.st_mode & 0o400) or \
            (st.st_gid == info.pw_gid and st.st_mode & 0o040) or st.st_mode & 0o004
        if not legivel:
            avisar(f"{origem} nao pode ser lido por {nome_usuario}. Ajuste com: "
                   f"sudo chown {nome_usuario} {origem} && sudo chmod 600 {origem}")

    # ---------------------------------------------------------------- arquivos
    env_txt = (
        "# Gerado por deploy/docker/preparar.py. Sem segredos.\n"
        f"NFE_UID={info.pw_uid}\nNFE_GID={info.pw_gid}\n"
        f"NFE_API_URLS={urls}\nNFE_XML_DIR={xml_dir}\n"
        f"PAINEL_PORTA={porta_painel}\nPAINEL_HOST={host_painel}\n"
        f"PAINEL_DATA_DIR={data_dir}\n"
    )

    def bloco(env: dict[str, str], volumes: list[str]) -> str:
        linhas = []
        if env:
            linhas.append("    environment:")
            linhas += [f"      {k}: {yaml_str(v)}" for k, v in sorted(env.items())]
        linhas.append("    volumes:")
        linhas += [f"      - {yaml_str(v)}" for v in volumes]
        return "\n".join(linhas)

    override = (
        "# Gerado por deploy/docker/preparar.py para ESTE servidor. Fora do git.\n"
        "# Rode o preparar.py de novo em vez de editar a mao.\n"
        "services:\n"
        "  api:\n"
        f"{bloco(api_env, api_volumes + [f'{xml_dir}:{xml_dir}'])}\n"
        "  painel:\n"
        f"{bloco(painel_env, painel_volumes)}\n"
    )

    (AQUI / ".env").write_text(env_txt, encoding="utf-8")
    ov = AQUI / "compose.override.yml"
    ov.write_text(override, encoding="utf-8")
    os.chmod(ov, 0o600)
    for f in (AQUI / ".env", ov):
        try:
            os.chown(f, info.pw_uid, info.pw_gid)
        except PermissionError:
            pass

    print("\n== Resultado")
    print(f"  usuario dos containers: {nome_usuario} ({info.pw_uid}:{info.pw_gid})")
    print(f"  API:    {urls}")
    print(f"          segredos: {api.env_file or '-'} | {dotenv_api or '-'}")
    print(f"          XMLs: {xml_dir}")
    for p in montadas:
        if p != xml_dir:
            print(f"          pasta: {p}")
    print(f"  painel: {host_painel}:{porta_painel}")
    print(f"          configuracao: {', '.join(v.split(':')[0] for v in painel_volumes[:-1]) or '-'}")
    print(f"          dados: {data_dir}")
    print(f"\n  Gerados: {AQUI / '.env'} e {ov}")
    print("  Proximo passo: deploy/atualizar.sh (ele detecta o modo Docker).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
