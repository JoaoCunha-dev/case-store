# Case Store (Python/Flask): Banco de Dados Vetorial + RAG

Loja virtual de acessórios para celular com um **assistente de compras** que responde perguntas em linguagem natural usando **busca semântica** (banco vetorial) e **RAG** (Geração Aumentada por Recuperação). Projeto da disciplina Projeto de Banco de Dados.

## Objetivo
Permitir que o cliente descreva o que procura (ex.: "capa resistente para iPhone 15, fina e transparente") e receba uma recomendação baseada **apenas nos produtos cadastrados na loja**, mesmo quando as palavras da pergunta não aparecem na descrição.

## Bancos de dados

| Banco | Uso |
|---|---|
| Supabase (PostgreSQL) | Login do administrador **e banco vetorial (extensão pgvector)** com os embeddings dos produtos |
| MongoDB Atlas | Cadastro e armazenamento dos produtos |
| Redis (Upstash) | Cache do catálogo (60s, invalidado ao cadastrar) e produtos vistos recentemente |

## Como o RAG funciona

```mermaid
flowchart LR
  A[Admin cadastra produto] --> B[MongoDB]
  A --> C[Gemini: embedding do produto]
  C --> D[(pgvector: produtos_vec)]
  E[Pergunta do cliente] --> F[Gemini: embedding da pergunta]
  F --> G[Busca por similaridade de cosseno]
  D --> G
  G --> H[Top 4 produtos = contexto]
  H --> I[Gemini gera a resposta usando só o contexto]
  I --> J[Chat na loja]
```

1. **Indexação:** ao cadastrar um produto, o texto (nome, categoria, descrição e preço) vira um vetor de 768 dimensões (`gemini-embedding-001`) e é salvo na tabela `produtos_vec` do Supabase.
2. **Recuperação:** a pergunta do cliente também vira vetor e o pgvector retorna os produtos mais próximos (operador `<=>`, distância de cosseno, índice HNSW).
3. **Geração:** os produtos recuperados entram no prompt como contexto, e o Gemini responde só com base neles. Se nada servir, ele diz que não encontrou.
4. **Interface:** o chat mostra a resposta e os produtos recuperados com o percentual de similaridade.

Arquivos principais: `rag.py` (embeddings, busca e geração), `app.py` (endpoint `POST /api/chat`), `sql/pgvector.sql` (tabela e índice), `static/loja.js` (chat).

## Tecnologias
Python, Flask, MongoDB Atlas, Redis (Upstash), Supabase com pgvector, Gemini API (`google-genai`), psycopg 3, **n8n** (automação, bônus).

## Configuração
1. **Supabase:** Authentication > Users > Add user (e-mail/senha, "Auto confirm"). Copie URL e anon key (Project Settings > API).
2. **Banco vetorial:** no Supabase, abra SQL Editor, cole o conteúdo de `sql/pgvector.sql` e execute. Depois, em Connect > Connection string, copie a string do **Session pooler** para `DATABASE_URL` (troque `[YOUR-PASSWORD]` pela senha do banco).
3. **MongoDB Atlas:** cluster gratuito, usuário de banco e IP liberado em Network Access. A coleção `produtos` nasce no primeiro cadastro.
4. **Upstash:** crie um banco Redis e copie a URL `rediss://...`.
5. **Gemini:** gere uma chave em https://aistudio.google.com/apikey e coloque em `GEMINI_API_KEY`.
6. `cp .env.example .env` e preencha (`ADMIN_EMAIL` = e-mail do admin; `WHATSAPP` = DDI+DDD+número, só dígitos; `N8N_TOKEN` = qualquer texto longo).

## Executar
```
python -m venv venv
venv\Scripts\activate        # Windows  (Linux/Mac: source venv/bin/activate)
pip install -r requirements.txt
python app.py
```
Abra http://localhost:5000 (catálogo e assistente) e http://localhost:5000/login (admin).

Se já existem produtos cadastrados antes do RAG, indexe-os uma vez: `python reindexar.py` (ou o botão **Reindexar produtos** no painel admin).

## Automação com n8n (bônus)
O workflow `n8n/reindexar-workflow.json` chama `POST /api/reindexar` (protegido pelo cabeçalho `X-API-Token`) a cada hora ou manualmente, mantendo o banco vetorial sincronizado com o catálogo do MongoDB.
1. Rode o n8n local: `npx n8n` (abre em http://localhost:5678).
2. Workflows > Import from file > `n8n/reindexar-workflow.json`.
3. No nó "Reindexar produtos", troque `COLE_AQUI_O_VALOR_DE_N8N_TOKEN` pelo valor de `N8N_TOKEN` do seu `.env`.
4. Clique em **Execute workflow** (o app Flask precisa estar rodando).

## Exemplos de perguntas
- "Preciso de uma capa fina e transparente para iPhone 15"
- "Algo para carregar o celular no carro"
- "Película que não deixe marcas de dedo"
