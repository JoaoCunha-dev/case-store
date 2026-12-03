import hmac, os, json, uuid
from datetime import datetime, timezone
from functools import wraps

import redis
from bson import ObjectId
from dotenv import load_dotenv
from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for
from pymongo import MongoClient
from supabase import create_client

import rag

load_dotenv()
app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "troque-esta-chave")

# MongoDB: produtos | Redis: cache e recentes | Supabase: login do admin + banco vetorial (pgvector)
produtos = MongoClient(os.environ["MONGODB_URI"])[os.getenv("MONGODB_DB", "loja")]["produtos"]
r = redis.from_url(os.environ["REDIS_URL"], decode_responses=True)
CACHE_KEY = "catalogo:lista"


def listar():
    try:
        cache = r.get(CACHE_KEY)
        if cache:
            return json.loads(cache), "HIT"
    except redis.RedisError:
        pass
    lista = [dict(d, _id=str(d["_id"])) for d in produtos.find().sort("createdAt", -1)]
    try:
        r.set(CACHE_KEY, json.dumps(lista), ex=60)
    except redis.RedisError:
        pass
    return lista, "MISS"


def admin_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not session.get("admin"):
            return redirect(url_for("login"))
        return f(*a, **kw)
    return wrapper


@app.context_processor
def globais():
    return {"loja_nome": os.getenv("LOJA_NOME", "Loja"), "whatsapp": os.getenv("WHATSAPP", "")}


@app.get("/")
def loja():
    return render_template("loja.html")


@app.get("/api/produtos")
def api_produtos():
    lista, status = listar()
    resp = jsonify(lista)
    resp.headers["X-Cache"] = status
    return resp


@app.get("/api/recentes")
def recentes_get():
    sid = session.setdefault("sid", uuid.uuid4().hex)
    return jsonify([json.loads(i) for i in r.lrange(f"recentes:{sid}", 0, 4)])


@app.post("/api/recentes")
def recentes_post():
    sid = session.setdefault("sid", uuid.uuid4().hex)
    p = request.get_json(silent=True) or {}
    if not p.get("_id"):
        return jsonify(erro="Dados inválidos"), 400
    k, v = f"recentes:{sid}", json.dumps(p, sort_keys=True)
    pipe = r.pipeline()
    pipe.lrem(k, 0, v); pipe.lpush(k, v); pipe.ltrim(k, 0, 4); pipe.expire(k, 86400)
    pipe.execute()
    return jsonify(ok=True)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email, senha = request.form["email"].strip(), request.form["senha"]
        try:
            cliente = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
            user = cliente.auth.sign_in_with_password({"email": email, "password": senha}).user
            adm = os.getenv("ADMIN_EMAIL")
            if adm and user.email != adm:
                raise PermissionError
            session["admin"] = user.email
            return redirect(url_for("admin"))
        except Exception:
            flash("E-mail ou senha incorretos.", "err")
    return render_template("login.html")


@app.get("/logout")
def logout():
    session.pop("admin", None)
    return redirect(url_for("login"))


@app.route("/admin", methods=["GET", "POST"])
@admin_required
def admin():
    if request.method == "POST":
        f = request.form
        try:
            preco = float(f["preco"].replace(",", "."))
            assert f["nome"].strip() and preco >= 0
        except Exception:
            flash("Informe nome e preço válidos.", "err")
            return redirect(url_for("admin"))
        doc = {
            "nome": f["nome"].strip(), "descricao": f.get("descricao", ""), "preco": preco,
            "imagem": f.get("imagem", ""), "categoria": f.get("categoria", ""),
            "createdAt": datetime.now(timezone.utc).isoformat(),
        }
        produtos.insert_one(doc)
        r.delete(CACHE_KEY)  # invalida o cache: catálogo atualiza na hora
        try:  # RAG: gera o embedding e grava no banco vetorial
            rag.indexar_lista([dict(doc, _id=str(doc["_id"]))])
            flash("Produto cadastrado e indexado na busca semântica.", "ok")
        except Exception:
            app.logger.exception("Falha ao indexar produto no banco vetorial")
            flash("Produto cadastrado, mas a indexação na busca semântica falhou. Use \"Reindexar produtos\".", "err")
        return redirect(url_for("admin"))
    lista = list(produtos.find().sort("createdAt", -1))
    return render_template("admin.html", lista=lista)


@app.post("/admin/excluir/<pid>")
@admin_required
def excluir(pid):
    if ObjectId.is_valid(pid):
        produtos.delete_one({"_id": ObjectId(pid)})
        r.delete(CACHE_KEY)
        try:
            rag.remover(pid)
        except Exception:
            app.logger.exception("Falha ao remover produto do banco vetorial")
    return redirect(url_for("admin"))


def reindexar_tudo():
    lista = [dict(d, _id=str(d["_id"])) for d in produtos.find()]
    return rag.indexar_lista(lista, sincronizar=True)


@app.post("/admin/reindexar")
@admin_required
def admin_reindexar():
    try:
        flash(f"{reindexar_tudo()} produtos indexados no banco vetorial.", "ok")
    except Exception:
        app.logger.exception("Falha ao reindexar")
        flash("Falha ao reindexar. Confira GEMINI_API_KEY e DATABASE_URL.", "err")
    return redirect(url_for("admin"))


@app.post("/api/reindexar")
def api_reindexar():
    """Usado pelo n8n: autenticado pelo cabeçalho X-API-Token (valor de N8N_TOKEN no .env)."""
    token = os.getenv("N8N_TOKEN", "")
    if not token or not hmac.compare_digest(request.headers.get("X-API-Token", ""), token):
        return jsonify(erro="Não autorizado"), 401
    try:
        return jsonify(ok=True, indexados=reindexar_tudo())
    except Exception:
        app.logger.exception("Falha ao reindexar")
        return jsonify(erro="Falha ao reindexar"), 502


@app.post("/api/chat")
def api_chat():
    """RAG: pergunta -> busca vetorial (pgvector) -> contexto -> resposta do Gemini."""
    pergunta = ((request.get_json(silent=True) or {}).get("pergunta") or "").strip()
    if not pergunta or len(pergunta) > 300:
        return jsonify(erro="Digite uma pergunta de até 300 caracteres."), 400
    try:
        trechos = rag.buscar(pergunta)                       # 1) recuperação por similaridade
        ids = [ObjectId(t["produto_id"]) for t in trechos if ObjectId.is_valid(t["produto_id"])]
        docs = {str(d["_id"]): d for d in produtos.find({"_id": {"$in": ids}})}
        trechos = [t for t in trechos if t["produto_id"] in docs]
        if not trechos:
            return jsonify(resposta="Ainda não há produtos indexados para consulta.", produtos=[])
        resposta = rag.responder(pergunta, trechos)         # 2) geração com o contexto recuperado
    except Exception:
        app.logger.exception("Falha no fluxo RAG")
        return jsonify(erro="O assistente está indisponível no momento. Tente novamente."), 502
    usados = [dict(docs[t["produto_id"]], _id=t["produto_id"], similaridade=round(t["similaridade"], 3))
              for t in trechos]
    return jsonify(resposta=resposta, produtos=usados)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
