using System.Xml.Linq;
using NFe.Domain;
using NFe.Sefaz.Endpoints;
using NFe.Sefaz.Seguranca;
using NFe.Sefaz.Soap;

namespace NFe.Sefaz.Servicos;

/// <summary>Uma inscricao estadual devolvida pelo retConsCad (grupo infCad). Habilitada = cSit 1.</summary>
public sealed record InscricaoCadastro(
    string InscricaoEstadual,
    string Documento,
    string Uf,
    bool Habilitada,
    string Nome,
    string? NomeFantasia,
    string? Regime,
    string? Cnae,
    string? InicioAtividade,
    string? DataSituacao,
    string? Logradouro,
    string? Numero,
    string? Complemento,
    string? Bairro,
    string? CodigoMunicipio,
    string? Municipio,
    string? Cep);

/// <summary>Retorno interpretado da consulta de cadastro (ConsCad 2.00).</summary>
public sealed record ConsultaCadastroResultado(
    string Uf,
    string CodigoStatus,
    string Motivo,
    IReadOnlyList<InscricaoCadastro> Inscricoes,
    long TempoRespostaMs)
{
    /// <summary>111 = uma ocorrencia, 112 = mais de uma.</summary>
    public bool Encontrado => CodigoStatus is "111" or "112";
}

/// <summary>
/// Consulta de cadastro de contribuinte do ICMS na SEFAZ (CadConsultaCadastro4,
/// ConsCad 2.00) pelo CNPJ ou CPF, usando o certificado da empresa. Nem toda UF
/// oferece o servico: o registro de endpoints recusa as que nao oferecem.
/// A consulta e sempre feita em producao (homologacao devolve dados de teste).
/// </summary>
public sealed class ConsultaCadastroClient
{
    private readonly SefazEndpointRegistry _registry;
    private readonly SefazSoapClient _soap;

    public ConsultaCadastroClient(SefazEndpointRegistry registry, SefazSoapClient soap)
    {
        _registry = registry;
        _soap = soap;
    }

    public async Task<ConsultaCadastroResultado> ConsultarAsync(
        string uf, string documento, CertificadoSefaz certificado, CancellationToken ct = default)
    {
        var endpoint = _registry.Resolver(uf, TipoAmbiente.Producao, ServicoSefaz.ConsultaCadastro);
        var xml = MontarConsulta(endpoint.Uf, documento);
        var resposta = await _soap.EnviarAsync(endpoint, xml, certificado, ct);
        return Interpretar(endpoint.Uf, resposta.ConteudoRetorno, resposta.DuracaoMs);
    }

    /// <summary>Monta o ConsCad 2.00 (a ordem dos elementos segue o XSD).</summary>
    public static string MontarConsulta(string uf, string documento)
    {
        var ns = XNamespace.Get(NamespacesSefaz.PortalFiscal);
        var doc = new string((documento ?? "").Where(char.IsDigit).ToArray());
        if (doc.Length != 11 && doc.Length != 14)
            throw new ArgumentException("Informe um CNPJ (14 digitos) ou CPF (11 digitos).", nameof(documento));

        var consulta = new XElement(ns + "ConsCad",
            new XAttribute("versao", NamespacesSefaz.VersaoConsultaCadastro),
            new XElement(ns + "infCons",
                new XElement(ns + "xServ", "CONS-CAD"),
                new XElement(ns + "UF", uf.Trim().ToUpperInvariant()),
                new XElement(doc.Length == 14 ? ns + "CNPJ" : ns + "CPF", doc)));
        return consulta.ToString(SaveOptions.DisableFormatting);
    }

    public static ConsultaCadastroResultado Interpretar(string uf, XElement ret, long duracaoMs = 0)
    {
        static string? V(XElement? el, string nome) =>
            el?.Descendants().FirstOrDefault(e => e.Name.LocalName == nome)?.Value?.Trim();

        var infCons = ret.Descendants().FirstOrDefault(e => e.Name.LocalName == "infCons") ?? ret;
        var cStat = V(infCons, "cStat") ?? V(ret, "cStat") ?? "";
        var motivo = V(infCons, "xMotivo") ?? V(ret, "xMotivo") ?? "";

        var inscricoes = ret.Descendants()
            .Where(e => e.Name.LocalName == "infCad")
            .Select(c =>
            {
                var ender = c.Elements().FirstOrDefault(e => e.Name.LocalName == "ender");
                return new InscricaoCadastro(
                    InscricaoEstadual: V(c, "IE") ?? "",
                    Documento: V(c, "CNPJ") ?? V(c, "CPF") ?? "",
                    Uf: V(c, "UF") ?? uf,
                    Habilitada: V(c, "cSit") == "1",
                    Nome: V(c, "xNome") ?? "",
                    NomeFantasia: V(c, "xFant"),
                    Regime: V(c, "xRegApur"),
                    Cnae: V(c, "CNAE"),
                    InicioAtividade: V(c, "dIniAtiv"),
                    DataSituacao: V(c, "dUltSit"),
                    Logradouro: V(ender, "xLgr"),
                    Numero: V(ender, "nro"),
                    Complemento: V(ender, "xCpl"),
                    Bairro: V(ender, "xBairro"),
                    CodigoMunicipio: V(ender, "cMun"),
                    Municipio: V(ender, "xMun"),
                    Cep: V(ender, "CEP"));
            })
            .ToList();

        return new ConsultaCadastroResultado(uf, cStat, motivo, inscricoes, duracaoMs);
    }
}
