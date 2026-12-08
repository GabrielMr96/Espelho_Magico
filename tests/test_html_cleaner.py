from espelho_magico.html_cleaner import html_para_markdown, limpar_linhas, preparar_conteudo

HTML = """
<html><head><style>.x{color:red}</style><title>t</title></head>
<body>
  <div style="display:none">preheader escondido</div>
  <table><tr><td>
    <h1>12 de outubro de 2026</h1>
    <h2>Notícia importante</h2>
    <p>O texto da <a href="https://tracking.example/abc?x=1">notícia</a> continua aqui com *ênfase* e snake_case.</p>
    <img src="https://img/foto.jpg" alt="Presidente discursa no Congresso">
    <img src="https://img/logo.png" alt="logo">
    <img src="https://track/p.gif" width="1" height="1" alt="pixel de tracking">
    <p>Leia mais aqui</p>
    <p>© 2026 Newsletter</p>
  </td></tr></table>
  <script>alert(1)</script>
</body></html>
"""


def test_remove_lixo_e_preserva_conteudo():
    md = html_para_markdown(HTML)
    assert "# 12 de outubro de 2026" in md  # data mantida (vira o título principal)
    assert "## Notícia importante" in md
    assert "O texto da notícia continua aqui com *ênfase* e snake_case." in md
    assert "[Imagem:" not in md
    assert "Presidente discursa no Congresso" not in md
    for lixo in ("tracking.example", "logo", "pixel", "preheader", "alert", "color:red", "Leia mais", "©", "|"):
        assert lixo not in md, lixo


def test_preparar_conteudo_fallback_para_html_curto():
    html = "<p>curto</p>"
    assert preparar_conteudo(html) == html
    assert preparar_conteudo(HTML, habilitado=False) == HTML


def test_limpar_linhas_normaliza_espacos():
    assert limpar_linhas("a   b\n\n\n\nc  \nClique aqui para ver") == "a b\n\nc"


def test_remove_creditos_fotograficos():
    html = """
    <div>
        <p>Notícia</p>
        <img src="1.jpg" alt="Fortune | Getty Images">
        <img src="2.jpg" alt="Manoella Mello | Globo">
        <img src="3.jpg" alt="Reprodução / X">
        <img src="4.jpg" alt="Foto: João Silva">
        <img src="5.jpg" alt="Gráfico detalhado mostrando a inflação de 2026">
        <p>[Descrição da Imagem: Duas telas de celular lado a lado.]</p>
        <p>[Image description: Chart comparing prices.]</p>
        <p>[Foto: Vista aérea do estádio.]</p>
        <p>Source: FanDuel.</p>
        <p>Source: Apollo</p>
    </div>
    """
    md = html_para_markdown(html)
    assert "Notícia" in md
    assert "[Imagem:" not in md
    assert "[Descrição da Imagem:" not in md
    assert "[Image description:" not in md
    assert "[Foto:" not in md
    assert "Gráfico detalhado mostrando a inflação de 2026" not in md
    assert "Duas telas de celular" not in md
    assert "Fortune" not in md
    assert "Manoella Mello" not in md
    assert "Getty Images" not in md
    assert "João Silva" not in md
    assert "FanDuel" not in md
    assert "Apollo" not in md


def test_compacta_tabela_de_dados_sem_quebrar_layout():
    html = """
    <table><tr><td>
        <h2>Fechamento</h2>
        <table>
            <tr><th>Ativo</th><th>Fechamento</th><th>1 dia</th><th>YTD</th></tr>
            <tr><td>Ibovespa</td><td>205.082,56</td><td>+0,47%</td><td>+27,28%</td></tr>
            <tr><td>Dólar</td><td>R$ 5,00</td><td>-0,99%</td><td>-7,75%</td></tr>
        </table>
    </td></tr></table>
    """
    md = html_para_markdown(html)
    assert "Ativo | Fechamento | 1 dia | YTD" in md
    assert "Ibovespa | 205.082,56 | +0,47% | +27,28%" in md
    assert "Dólar | R$ 5,00 | -0,99% | -7,75%" in md


def test_remove_blocos_relacionados_de_portais():
    html = """
    <div>
        <h2>Design da Navi em Ocarina of Time</h2>
        <p>Texto principal da notícia sobre a fada Navi.</p>
        <h3>Leia mais sobre The Legend of Zelda</h3>
        <ul>
            <li><a href="https://ovicio.com.br/1">Dark Link surge no remake</a></li>
            <li><a href="https://ovicio.com.br/2">Assista ao trailer do remake</a></li>
        </ul>
        <p><strong>Veja também:</strong></p>
        <ul>
            <li><a href="https://tecnoblog.net/1">Outra notícia antiga</a></li>
        </ul>
        <h2>Segunda Notícia</h2>
        <ul>
            <li>Item real da matéria mantido</li>
        </ul>
    </div>
    """
    md = html_para_markdown(html)
    assert "Texto principal da notícia sobre a fada Navi." in md
    assert "Item real da matéria mantido" in md
    assert "The Legend of Zelda" not in md
    assert "Dark Link surge no remake" not in md
    assert "Outra notícia antiga" not in md


def test_pre_limpeza_remove_patrocinio_cupom_enquete_e_preserva_materias_reais():
    html = """
    <html><body>
        <p><strong>No AiDrops de hoje:</strong></p>
        <ul>
            <li>Resumo inicial repetido 1</li>
            <li>Resumo inicial repetido 2</li>
        </ul>
        <h2>Hoje eu aprendi</h2>
        <p>Modelos locais rodam 40% mais rápido em GPUs compactas.</p>
        <h2>DROPPED BY Parceiro Comercial</h2>
        <p>Garanta 50% OFF hoje no plano anual.</p>
        <h2>Cupom NordVPN: como assinar com 70% de desconto</h2>
        <p>Use o código promocional agora.</p>
        <h2>Peak Premium & Advertising</h2>
        <p>Try Peak Premium today.</p>
        <h2>Pesquisa Datafolha aponta cenário de 2026</h2>
        <p>O instituto Datafolha entrevistou 2.004 eleitores em todo o país.</p>
        <h2>Na sua visão, a edição de hoje foi imparcial?</h2>
        <p>Esquerda: 12% | Direita: 18% | Imparcial: 70%</p>
        <p>O que você achou da edição de hoje?</p>
        <p>🥇 Gostei muito</p>
        <p>+300.000 líderes já acompanham o AiDrops</p>
    </body></html>
    """
    md = html_para_markdown(html)
    assert "## Hoje eu aprendi" in md
    assert "Modelos locais rodam 40% mais rápido" in md
    assert "Pesquisa Datafolha aponta cenário de 2026" in md
    assert "2.004 eleitores" in md
    for lixo in ("No AiDrops de hoje", "DROPPED BY", "Cupom NordVPN", "Peak Premium", "imparcial", "Gostei muito", "300.000 líderes"):
        assert lixo not in md, lixo

