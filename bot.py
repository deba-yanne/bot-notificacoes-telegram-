import json
import os
from pathlib import Path
import re
import sqlite3
import time
from telegram import Update
from telegram.ext import ApplicationBuilder, ContextTypes, MessageHandler, filters

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.getenv("BOT_CONFIG_PATH", BASE_DIR / "config.json"))
PASTA_IMAGENS = BASE_DIR / "imagens"
DB_PATH = BASE_DIR / "fila_capitulos.db"


def carregar_configuracao(caminho: Path) -> dict:
    if not caminho.exists():
        raise FileNotFoundError(
            f"Arquivo de configuração não encontrado em '{caminho}'. "
            "Crie o 'config.json' a partir do 'config.example.json'."
        )
    with caminho.open("r", encoding="utf-8") as f:
        return json.load(f)


CONFIG = carregar_configuracao(CONFIG_PATH)

GRUPO_GERAL_ID = int(CONFIG["grupo_geral_id"])
TOPICO_ATUALIZACOES_ID = int(CONFIG["topico_atualizacoes_id"])
TEMPO_AGRUPAMENTO_SEGUNDOS = int(CONFIG.get("tempo_agrupamento_segundos", 180))
LIMITE_HORAS_POST_ANTIGO = float(CONFIG.get("limite_horas_post_antigo", 12))

MAPA_OBRAS = {
    int(canal_id): dados
    for canal_id, dados in CONFIG.get("mapa_obras", {}).items()
}


# ==============================================================================
# SQLITE: FILA E HISTÓRICO
# ==============================================================================
def conectar_db():
    return sqlite3.connect(DB_PATH, timeout=30.0)


def inicializar_banco():
    with conectar_db() as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS fila_postagens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                canal_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                capitulo INTEGER,
                data_disparo REAL NOT NULL
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS historico_postagens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                canal_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                capitulo INTEGER,
                data_envio REAL NOT NULL,
                UNIQUE(canal_id, capitulo)
            )
            """
        )
        conn.commit()


def capitulo_ja_processado(canal_id: int, message_id: int, capitulo: int | None) -> bool:
    with conectar_db() as conn:
        cursor = conn.cursor()

        cursor.execute(
            "SELECT 1 FROM historico_postagens WHERE canal_id = ? AND message_id = ?",
            (canal_id, message_id),
        )
        if cursor.fetchone():
            return True

        cursor.execute(
            "SELECT 1 FROM fila_postagens WHERE canal_id = ? AND message_id = ?",
            (canal_id, message_id),
        )
        if cursor.fetchone():
            return True

        if capitulo is not None:
            cursor.execute(
                "SELECT 1 FROM historico_postagens WHERE canal_id = ? AND capitulo = ?",
                (canal_id, capitulo),
            )
            if cursor.fetchone():
                return True

            cursor.execute(
                "SELECT 1 FROM fila_postagens WHERE canal_id = ? AND capitulo = ?",
                (canal_id, capitulo),
            )
            if cursor.fetchone():
                return True

    return False


def salvar_capitulo(canal_id: int, message_id: int, capitulo: int | None, data_disparo: float):
    with conectar_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE fila_postagens SET data_disparo = ? WHERE canal_id = ?",
            (data_disparo, canal_id),
        )
        cursor.execute(
            "INSERT INTO fila_postagens (canal_id, message_id, capitulo, data_disparo) VALUES (?, ?, ?, ?)",
            (canal_id, message_id, capitulo, data_disparo),
        )
        conn.commit()


def consolidar_e_limpar_fila(canal_id: int) -> list[int]:
    with conectar_db() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT message_id, capitulo FROM fila_postagens WHERE canal_id = ?",
            (canal_id,),
        )
        registros = cursor.fetchall()
        if not registros:
            return []

        agora = time.time()
        for msg_id, cap in registros:
            cursor.execute(
                """
                INSERT OR IGNORE INTO historico_postagens (canal_id, message_id, capitulo, data_envio)
                VALUES (?, ?, ?, ?)
                """,
                (canal_id, msg_id, cap, agora),
            )

        cursor.execute("DELETE FROM fila_postagens WHERE canal_id = ?", (canal_id,))
        conn.commit()

    return [row[1] for row in registros if row[1] is not None]


def obter_canais_pendentes() -> list[tuple[int, float]]:
    with conectar_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT canal_id, MAX(data_disparo) FROM fila_postagens GROUP BY canal_id")
        return cursor.fetchall()


# ==============================================================================
# FORMATAÇÃO E ENVIO
# ==============================================================================
def formatar_texto_capitulos(lista_caps: list[int]) -> str:
    ordenados = sorted(set(lista_caps))
    if not ordenados:
        return "Capítulo novo disponível! ✅"
    if len(ordenados) == 1:
        return f"Cap. {ordenados[0]} disponível ✅"
    if len(ordenados) == 2:
        return f"Caps. {ordenados[0]} e {ordenados[1]} disponíveis ✅"
    todos_menos_ultimo = ", ".join(str(c) for c in ordenados[:-1])
    return f"Caps. {todos_menos_ultimo} e {ordenados[-1]} disponíveis ✅"


async def enviar_notificacao_agrupada(context: ContextTypes.DEFAULT_TYPE):
    canal_id = context.job.data["canal_id"]
    dados_obra = MAPA_OBRAS.get(canal_id)
    if not dados_obra:
        return

    capitulos = consolidar_e_limpar_fila(canal_id)
    texto_capitulo = formatar_texto_capitulos(capitulos)

    legenda = f"{dados_obra['nome']}\n\n{texto_capitulo}"
    if dados_obra.get("link_telegram"):
        legenda += f"\n\n📍 Canal: {dados_obra['link_telegram']}"
    if dados_obra.get("link_site"):
        legenda += f"\n\n📱 Link: {dados_obra['link_site']}"

    nome_imagem = os.path.basename(dados_obra.get("imagem", ""))
    caminho_imagem = PASTA_IMAGENS / nome_imagem if nome_imagem else None

    try:
        if caminho_imagem and caminho_imagem.exists():
            with caminho_imagem.open("rb") as photo_file:
                await context.bot.send_photo(
                    chat_id=GRUPO_GERAL_ID,
                    message_thread_id=TOPICO_ATUALIZACOES_ID,
                    photo=photo_file,
                    caption=legenda,
                )
        else:
            if caminho_imagem:
                print(f"[AVISO] Imagem não encontrada: {caminho_imagem}")
            await context.bot.send_message(
                chat_id=GRUPO_GERAL_ID,
                message_thread_id=TOPICO_ATUALIZACOES_ID,
                text=legenda,
            )
        print(f"Notificação enviada: {dados_obra['nome']} ({texto_capitulo})")
    except Exception as e:
        print(f"[ERRO] Falha ao enviar notificação de {dados_obra['nome']}: {e}")


# ==============================================================================
# HANDLER PRINCIPAL
# ==============================================================================
async def processar_mensagem_canal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    post = update.channel_post or update.edited_channel_post
    if not post:
        return

    canal_id = post.chat.id
    if canal_id not in MAPA_OBRAS:
        return

    # 1. Filtro de Idade da Mensagem
    timestamp_post = post.date.timestamp()
    idade_segundos = time.time() - timestamp_post
    limite_segundos = LIMITE_HORAS_POST_ANTIGO * 3600

    if idade_segundos > limite_segundos:
        with conectar_db() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT OR IGNORE INTO historico_postagens (canal_id, message_id, capitulo, data_envio)
                VALUES (?, ?, NULL, ?)
                """,
                (canal_id, post.message_id, time.time()),
            )
            conn.commit()
        return

    # 2. Extração do número do capítulo
    texto_post = post.text or post.caption or ""
    nome_arquivo = post.document.file_name if post.document else ""
    conteudo_para_busca = f"{texto_post} {nome_arquivo}"

    match = re.search(
        r"(?:cap[íi]tulo|cap|c)\.?[\s._-]*(\d+)",
        conteudo_para_busca,
        re.IGNORECASE,
    )
    if not match and nome_arquivo:
        match = re.search(r"(?:^|[^\d])(\d{1,4})(?:\.|\s|$)", nome_arquivo)

    capitulo = int(match.group(1)) if match else None

    # 3. Verifica duplicidade
    if capitulo_ja_processado(canal_id, post.message_id, capitulo):
        return

    # 4. Enfileira e reinicia o timer do canal
    horario_disparo = time.time() + TEMPO_AGRUPAMENTO_SEGUNDOS
    salvar_capitulo(canal_id, post.message_id, capitulo, horario_disparo)

    job_name = f"envio_canal_{canal_id}"
    for job in context.job_queue.get_jobs_by_name(job_name):
        job.schedule_removal()

    context.job_queue.run_once(
        callback=enviar_notificacao_agrupada,
        when=TEMPO_AGRUPAMENTO_SEGUNDOS,
        data={"canal_id": canal_id},
        name=job_name,
    )


async def restaurar_agendamentos_pendentes(app):
    pendentes = obter_canais_pendentes()
    agora = time.time()

    for canal_id, data_disparo in pendentes:
        segundos_restantes = max(1, data_disparo - agora)
        job_name = f"envio_canal_{canal_id}"

        app.job_queue.run_once(
            callback=enviar_notificacao_agrupada,
            when=segundos_restantes,
            data={"canal_id": canal_id},
            name=job_name,
        )


if __name__ == "__main__":
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError(
            "Variável de ambiente TELEGRAM_BOT_TOKEN não definida. "
            "Configure o token antes de iniciar o bot."
        )

    inicializar_banco()

    app = (
        ApplicationBuilder()
        .token(token)
        .read_timeout(60)
        .write_timeout(60)
        .connect_timeout(30)
        .pool_timeout(30)
        .post_init(restaurar_agendamentos_pendentes)
        .build()
    )

    app.add_handler(MessageHandler(filters.ChatType.CHANNEL, processar_mensagem_canal))

    print("Bot ligado! Aguardando postagens ou processando buffer inicial...")
    app.run_polling()
