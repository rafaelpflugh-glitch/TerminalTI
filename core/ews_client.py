"""
============================================================
TERMINAL TI — MOTOR EWS HTTP/CGI LEXMARK (core/ews_client.py)
============================================================

Responsável por ler e gravar configurações reais na NVRAM da
impressora Lexmark usando os mesmos formulários HTTP/CGI do EWS
(/cgi-bin/dynamic/... e /cgi-bin/posttest/... ou /cgi-bin/postpf/...),
sem depender apenas da porta 9100.
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
import io
from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin

import requests
from requests.auth import HTTPBasicAuth
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


@dataclass
class EWSCredenciais:
    """Credenciais de sessão mantidas EXCLUSIVAMENTE em RAM (nunca salvas em disco)."""
    usuario: str = ""
    senha: str = ""
    pin: str = ""
    usar_https: bool = False


# Cofre volátil em memória por IP (compartilhado entre abas, backup, eSF e Agente)
_CREDENCIAIS_SESSAO: Dict[str, EWSCredenciais] = {}


def definir_credenciais_ews(
    ip: str,
    usuario: str = "",
    senha: str = "",
    pin: str = "",
    usar_https: bool = False,
) -> EWSCredenciais:
    ip_limpo = str(ip or "").strip()
    cred = EWSCredenciais(
        usuario=str(usuario or "").strip(),
        senha=str(senha or ""),
        pin=str(pin or "").strip(),
        usar_https=bool(usar_https),
    )
    _CREDENCIAIS_SESSAO[ip_limpo] = cred
    return cred


def obter_credenciais_ews(ip: str) -> Optional[EWSCredenciais]:
    return _CREDENCIAIS_SESSAO.get(str(ip or "").strip())


def limpar_credenciais_ews(ip: str) -> None:
    _CREDENCIAIS_SESSAO.pop(str(ip or "").strip(), None)


class _EWSHTMLFormParser(HTMLParser):
    """
    Parser HTML nativo (biblioteca padrão Python, sem depender de BeautifulSoup/bs4)
    para extrair o primeiro <form>, seus atributos action/method e todos os
    campos <input>, <select>/<option> e <textarea>.
    """

    def __init__(self):
        super().__init__()
        self.in_form = False
        self.form_found = False
        self.action = ""
        self.method = "POST"
        self.pares: List[Tuple[str, str]] = []
        self.mapa_valores: Dict[str, str] = {}

        self._cur_select_name: Optional[str] = None
        self._cur_select_options: List[Tuple[str, bool]] = []
        self._in_textarea: Optional[str] = None
        self._textarea_buf: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]):
        t = tag.lower()
        attr_dict = {k.lower(): (v if v is not None else "") for k, v in attrs}
        attr_names = {k.lower() for k, _ in attrs}

        if t == "form" and not self.form_found:
            self.in_form = True
            self.form_found = True
            self.action = attr_dict.get("action", "").strip()
            self.method = (attr_dict.get("method") or "POST").upper()
            return

        if not self.in_form:
            return

        if t == "select":
            name = attr_dict.get("name", "").strip()
            if name:
                self._cur_select_name = name
                self._cur_select_options = []

        elif t == "option" and self._cur_select_name:
            val = attr_dict.get("value", "")
            selected = "selected" in attr_names
            self._cur_select_options.append((val, selected))

        elif t == "textarea":
            name = attr_dict.get("name", "").strip()
            if name:
                self._in_textarea = name
                self._textarea_buf = []

        elif t == "input":
            name = attr_dict.get("name", "").strip()
            if not name:
                return
            itype = (attr_dict.get("type") or "text").lower()
            if itype in ("submit", "reset", "button", "file", "image"):
                return
            val_in = attr_dict.get("value", "")
            if itype == "checkbox":
                checked = "checked" in attr_names
                if checked:
                    self.pares.append((name, val_in or "1"))
                    self.mapa_valores[name] = "1"
                else:
                    if name not in self.mapa_valores:
                        self.mapa_valores[name] = "0"
            elif itype == "radio":
                if "checked" in attr_names:
                    self.pares.append((name, val_in))
                    self.mapa_valores[name] = val_in
            else:
                self.pares.append((name, val_in))
                if itype != "hidden" or name not in self.mapa_valores:
                    self.mapa_valores[name] = val_in

    def handle_data(self, data: str):
        if self._in_textarea is not None:
            self._textarea_buf.append(data)

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t == "form" and self.in_form:
            self.in_form = False
        elif t == "select" and self._cur_select_name:
            val_sel = ""
            for val, is_sel in self._cur_select_options:
                if is_sel:
                    val_sel = val
                    break
            if not val_sel and self._cur_select_options:
                val_sel = self._cur_select_options[0][0]
            self.pares.append((self._cur_select_name, val_sel))
            self.mapa_valores[self._cur_select_name] = val_sel
            self._cur_select_name = None
            self._cur_select_options = []
        elif t == "textarea" and self._in_textarea is not None:
            texto = "".join(self._textarea_buf)
            self.pares.append((self._in_textarea, texto))
            self.mapa_valores[self._in_textarea] = texto
            self._in_textarea = None
            self._textarea_buf = []


class EWSClientError(Exception):
    """Erro controlado na comunicação HTTP/EWS com a impressora."""
    pass


class LexmarkEWSClient:
    """
    Cliente HTTP/HTTPS/CGI para leitura e gravação direta nas páginas de
    configuração EWS das impressoras Lexmark (famílias MS/MX/CS/CX),
    com suporte a autenticação (Usuário+Senha, Senha ou PIN) e HTTPS.
    """

    def __init__(
        self,
        ip: str,
        timeout: int = 12,
        usuario: Optional[str] = None,
        senha: Optional[str] = None,
        pin: Optional[str] = None,
        usar_https: Optional[bool] = None,
    ):
        self.ip = str(ip).strip()
        self.timeout = timeout
        cred_salva = obter_credenciais_ews(self.ip)

        self.usuario = usuario if usuario is not None else (cred_salva.usuario if cred_salva else "")
        self.senha = senha if senha is not None else (cred_salva.senha if cred_salva else "")
        self.pin = pin if pin is not None else (cred_salva.pin if cred_salva else "")
        self.usar_https = usar_https if usar_https is not None else (cred_salva.usar_https if cred_salva else False)

        esquema = "https" if self.usar_https else "http"
        self.base_url = f"{esquema}://{self.ip}"

        self.session = requests.Session()
        self.session.verify = False
        self.session.headers.update(
            {
                "User-Agent": "TerminalTI-Engineering/2.0",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            }
        )
        if self.usuario or self.senha:
            self.session.auth = HTTPBasicAuth(self.usuario or "admin", self.senha)
        self._autenticado_form = False

    def _url(self, path: str) -> str:
        if path.startswith(("http://", "https://")):
            return path
        if not path.startswith("/"):
            path = "/" + path
        return urljoin(self.base_url + "/", path.lstrip("/"))

    @staticmethod
    def _decodificar(resp: requests.Response) -> str:
        raw = resp.content
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("iso-8859-1", errors="replace")

    @staticmethod
    def _eh_tela_login(html: str, resp: requests.Response) -> bool:
        if resp.status_code in (401, 403):
            return True
        low = html.lower()
        return (
            'id="login_form"' in low
            or "name=\"login_form\"" in low
            or "/printer/login.html" in resp.url.lower()
            or ('type="password"' in low and ("username" in low or "pin" in low))
        )

    def _submeter_login_html(self, html_login: str, url_origem: str) -> bool:
        """Tenta autenticar automaticamente em um formulário de login EWS Lexmark."""
        if not (self.usuario or self.senha or self.pin):
            return False

        parser = _EWSHTMLFormParser()
        parser.feed(html_login)
        if not parser.form_found:
            return False

        action_url = urljoin(url_origem, (parser.action or url_origem).strip())
        dados: Dict[str, str] = {k: v for k, v in parser.pares}

        for k in list(dados.keys()):
            kl = k.lower()
            if "user" in kl or "login" in kl:
                dados[k] = self.usuario or "admin"
            elif "pin" in kl:
                dados[k] = self.pin or self.senha
            elif "pass" in kl or "pwd" in kl:
                dados[k] = self.senha or self.pin

        if "username" not in dados and self.usuario:
            dados["username"] = self.usuario
        if "password" not in dados and (self.senha or self.pin):
            dados["password"] = self.senha or self.pin

        try:
            r_post = self.session.post(action_url, data=dados, timeout=self.timeout, allow_redirects=True)
            html_pos = self._decodificar(r_post)
            ok = not self._eh_tela_login(html_pos, r_post) and r_post.status_code < 400
            self._autenticado_form = ok
            return ok
        except Exception:
            return False

    def _get_com_auth(self, path: str) -> requests.Response:
        url = self._url(path)
        try:
            resp = self.session.get(url, timeout=self.timeout, allow_redirects=True)
        except requests.exceptions.ConnectionError:
            # Fallback automático para HTTPS se HTTP recusar ou redirecionar
            if not self.usar_https:
                self.usar_https = True
                self.base_url = f"https://{self.ip}"
                url = self._url(path)
                resp = self.session.get(url, timeout=self.timeout, allow_redirects=True)
            else:
                raise

        html = self._decodificar(resp)
        if self._eh_tela_login(html, resp):
            if self._submeter_login_html(html, resp.url):
                resp = self.session.get(url, timeout=self.timeout, allow_redirects=True)
                html = self._decodificar(resp)
            if self._eh_tela_login(html, resp):
                raise EWSClientError(
                    f"🔒 Impressora {self.ip} protegida por senha/PIN! "
                    "Clique em '🔒 Login EWS' no topo e informe as credenciais de administrador."
                )

        resp.raise_for_status()
        return resp

    def testar_conexao_ews(self) -> Dict[str, str]:
        """Testa conectividade HTTP/HTTPS e valida se o acesso administrativo está liberado."""
        resp = self._get_com_auth("/cgi-bin/dynamic/printer/config/gen/general.html")
        proto = "HTTPS" if resp.url.startswith("https://") else "HTTP"
        return {
            "ok": "1",
            "protocolo": proto,
            "status_code": str(resp.status_code),
            "autenticado": "Sim (Credenciais ativas)" if (self.usuario or self.senha or self.pin) else "Acesso aberto (sem senha)",
        }

    def ler_formulario(self, dynamic_path: str) -> Tuple[str, str, List[Tuple[str, str]], Dict[str, str]]:
        """
        Faz GET na página dinâmica do EWS (com suporte a HTTPS e Login automático),
        extrai o <form>, seu action, a lista ordenada de pares (name, value) atuais
        e um dicionário {name: current_value} para sincronizar a interface.
        """
        try:
            resp = self._get_com_auth(dynamic_path)
        except EWSClientError:
            raise
        except Exception as erro:
            raise EWSClientError(f"Falha ao acessar {self._url(dynamic_path)}: {erro}") from erro

        url = resp.url
        html = self._decodificar(resp)
        parser = _EWSHTMLFormParser()
        parser.feed(html)
        if not parser.form_found:
            raise EWSClientError(f"Nenhum formulário encontrado em {dynamic_path}")

        action_raw = (parser.action or dynamic_path).strip()
        action_url = urljoin(url, action_raw)
        method = parser.method

        return action_url, method, parser.pares, parser.mapa_valores

    def gravar_campos_formulario(
        self,
        dynamic_path: str,
        alteracoes: Dict[str, str],
        post_fallback_path: Optional[str] = None,
    ) -> Dict[str, str]:
        """
        Lê o formulário atual da impressora em `dynamic_path`, mescla as
        `alteracoes` (preservando os demais campos da página para não zerar nada)
        e envia o POST para a controladora.
        """
        try:
            action_url, method, pares_atuais, _ = self.ler_formulario(dynamic_path)
        except Exception:
            action_url = self._url(post_fallback_path or dynamic_path)
            method = "POST"
            pares_atuais = []

        # Reconstrói o payload tratando checkboxes Lexmark (hidden 0 + checkbox 1)
        nomes_alterados = set(alteracoes.keys())
        novo_payload: List[Tuple[str, str]] = []
        ja_inseridos = set()

        for nome, valor in pares_atuais:
            if nome in nomes_alterados:
                if nome not in ja_inseridos:
                    novo_val = str(alteracoes[nome])
                    if nome.startswith("2.system."):
                        novo_payload.append((nome, "0"))
                        if novo_val in ("1", "true", "True", "on"):
                            novo_payload.append((nome, "1"))
                    else:
                        novo_payload.append((nome, novo_val))
                    ja_inseridos.add(nome)
            else:
                novo_payload.append((nome, valor))

        for nome, valor in alteracoes.items():
            if nome not in ja_inseridos:
                novo_val = str(valor)
                if nome.startswith("2.system."):
                    novo_payload.append((nome, "0"))
                    if novo_val in ("1", "true", "True", "on"):
                        novo_payload.append((nome, "1"))
                else:
                    novo_payload.append((nome, novo_val))
                ja_inseridos.add(nome)

        try:
            if method == "GET":
                resp = self.session.get(action_url, params=novo_payload, timeout=self.timeout)
            else:
                resp = self.session.post(action_url, data=novo_payload, timeout=self.timeout)
            resp.raise_for_status()
        except Exception as erro:
            raise EWSClientError(f"Erro ao gravar em {action_url}: {erro}") from erro

        return {
            "url": action_url,
            "status_code": str(resp.status_code),
            "campos_gravados": ", ".join(f"{k}={v}" for k, v in alteracoes.items()),
        }

    def gravar_ip_estatico(self, novo_ip: str, mascara: str, gateway: str) -> Dict[str, str]:
        """
        Envia a configuração de IP estático no formato esperado por
        /cgi-bin/postpf/cgi-bin/dynamic/config/net/ipsettings.html
        (onde cada octeto é enviado como campo 'A').
        """
        def _octetos(endereco: str) -> List[str]:
            partes = [p.strip() for p in endereco.strip().split(".")]
            if len(partes) != 4 or not all(p.isdigit() and 0 <= int(p) <= 255 for p in partes):
                raise EWSClientError(f"Endereço IPv4 inválido: {endereco}")
            return partes

        ip_oct = _octetos(novo_ip)
        mask_oct = _octetos(mascara)
        gw_oct = _octetos(gateway)

        payload: List[Tuple[str, str]] = [
            ("PT_IPADDR", ""),
            ("vac.255.IPADDRESS", ""),
            ("A", "0"), ("A", "0"), ("A", "0"), ("A", "0"),
            ("PT_IPADDR", ""),
            ("vac.255.IPADDRESS", ""),
            ("A", ip_oct[0]), ("A", ip_oct[1]), ("A", ip_oct[2]), ("A", ip_oct[3]),
            ("PT_IPADDR", ""),
            ("vac.255.IPNETMASK", ""),
            ("A", mask_oct[0]), ("A", mask_oct[1]), ("A", mask_oct[2]), ("A", mask_oct[3]),
            ("PT_IPADDR", ""),
            ("vac.255.IPGATEWAY", ""),
            ("A", gw_oct[0]), ("A", gw_oct[1]), ("A", gw_oct[2]), ("A", gw_oct[3]),
        ]

        url = self._url("/cgi-bin/postpf/cgi-bin/dynamic/config/net/ipsettings.html")
        try:
            resp = self.session.post(url, data=payload, timeout=self.timeout)
            resp.raise_for_status()
            return {"url": url, "status_code": str(resp.status_code)}
        except Exception as erro:
            raise EWSClientError(f"Erro ao definir IP estático: {erro}") from erro

    def enviar_papel_parede(self, caminho_imagem: str, redimensionar: bool = True) -> Dict[str, str]:
        """
        Envia uma imagem de fundo (Wallpaper) para o LCD da impressora
        via /cgi-bin/dynamic/printer/config/gen/gen_custombackground.html.
        Redimensiona automaticamente para 800x414 (<= 128 KB) como Baseline RGB
        (progressive=False, subsampling=0), preservando proporções e canal alfa.
        """
        arq = Path(caminho_imagem)
        if not arq.is_file():
            raise EWSClientError(f"Arquivo de imagem não encontrado: {arq}")

        nome_envio = arq.name
        conteudo_bytes = arq.read_bytes()
        mime_type = "image/jpeg"

        if redimensionar:
            try:
                from PIL import Image
                src = Image.open(arq)
                target_w, target_h = 800, 414

                # Cria tela 800x414 com fundo branco (ou neutro) para evitar fundo preto em PNGs transparentes
                canvas = Image.new("RGB", (target_w, target_h), (255, 255, 255))

                # Redimensiona mantendo proporção original (aspect ratio)
                scale = min((target_w - 40) / src.width, (target_h - 40) / src.height)
                nw = max(1, int(src.width * scale))
                nh = max(1, int(src.height * scale))
                resized = src.resize((nw, nh), getattr(Image, "Resampling", Image).LANCZOS)

                offset_x = (target_w - nw) // 2
                offset_y = (target_h - nh) // 2

                if resized.mode in ("RGBA", "LA") or (resized.mode == "P" and "transparency" in resized.info):
                    rgba_img = resized.convert("RGBA")
                    canvas.paste(rgba_img, (offset_x, offset_y), mask=rgba_img.split()[-1])
                else:
                    canvas.paste(resized.convert("RGB"), (offset_x, offset_y))

                buf = io.BytesIO()
                qualidade = 90
                while qualidade >= 35:
                    buf.seek(0)
                    buf.truncate(0)
                    # Baseline JPEG estrito: progressive=False, subsampling=0
                    canvas.save(buf, format="JPEG", quality=qualidade, progressive=False, subsampling=0, optimize=True)
                    if buf.tell() <= 125 * 1024:
                        break
                    qualidade -= 10

                conteudo_bytes = buf.getvalue()
                nome_envio = arq.stem + "_800x414.jpeg"
            except ImportError:
                pass

        url = self._url("/cgi-bin/dynamic/printer/config/gen/gen_custombackground.html")
        try:
            # 1. GET preparatório na sessão para inicializar cookies e conexão
            self.session.get(url, timeout=self.timeout)

            # 2. Upload multipart do arquivo.
            # Nota técnica: a controladora Lexmark NÃO aceita campos textuais como 'Background.Add'
            # no corpo do formulário multipart simultaneamente ao arquivo (retorna 'Tipo de imagem inválido').
            files = {
                "input_file": (nome_envio, conteudo_bytes, mime_type),
            }
            resp = self.session.post(url, files=files, timeout=30)
            resp.raise_for_status()

            if "Form Error" in resp.text:
                m_err = re.search(r'<H2>(.*?)</H2>', resp.text, re.DOTALL | re.IGNORECASE)
                msg_err = m_err.group(1).strip() if m_err else "Arquivo rejeitado pelo painel"
                raise EWSClientError(f"A impressora rejeitou a imagem: {msg_err}")

            if "Arquivo recebido" not in resp.text and "<img" not in resp.text:
                raise EWSClientError("Resposta inesperada da impressora ao enviar imagem de fundo.")

            return {
                "url": url,
                "status_code": str(resp.status_code),
                "bytes": str(len(conteudo_bytes)),
                "arquivo": nome_envio,
                "resultado": "Arquivo recebido e instalado com sucesso no painel",
            }
        except Exception as erro:
            raise EWSClientError(f"Falha ao enviar papel de parede: {erro}") from erro

    def exportar_configuracao_ucf(self, tipo: str = "settingfile.ucf") -> bytes:
        """
        Exporta o pacote de configuração (.ucf) da impressora:
        - settingfile.ucf (Configurações gerais)
        - shortcuts.ucf (Atalhos)
        - settingfileesf.ucf (Soluções incorporadas / eSF)
        """
        url_page = self._url("/cgi-bin/dynamic/printer/config/gen/importexport.html")
        csrf_val = ""
        try:
            r_page = self.session.get(url_page, timeout=self.timeout)
            m = re.search(r'name="csrf_token"\s+value="([^"]*)"', r_page.text, re.I)
            if m:
                csrf_val = m.group(1)
        except Exception:
            pass

        url_export = self._url(f"/cgi-bin/exportfile/printer/config/secure/{tipo}")
        try:
            resp = self.session.post(
                url_export,
                data={"csrf_token": csrf_val},
                timeout=30,
            )
            resp.raise_for_status()
            return resp.content
        except Exception as erro:
            raise EWSClientError(f"Não foi possível exportar {tipo}: {erro}") from erro

    def importar_ucf_bytes(
        self,
        conteudo: bytes,
        nome_arquivo: str = "patch.ucf",
        endpoint: str = "importsettings.html",
    ) -> Dict[str, str]:
        """
        Importa um conteúdo .ucf em memória (ex.: mini-UCF de 1 linha) para a impressora
        via endpoint oficial /cgi-bin/dynamic/printer/config/secure/<endpoint>.
        """
        url = self._url(f"/cgi-bin/dynamic/printer/config/secure/{endpoint}")
        csrf_val = ""
        try:
            r_get = self.session.get(url, timeout=self.timeout)
            m = re.search(r'name="csrf_token"\s+value="([^"]*)"', r_get.text, re.I)
            if m:
                csrf_val = m.group(1)
        except Exception:
            pass

        files = {
            "input_file": (nome_arquivo, conteudo, "application/octet-stream"),
        }
        data = {"csrf_token": csrf_val}
        try:
            resp = self.session.post(url, files=files, data=data, timeout=60)
            resp.raise_for_status()
            texto_limpo = re.sub(r"<[^>]+>", " ", resp.text)
            texto_limpo = re.sub(r"\s+", " ", texto_limpo).strip()
            return {
                "url": url,
                "status_code": str(resp.status_code),
                "arquivo": nome_arquivo,
                "resposta": texto_limpo[:240],
            }
        except Exception as erro:
            raise EWSClientError(f"Falha ao importar {nome_arquivo}: {erro}") from erro

    def ler_pagina_texto(self, caminho: str) -> str:
        """
        Realiza um HTTP/HTTPS GET somente-leitura (com suporte a autenticação)
        em um endpoint EWS/SE e retorna o conteúdo textual decodificado.
        """
        try:
            resp = self._get_com_auth(caminho)
            return self._decodificar(resp)
        except EWSClientError:
            raise
        except Exception as erro:
            raise EWSClientError(f"Falha ao ler {self._url(caminho)}: {erro}") from erro

    def importar_configuracao_ucf(self, caminho_ucf: str, endpoint: str = "importsettings.html") -> Dict[str, str]:
        """
        Importa um arquivo .ucf ou .xml de configuração/atalhos para a impressora.
        """
        arq = Path(caminho_ucf)
        if not arq.is_file():
            raise EWSClientError(f"Arquivo não encontrado: {arq}")
        return self.importar_ucf_bytes(arq.read_bytes(), nome_arquivo=arq.name, endpoint=endpoint)

    def enviar_firmware_http(self, caminho_fls: str) -> Dict[str, str]:
        """
        Envia arquivo de atualização de firmware (.fls / .bin) pelo endpoint HTTP
        oficial do EWS (/cgi-bin/postpf/cgi-bin/dynamicpf/pf/config/gen/code_update.html).
        """
        arq = Path(caminho_fls)
        if not arq.is_file():
            raise EWSClientError(f"Arquivo de firmware não encontrado: {arq}")

        url = self._url("/cgi-bin/postpf/cgi-bin/dynamicpf/pf/config/gen/code_update.html")
        with open(arq, "rb") as fp:
            files = {"code_update": (arq.name, fp, "application/octet-stream")}
            try:
                resp = self.session.post(url, files=files, timeout=300)
                resp.raise_for_status()
                return {"url": url, "status_code": str(resp.status_code), "arquivo": arq.name}
            except Exception as erro:
                raise EWSClientError(f"Erro no envio HTTP de firmware: {erro}") from erro

    def _enviar_reset(self, pagina: str, dados: Dict[str, str]) -> Dict[str, str]:
        """
        Abre a página, confere se o formulário é o esperado e envia `dados` uma única vez.
        A impressora pode reiniciar sem responder: nesse caso status_code volta "sem resposta".
        """
        caminho = f"/cgi-bin/dynamic/printer/config/secure/{pagina}"
        try:
            resp = self._get_com_auth(caminho)
        except EWSClientError:
            raise
        except Exception as erro:
            raise EWSClientError(f"Não foi possível abrir {pagina}. Nada foi enviado: {erro}") from erro

        html = self._decodificar(resp)
        parser = _EWSHTMLFormParser()
        parser.feed(html)
        faltando = [n for n in dados if n not in parser.mapa_valores]
        opcao = dados.get("option")
        if opcao and not re.search(rf'<option\b[^>]*value="{re.escape(opcao)}"', html, re.IGNORECASE):
            faltando.append(f"option={opcao}")
        if not parser.form_found or faltando or parser.method != "POST":
            raise EWSClientError(
                f"O formulário de {pagina} desta impressora é diferente do conhecido. Nada foi enviado."
            )

        url = urljoin(resp.url, parser.action or caminho)
        saida = {"url": url, "status_code": "sem resposta"}
        try:
            r = self.session.post(url, data=dados, timeout=self.timeout)
        except requests.exceptions.ConnectTimeout as erro:
            raise EWSClientError("A impressora não aceitou a conexão. O reset não foi enviado.") from erro
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            return saida
        if self._eh_tela_login(self._decodificar(r), r):
            raise EWSClientError("A impressora pediu login e recusou o reset.")
        if r.status_code >= 400:
            raise EWSClientError(f"A impressora recusou o reset (HTTP {r.status_code}).")
        saida["status_code"] = str(r.status_code)
        return saida

    def restaurar_padroes_fabrica(self, escopo: str = "base") -> Dict[str, str]:
        """escopo: 'base' (definições da impressora), 'network' (rede) ou 'les' (apps)."""
        return {**self._enviar_reset("restore_factory_settings.html", {"option": escopo}), "escopo": escopo}

    def apagar_memoria_nvram(self) -> Dict[str, str]:
        """Apaga a memória da impressora: definições, apps e trabalhos."""
        return self._enviar_reset("erase_printer_memory.html", {"confirm": "confirm"})

    def apagar_fora_de_servico_wipe(self) -> Dict[str, str]:
        """
        Apagar fora de serviço, só a memória. O disco (option_pdw) fica de fora de
        propósito: vem marcado na página e leva de 4 a 16 horas.
        """
        return self._enviar_reset(
            "memwipe.html", {"option_css": "ENABLED", "option_pdw_type": "SINGLE", "confirm": "confirm"}
        )

    def ler_contador_manutencao(self) -> Dict[str, object]:
        """Páginas desde o último reset do contador de manutenção (só leitura, cerca de 10 s)."""
        texto = self._decodificar(self._get_com_auth("/cgi-bin/sysdebugdata"))
        valor = re.search(r"NVMAINTCT=(\d+)", texto)
        serial = re.search(r"Printer Serial Number:\s*(\S+)", texto)
        if not valor or not serial:
            raise EWSClientError("Esta impressora não informa o contador de manutenção pela rede.")
        return {"valor": int(valor.group(1)), "serial": serial.group(1)}

    def ler_data_apagamento(self) -> str:
        """Data do último apagamento da memória, mostrada na página memwipe.html."""
        html = self._decodificar(self._get_com_auth("/cgi-bin/dynamic/printer/config/secure/memwipe.html"))
        datas = re.findall(r"<TD WIDTH=250>.*?</TD>\s*<TD>(.*?)</TD>", html, re.IGNORECASE | re.DOTALL)
        return datas[0].strip() if datas else ""
