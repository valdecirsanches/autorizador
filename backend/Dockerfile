# API NFe (.NET 9) em container.
#
# Build (feito pelo deploy/atualizar.sh no modo Docker):
#   docker build -t autorizador-api --build-arg COMMIT=$(git rev-parse HEAD) backend
#
# O .NET da imagem e sempre o 9 (o mesmo do projeto), independente do SDK
# instalado no servidor.

FROM mcr.microsoft.com/dotnet/sdk:9.0 AS build
WORKDIR /src

# Restaura primeiro so com os .csproj: o cache do Docker reaproveita esta
# camada enquanto as dependencias nao mudarem.
COPY src/NFe.Domain/NFe.Domain.csproj src/NFe.Domain/
COPY src/NFe.Sefaz/NFe.Sefaz.csproj src/NFe.Sefaz/
COPY src/NFe.Nfse/NFe.Nfse.csproj src/NFe.Nfse/
COPY src/NFe.Infrastructure/NFe.Infrastructure.csproj src/NFe.Infrastructure/
COPY src/NFe.Api/NFe.Api.csproj src/NFe.Api/
RUN dotnet restore src/NFe.Api/NFe.Api.csproj

COPY src/ src/

# COMMIT vai para a versao informada (1.2.x+<commit>), que o /health mostra.
ARG COMMIT=
RUN dotnet publish src/NFe.Api/NFe.Api.csproj -c Release -o /out --no-restore \
      -p:SourceRevisionId="${COMMIT}" \
      -p:IncludeSourceRevisionInInformationalVersion=true \
      -p:UseAppHost=false

FROM mcr.microsoft.com/dotnet/aspnet:9.0 AS final
WORKDIR /app

# Fuso de Brasilia: a data local decide a pasta AAAAMM dos XMLs.
ENV TZ=America/Sao_Paulo \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    ASPNETCORE_ENVIRONMENT=Production \
    ASPNETCORE_URLS=http://0.0.0.0:5240

COPY --from=build /out/ /app/

# O container roda com o usuario do servidor (definido no compose), para os
# XMLs gravados nas pastas montadas nao ficarem como root.
ENTRYPOINT ["dotnet", "/app/NFe.Api.dll"]
