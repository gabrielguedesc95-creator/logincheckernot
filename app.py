# app.py
import streamlit as st
import requests
import re
import pandas as pd
import time
from datetime import datetime
from urllib.parse import quote, urljoin

# Tenta importar BeautifulSoup; se não houver, usamos fallback por regex
try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except ImportError:
    BeautifulSoup = None
    HAS_BS4 = False

st.set_page_config(page_title="RubinOT - Monitoramento", page_icon="🧭", layout="wide")

# ============================
# Configurações gerais
# ============================
# Domínio do RubinOT (.com.br conforme observado)
BASE_DOMAIN = "https://rubinot.com.br/"
CHAR_URL = BASE_DOMAIN + "?subtopic=characters&name="
GUILD_URL = BASE_DOMAIN + "?subtopic=guilds&name="

# Cabeçalhos para reduzir bloqueios
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": BASE_DOMAIN
}

# Anti-bot: timeout maior, retries e delays
TIMEOUT_SECONDS = 35
MAX_RETRIES = 3
BASE_DELAY_MS = 1500  # ajuste se necessário (ex.: 2000–3000)

# Limiares de status
LIMITE_ATIVO_DIAS = 3
LIMITE_ATENCAO_DIAS = 14

# Regex para "Last login: DD/MM/YYYY, HH:MM:SS"
REGEX_LAST_LOGIN = re.compile(
    r"Last\s*login:\s*([0-9]{2}/[0-9]{2}/[0-9]{4},\s*[0-9]{2}:[0-9]{2}:[0-9]{2})",
    re.IGNORECASE
)

# ============================
# Funções utilitárias
# ============================

def classificar_status(dias_sem_logar: int | None) -> str:
    if dias_sem_logar is None:
        return "Sem dados"
    if dias_sem_logar <= LIMITE_ATIVO_DIAS:
        return "Ativo"
    elif dias_sem_logar <= LIMITE_ATENCAO_DIAS:
        return "Atenção"
    else:
        return "Inativo"

@st.cache_data(ttl=3600)
def _fetch(url: str) -> tuple[int, str]:
    """Faz GET com retries/backoff e retorna (status_code, texto_html)."""
    status = 0
    html = ""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SECONDS)
            status = resp.status_code
            if status == 200:
                html = resp.text
                break
        except Exception:
            status = 0
        # Backoff + jitter entre tentativas
        jitter = int(500 * attempt)
        time.sleep((BASE_DELAY_MS + jitter) / 1000.0)
    return status, html

@st.cache_data(ttl=3600)
def listar_membros_guild(nome_guild: str) -> list[dict]:
    """
    Retorna lista de membros da guild como dicts:
    [{"nick": <nome>, "link": <link_completo_para_personagem>}]
    - Usa BeautifulSoup se disponível; caso contrário, captura via regex os <a> com href de personagem.
    """
    url = GUILD_URL + quote(nome_guild)
    status, html = _fetch(url)
    if status != 200 or not html:
        return []

    membros = []
    if HAS_BS4:
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "subtopic=characters&name=" in href:
                link_abs = urljoin(BASE_DOMAIN, href)
                nick = a.get_text(strip=True)
                if nick:
                    membros.append({"nick": nick, "link": link_abs})
    else:
        # Fallback 1: href com aspas duplas
        for m in re.finditer(r'href="([^"\s]*subtopic=characters&name[^"\s]*)"[^>]*>([^<]+)</a>', html, flags=re.IGNORECASE):
            link_abs = urljoin(BASE_DOMAIN, m.group(1))
            nick = m.group(2).strip()
            if nick:
                membros.append({"nick": nick, "link": link_abs})
        # Fallback 2: href com aspas simples
        if not membros:
            for m in re.finditer(r"href='([^'\s]*subtopic=characters&name[^'\s]*)'[^>]*>([^<]+)</a>", html, flags=re.IGNORECASE):
                link_abs = urljoin(BASE_DOMAIN, m.group(1))
                nick = m.group(2).strip()
                if nick:
                    membros.append({"nick": nick, "link": link_abs})

    # Remove duplicados preservando ordem por nickname
    vistos = set()
    dedup = []
    for m in membros:
        if m["nick"] not in vistos:
            dedup.append(m)
            vistos.add(m["nick"])
    return dedup

@st.cache_data(ttl=3600)
def consultar_last_login(nick: str) -> dict:
    """Consulta página de personagem e extrai 'Last login'."""
    url = CHAR_URL + quote(nick)
    status, html = _fetch(url)
    if status != 200:
        return {"ok": False, "texto": f"Erro HTTP {status}", "data": None, "http": status, "link": url}
    if not html:
        return {"ok": False, "texto": "Sem conteúdo", "data": None, "http": status, "link": url}

    m = REGEX_LAST_LOGIN.search(html)
    if not m:
        return {"ok": False, "texto": "Não encontrado", "data": None, "http": status, "link": url}

    texto = m.group(1).strip()
    # Converte para datetime
    try:
        dt = datetime.strptime(texto, "%d/%m/%Y, %H:%M:%S")
    except Exception:
        dt = None

    return {"ok": True, "texto": texto, "data": dt, "http": status, "link": url}

# ============================
# UI: Consulta por Guild
# ============================
st.title("RubinOT — Monitoramento de Último Login (por Guild)")
st.caption("Informe a **Guild** e gere a tabela com os membros e seus últimos logins.")

col1, col2 = st.columns([2,1])
with col1:
    nome_guild = st.text_input("Nome da Guild", placeholder="Ex.: True Knife")
with col2:
    btn_guild = st.button("Processar Guild")

# Estado de sessão
if "df_result" not in st.session_state:
    st.session_state.df_result = None

# Execução manual via botão
if btn_guild and nome_guild.strip():
    membros = listar_membros_guild(nome_guild.strip())
    if not membros:
        st.warning("Não foi possível obter membros dessa guild (verifique o nome e se a página é pública no domínio .com.br).")
    else:
        registros = []
        for m in membros:
            r = consultar_last_login(m["nick"])
            # atraso leve entre chamadas
            time.sleep((BASE_DELAY_MS + 300) / 1000.0)

            dias = None
            if r["data"] is not None:
                delta = datetime.now() - r["data"]
                dias = max(0, delta.days)
            status_txt = classificar_status(dias)

            registros.append({
                "Jogadores": m["nick"],
                "Link": m["link"],
                "Último login (texto)": r["texto"],
                "Último login (data)": r["data"],
                "Dias sem logar": dias,
                "Status": status_txt
            })
        df = pd.DataFrame(registros)
        st.session_state.df_result = df

# Execução automática via parâmetro ?guild=Nome
params = st.experimental_get_query_params()
if params.get("guild"):
    g = params["guild"][0].strip()
    if g:
        membros = listar_membros_guild(g)
        if membros:
            registros = []
            for m in membros:
                r = consultar_last_login(m["nick"])
                time.sleep((BASE_DELAY_MS + 300) / 1000.0)
                dias = None
                if r["data"] is not None:
                    delta = datetime.now() - r["data"]
                    dias = max(0, delta.days)
                status_txt = classificar_status(dias)
                registros.append({
                    "Jogadores": m["nick"],
                    "Link": m["link"],
                    "Último login (texto)": r["texto"],
                    "Último login (data)": r["data"],
                    "Dias sem logar": dias,
                    "Status": status_txt
                })
            df = pd.DataFrame(registros)
            st.session_state.df_result = df

# Exibição + download
df = st.session_state.df_result
if df is not None and not df.empty:
    st.subheader("Tabela de Monitoramento")
    df_show = df.copy()
    df_show["Último login (data)"] = df_show["Último login (data)"].apply(
        lambda d: d.strftime("%d/%m/%Y %H:%M:%S") if pd.notnull(d) else ""
    )
    st.dataframe(df_show, use_container_width=True)

    st.download_button(
        label="⬇️ Baixar CSV",
        data=df.to_csv(index=False).encode("utf-8"),
        file_name=f"monitoramento_{(params.get('guild',[nome_guild])[0] or 'guild').replace(' ', '_')}.csv",
        mime="text/csv"
    )
else:
    st.info("Informe o **nome da Guild** e clique em **Processar Guild**, ou abra a URL com **?guild=NomeDaGuild** para preencher automaticamente.")

# Endpoint simples para uso externo: /?api=1&name=<nickname>
if params.get("api") and params.get("name"):
    nick = params["name"][0].strip()
    if not nick:
        st.json({"status": "error", "message": "Nickname vazio"})
    else:
        r = consultar_last_login(nick)
        if r["ok"]:
            st.json({"status": "ok", "last_login": r["texto"]})
        else:
            if r["texto"] == "Não encontrado":
                st.json({"status": "not_found"})
            else:
                st.json({"status": "error", "message": r["texto"], "http": r["http"]})
