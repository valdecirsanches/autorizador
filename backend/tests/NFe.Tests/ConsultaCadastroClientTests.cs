using System.Xml.Linq;
using NFe.Sefaz.Servicos;

namespace NFe.Tests;

public class ConsultaCadastroClientTests
{
    [Fact]
    public void MontarConsulta_CnpjComMascara_SaiSoComDigitos()
    {
        var xml = ConsultaCadastroClient.MontarConsulta("sp", "43.350.065/0001-70");
        Assert.Contains("<xServ>CONS-CAD</xServ><UF>SP</UF><CNPJ>43350065000170</CNPJ>", xml);
    }

    [Fact]
    public void MontarConsulta_Cpf_UsaElementoCpf()
    {
        Assert.Contains("<CPF>12345678909</CPF>", ConsultaCadastroClient.MontarConsulta("MG", "123.456.789-09"));
    }

    [Fact]
    public void Interpretar_UmaOcorrencia_DevolveInscricaoHabilitada()
    {
        var ret = XElement.Parse("""
            <retConsCad versao="2.00" xmlns="http://www.portalfiscal.inf.br/nfe"><infCons>
              <cStat>111</cStat><xMotivo>Consulta cadastro com uma ocorrencia</xMotivo><UF>SP</UF>
              <infCad><IE>123456789110</IE><CNPJ>43350065000170</CNPJ><UF>SP</UF><cSit>1</cSit>
                <xNome>EMPRESA</xNome><ender><xLgr>RUA X</xLgr><nro>10</nro><xMun>SAO PAULO</xMun></ender></infCad>
            </infCons></retConsCad>
            """);
        var r = ConsultaCadastroClient.Interpretar("SP", ret);
        Assert.True(r.Encontrado);
        var ie = Assert.Single(r.Inscricoes);
        Assert.Equal("123456789110", ie.InscricaoEstadual);
        Assert.True(ie.Habilitada);
        Assert.Equal("SAO PAULO", ie.Municipio);
    }

    [Fact]
    public void Interpretar_NaoCadastrado_SemInscricoes()
    {
        var ret = XElement.Parse("""<retConsCad xmlns="http://www.portalfiscal.inf.br/nfe"><infCons><cStat>259</cStat><xMotivo>Rejeicao: CNPJ da consulta nao cadastrado como contribuinte na UF</xMotivo></infCons></retConsCad>""");
        var r = ConsultaCadastroClient.Interpretar("SP", ret);
        Assert.False(r.Encontrado);
        Assert.Empty(r.Inscricoes);
    }
}
