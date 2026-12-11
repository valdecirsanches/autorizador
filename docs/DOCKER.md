# API e painel em Docker

A API (.NET 9) e o painel (Next.js) rodam cada um no seu container. O **MySQL
continua no servidor**, fora do Docker. As portas são as mesmas de antes (API
5240, painel 5241), então o cloudflared, o paes e o Facil não mudam nada.

Por que Docker: a imagem é montada sempre com o .NET 9 e o Node 22, sem
depender do SDK instalado no servidor. As migrations rodam antes da troca, e
se a versão nova não responder o deploy volta sozinho para a anterior.

## Arquivos

| Arquivo | O que é |
|---|---|
| `backend/Dockerfile` | imagem da API |
| `Dockerfile` (raiz) | imagem do painel |
| `deploy/docker/compose.yml` | os dois serviços, rede do host, logs com limite |
| `deploy/docker/preparar.py` | lê a configuração dos serviços systemd e gera a configuração deste servidor |
| `deploy/docker/.env` e `compose.override.yml` | gerados pelo `preparar.py`, **fora do git** |
| `deploy/atualizar.sh` | o mesmo de sempre; entra no modo Docker sozinho |

Os segredos (`MYSQL_CONNECTION_STRING`, `NFE_CERT_MASTER_KEY`, `NFE_API_TOKEN`,
senhas do painel) **não entram na imagem nem são copiados**: os mesmos
arquivos que o systemd usa hoje (`backend/.env.local`, `.env.local` do painel
ou o `EnvironmentFile`) são montados somente-leitura nos containers.

As pastas de dados (XMLs, pastas configuradas por empresa, dados do painel)
são montadas **no mesmo caminho** dentro e fora do container. O container roda
com o usuário do servidor, então os XMLs continuam com o dono de sempre.

## Migrar um servidor (systemd → Docker)

1. **Docker instalado.** No server-5060 já está. No ubuntu-dev, se faltar:
   ```bash
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker $USER    # saia e entre de novo no ssh
   ```

2. **Código atualizado** e configuração gerada:
   ```bash
   cd ~/apps/autorizador
   git pull
   sudo python3 deploy/docker/preparar.py
   ```
   O `sudo` é só para ler os arquivos dos serviços; os arquivos gerados ficam
   com o seu usuário. Confira o resumo: segredos, pasta dos XMLs, pastas das
   empresas (lidas do banco, ex.: `/home/sanches/levpao/NFe`) e dados do
   painel. Se faltar alguma pasta, rode de novo com `--pasta /caminho`.
   Se o cliente `mysql` não estiver instalado, as pastas das empresas não são
   lidas: passe-as com `--pasta`.

3. **Troca:**
   ```bash
   deploy/atualizar.sh --forcar
   ```
   Ele monta as duas imagens (a primeira vez demora alguns minutos), roda as
   migrations, **desliga** os serviços `nfe-api` e `nfe-app` (sem remover) e
   sobe os containers. A API fica fora do ar só os segundos da troca.

4. **Conferir:**
   ```bash
   curl -s http://127.0.0.1:5240/health
   cd deploy/docker && docker compose ps
   ```

## Dia a dia

```bash
deploy/atualizar.sh              # igual a antes
cd ~/apps/autorizador/deploy/docker
docker compose ps                # estado
docker compose logs -f api       # logs da API (no lugar do journalctl -u nfe-api)
docker compose logs -f painel
docker compose restart api
```

Cada deploy gera imagens com a tag do commit (`autorizador-api:5f0890721a54`)
e guarda as 3 anteriores. Se a API ou o painel novo não responder, o
`atualizar.sh` volta sozinho para a imagem anterior.

Mudou a pasta dos XMLs, a porta, o arquivo de segredos ou a pasta de uma
empresa? Rode `sudo python3 deploy/docker/preparar.py` de novo e depois
`deploy/atualizar.sh --forcar`.

## Voltar para o systemd

```bash
cd ~/apps/autorizador/deploy/docker
docker compose down
sudo systemctl enable --now nfe-api nfe-app
mv .env .env.desligado            # o atualizar.sh volta ao modo systemd
```

O build do systemd precisa estar em dia: `deploy/atualizar.sh --systemd --forcar`.
