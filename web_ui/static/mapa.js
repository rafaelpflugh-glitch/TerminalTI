/* Mapa da MX611: consulta do catálogo data/mapa_mx611.json, com leitura e alteração conferida. */
(() => {
  const POR_PAGINA = 100;
  const mapa = { itens: null, visiveis: POR_PAGINA };
  const el = (id) => document.getElementById(id);
  const semAcento = (t) => t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

  function celula(texto, classe) {
    const td = document.createElement("td");
    if (classe) td.className = classe;
    td.textContent = texto;
    return td;
  }

  function selo(texto, classe) {
    const s = document.createElement("span");
    s.className = `badge ${classe}`;
    s.textContent = texto;
    return s;
  }

  function preencher(id, valores) {
    valores.forEach((v) => el(id).appendChild(new Option(v, v)));
  }

  function valoresAceitos(i) {
    if (i.minimo !== undefined) return `${i.minimo} a ${i.maximo}`;
    if (i.opcoes) return i.opcoes.length === 1 ? "1 opção" : `${i.opcoes.length} opções`;
    return i.tipo;
  }

  function linhasDetalhe(i) {
    const opcoes = (i.opcoes || []).map((o) => (o.texto && o.texto !== o.valor ? `${o.valor} = ${o.texto}` : o.valor));
    const eq = i.equivalente && mapa.itens.find((x) => x.id === i.equivalente);
    return [
      ["Identificador", i.chave],
      ["Acesso", i.acesso],
      ["Leitura", i.leitura],
      ["Escrita", i.escrita],
      ["Página", [i.pagina_titulo, ...(i.paginas || [])].filter(Boolean).join("\n")],
      ["Envio", i.envio && `${i.envio.metodo} ${i.envio.caminho}`],
      ["Comando", i.comando],
      ["OID de exemplo", i.exemplo_oid && `${i.exemplo_oid} (${i.instancias} no total)`],
      ["Passos no painel", i.passos],
      ["Possível equivalente remoto", eq && `${eq.canal}: ${eq.chave}`],
      ["Observação", i.dica],
      ["Valores", opcoes.join("\n")],
      ["Fonte", i.fonte],
    ].filter(([, v]) => v);
  }

  function campoValor(i, atual) {
    if (i.tipo === "número") {
      const n = document.createElement("input");
      Object.assign(n, { type: "number", min: i.minimo, max: i.maximo, value: atual });
      n.className = "input";
      return n;
    }
    const s = document.createElement("select");
    s.className = "select";
    const opcoes = i.tipo === "sim/não" ? [{ valor: "1", texto: "Sim" }, { valor: "0", texto: "Não" }] : i.opcoes;
    opcoes.forEach((o) => s.appendChild(new Option(o.texto || o.valor, o.valor)));
    s.value = atual;
    return s;
  }

  function botao(texto, acao) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn btn-sm";
    b.textContent = texto;
    b.addEventListener("click", acao);
    return b;
  }

  /* Ler agora > escolher o novo valor > Alterar > a impressora é relida > Voltar ao anterior. */
  function controles(i) {
    const caixa = document.createElement("div");
    caixa.className = "mapa-controle";
    const saida = document.createElement("div");
    saida.className = "mapa-valor";
    saida.setAttribute("role", "status");
    const acoes = document.createElement("div");
    acoes.className = "mapa-acoes";
    let ip = "";

    async function executar(mensagem, caminho, dados) {
      caixa.querySelectorAll("button, input, select").forEach((e) => { e.disabled = true; });
      saida.textContent = mensagem;
      try {
        return await api(caminho, { id: i.id, ip, ...dados });
      } catch (erro) {
        saida.textContent = erro.message;
        acoes.replaceChildren(botao("Ler de novo", ler));
        return null;
      }
    }

    function editar(atual, anterior) {
      const campo = campoValor(i, atual);
      campo.setAttribute("aria-label", `Novo valor de ${i.nome}`);
      const enviar = (valor) => alterar(valor, atual);
      acoes.replaceChildren(campo, botao("Alterar", () => {
        if (campo.reportValidity()) enviar(campo.value);
      }));
      if (anterior !== undefined && anterior !== atual) acoes.append(botao("Voltar ao valor anterior", () => enviar(anterior)));
    }

    async function ler() {
      ip = currentIp();
      const r = await executar("Lendo...", "/api/mapa/ler", {});
      if (!r) return;
      saida.textContent = `Valor atual em ${ip}: ${r.texto || "(vazio)"}`;
      if (r.alteravel) editar(r.valor);
      else {
        acoes.replaceChildren(botao("Ler de novo", ler));
        if (i.acesso === "leitura e escrita") saida.textContent += `\n${r.motivo}`;
      }
    }

    async function alterar(valor, lido) {
      const r = await executar("Alterando e conferindo...", "/api/mapa/alterar", { valor, valor_lido: lido });
      if (!r) return;
      saida.textContent = r.mensagem;
      editar(r.valor, r.anterior);
    }

    acoes.append(botao("Ler agora", ler));
    caixa.append(saida, acoes);
    return caixa;
  }

  /* Executar > confirmar > resultado conferido pelo servidor. */
  function controlesDisparo(i) {
    const caixa = document.createElement("div");
    caixa.className = "mapa-controle";
    const saida = document.createElement("div");
    saida.className = "mapa-valor";
    saida.setAttribute("role", "status");
    const acoes = document.createElement("div");
    acoes.className = "mapa-acoes";
    const texto = document.createElement("input");
    Object.assign(texto, { type: "text", maxLength: 32, className: "input", placeholder: "Vazio volta ao normal" });
    texto.setAttribute("aria-label", "Mensagem do visor");

    function inicio() {
      texto.disabled = false;
      acoes.replaceChildren(...(i.disparo.texto ? [texto] : []), botao("Executar", confirmar));
    }

    function confirmar() {
      const ip = currentIp();
      saida.textContent = `${i.nome} em ${ip}?${i.disparo.papel ? " Gasta papel." : ""}`;
      const sim = botao("Confirmar", () => enviar(ip));
      acoes.replaceChildren(sim, botao("Cancelar", () => { saida.textContent = ""; inicio(); }));
      sim.focus();
    }

    async function enviar(ip) {
      acoes.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      saida.textContent = i.disparo.papel ? "Enviado. Acompanhando o contador de páginas..." : "Enviando...";
      try {
        saida.textContent = (await api("/api/mapa/executar", { id: i.id, ip, texto: texto.value })).mensagem;
      } catch (erro) {
        saida.textContent = erro.message;
      }
      inicio();
    }

    inicio();
    caixa.append(saida, acoes);
    return caixa;
  }

  const podeLer = (i) => !i.sensivel && !["ação", "senha", "arquivo"].includes(i.tipo) && i.canal !== "PAINEL"
    && !(i.canal === "PJL" && i.tipo === "consulta" && !i.chave.startsWith("INFO "));

  function alternarDetalhe(tr, i) {
    if (tr.nextSibling && tr.nextSibling.classList?.contains("mapa-detalhe")) {
      tr.nextSibling.remove();
      return;
    }
    const linha = document.createElement("tr");
    linha.className = "mapa-detalhe";
    const td = document.createElement("td");
    td.colSpan = 5;
    const dl = document.createElement("dl");
    linhasDetalhe(i).forEach(([nome, valor]) => {
      const dt = document.createElement("dt");
      const dd = document.createElement("dd");
      dt.textContent = nome;
      dd.textContent = valor;
      dl.append(dt, dd);
    });
    td.appendChild(dl);
    if (podeLer(i)) td.appendChild(controles(i));
    if (i.disparo) td.appendChild(controlesDisparo(i));
    linha.appendChild(td);
    tr.after(linha);
  }

  function filtrar() {
    const termos = semAcento(el("mapa-busca").value).split(/\s+/).filter(Boolean);
    const canal = el("mapa-canal").value;
    const grupo = el("mapa-grupo").value;
    const risco = el("mapa-risco").value;
    const internos = el("mapa-internos").checked;
    return mapa.itens.filter((i) =>
      (!canal || i.canal === canal) && (!grupo || i.grupo === grupo) && (!risco || i.risco === risco)
      && (internos || !i.oculto) && termos.every((t) => i._busca.includes(t)));
  }

  function desenhar() {
    const achados = filtrar();
    const corpo = el("mapa-corpo");
    corpo.replaceChildren();
    achados.slice(0, mapa.visiveis).forEach((i, n) => {
      if (achados[0].disparo && (n === 0 || (!i.disparo && achados[n - 1].disparo))) {
        const faixa = document.createElement("tr");
        faixa.className = "mapa-faixa";
        const td = celula(i.disparo ? "Prontos para executar: clique no comando para abrir" : "Demais itens");
        td.colSpan = 5;
        faixa.appendChild(td);
        corpo.appendChild(faixa);
      }
      const tr = document.createElement("tr");
      tr.className = "mapa-linha";
      tr.tabIndex = 0;
      const nome = celula(i.nome);
      if (i.nome !== i.chave) {
        const chave = document.createElement("div");
        chave.className = "mapa-chave";
        chave.textContent = i.chave;
        nome.appendChild(chave);
      }
      const risco = document.createElement("td");
      risco.appendChild(selo(i.risco, { baixo: "badge-muted", médio: "badge-warn", alto: "badge-warn" }[i.risco] || "badge-danger"));
      tr.append(nome, celula(i.canal), celula(i.grupo), celula(valoresAceitos(i)), risco);
      tr.addEventListener("click", () => alternarDetalhe(tr, i));
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter") alternarDetalhe(tr, i); });
      corpo.appendChild(tr);
    });
    el("mapa-total").textContent = `${achados.length.toLocaleString("pt-BR")} de ${mapa.itens.length.toLocaleString("pt-BR")} itens`;
    el("mapa-mais").hidden = achados.length <= mapa.visiveis;
  }

  function atualizar() {
    mapa.visiveis = POR_PAGINA;
    desenhar();
  }

  async function carregar() {
    if (mapa.itens || mapa.carregando) return;
    mapa.carregando = true;
    try {
      const resp = await fetch("/api/mapa");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const dados = await resp.json();
      mapa.itens = [...dados.itens.filter((i) => i.disparo), ...dados.itens.filter((i) => !i.disparo)];
      mapa.itens.forEach((i) => {
        i._busca = semAcento([i.nome, i.chave, i.grupo, i.pagina_titulo, i.secao, i.passos,
          ...(i.opcoes || []).map((o) => o.texto)].filter(Boolean).join(" "));
      });
      el("mapa-sub").textContent = `${dados.modelo}, firmware ${dados.firmware}. Alterações só na impressora de bancada.`;
      preencher("mapa-canal", [...new Set(mapa.itens.map((i) => i.canal))]);
      preencher("mapa-grupo", [...new Set(mapa.itens.map((i) => i.grupo))].sort((a, b) => a.localeCompare(b, "pt-BR")));
      desenhar();
    } catch (erro) {
      el("mapa-total").textContent = `Não foi possível abrir o mapa: ${erro.message}`;
    } finally {
      mapa.carregando = false;
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    let espera;
    el("mapa-busca").addEventListener("input", () => { clearTimeout(espera); espera = setTimeout(() => mapa.itens && atualizar(), 120); });
    ["mapa-canal", "mapa-grupo", "mapa-risco", "mapa-internos"].forEach((id) =>
      el(id).addEventListener("change", () => mapa.itens && atualizar()));
    el("mapa-mais").addEventListener("click", () => { mapa.visiveis += POR_PAGINA; desenhar(); });
    // A tela pode ser aberta pelo menu ou restaurada pela última sessão.
    new MutationObserver(() => el("view-mapa").classList.contains("active") && carregar())
      .observe(el("view-mapa"), { attributes: true, attributeFilter: ["class"] });
  });
})();
