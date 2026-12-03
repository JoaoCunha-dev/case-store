"""RAG da Case Store.

Fluxo:
  produto -> embedding (Gemini) -> banco vetorial (Supabase/pgvector)
  pergunta -> embedding -> busca por similaridade -> contexto -> resposta (Gemini)
"""
import os

import psycopg
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pgvector import Vector
from pgvector.psycopg import register_vector

load_dotenv()

DIM = 768  # precisa ser igual ao vector(768) de sql/pgvector.sql
EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
CHAT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
TOP_K = int(os.getenv("RAG_TOP_K", "4"))

SYSTEM = (
    "Você é o assistente de compras de uma loja de acessórios para celular. "
    "Responda em português do Brasil, de forma curta e amigável. "
    "Use SOMENTE os produtos do CONTEXTO; não invente produtos, preços nem características. "
    "Ao recomendar, cite o nome e o preço exatos e explique em uma frase por que combina com o pedido. "
    "Se nenhum produto do contexto atender ao pedido, diga isso com clareza e sugira reformular a pergunta."
)

_client = None


def _gemini():
    global _client
    if _client is None:
        _client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    return _client


def _db():
    # prepare_threshold=None: compatível com o pooler do Supabase (pgbouncer).
    conn = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, prepare_threshold=None)
    register_vector(conn)
    return conn


def embed(textos, tarefa):
    """Transforma textos em vetores. tarefa: RETRIEVAL_DOCUMENT (produtos) ou RETRIEVAL_QUERY (perguntas)."""
    vetores = []
    for i in range(0, len(textos), 50):
        resp = _gemini().models.embed_content(
            model=EMBED_MODEL,
            contents=textos[i:i + 50],
            config=types.EmbedContentConfig(task_type=tarefa, output_dimensionality=DIM),
        )
        vetores += [e.values for e in resp.embeddings]
    return vetores


def texto_produto(p):
    partes = [f"Produto: {p.get('nome', '')}"]
    if p.get("categoria"):
        partes.append(f"Categoria: {p['categoria']}")
    if p.get("descricao"):
        partes.append(f"Descrição: {p['descricao']}")
    partes.append(f"Preço: R$ {float(p.get('preco', 0)):.2f}")
    return ". ".join(partes)


def indexar_lista(produtos, sincronizar=False):
    """Gera os embeddings e grava/atualiza no banco vetorial.
    sincronizar=True também apaga do banco vetorial o que não existe mais no catálogo."""
    with _db() as conn:
        if produtos:
            textos = [texto_produto(p) for p in produtos]
            vetores = embed(textos, "RETRIEVAL_DOCUMENT")
            for p, t, v in zip(produtos, textos, vetores):
                conn.execute(
                    """INSERT INTO produtos_vec (produto_id, conteudo, embedding)
                       VALUES (%s, %s, %s)
                       ON CONFLICT (produto_id) DO UPDATE
                       SET conteudo = EXCLUDED.conteudo, embedding = EXCLUDED.embedding, atualizado_em = now()""",
                    (p["_id"], t, Vector(v)),
                )
        if sincronizar:
            ids = [p["_id"] for p in produtos]
            if ids:
                conn.execute("DELETE FROM produtos_vec WHERE produto_id <> ALL(%s)", (ids,))
            else:
                conn.execute("DELETE FROM produtos_vec")
    return len(produtos)


def remover(produto_id):
    with _db() as conn:
        conn.execute("DELETE FROM produtos_vec WHERE produto_id = %s", (produto_id,))


def buscar(pergunta, k=TOP_K):
    """Busca semântica: os k produtos mais próximos da pergunta (distância de cosseno)."""
    vetor = Vector(embed([pergunta], "RETRIEVAL_QUERY")[0])
    with _db() as conn:
        linhas = conn.execute(
            """SELECT produto_id, conteudo, 1 - (embedding <=> %s) AS similaridade
               FROM produtos_vec ORDER BY embedding <=> %s LIMIT %s""",
            (vetor, vetor, k),
        ).fetchall()
    return [{"produto_id": a, "conteudo": b, "similaridade": float(c)} for a, b, c in linhas]


def responder(pergunta, trechos):
    """Geração aumentada: o Gemini responde usando apenas os trechos recuperados."""
    contexto = "\n".join(f"[{i}] {t['conteudo']}" for i, t in enumerate(trechos, 1))
    prompt = f"CONTEXTO:\n{contexto}\n\nPERGUNTA DO CLIENTE: {pergunta}"
    resp = _gemini().models.generate_content(
        model=CHAT_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(system_instruction=SYSTEM, temperature=0.3),
    )
    return (resp.text or "").strip() or "Não consegui gerar uma resposta agora. Tente reformular a pergunta."
