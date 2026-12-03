-- Rode este script UMA vez no Supabase: SQL Editor > New query > Run.
-- Habilita o pgvector e cria a tabela que guarda os embeddings dos produtos.

create extension if not exists vector;

create table if not exists produtos_vec (
  produto_id    text primary key,          -- _id do produto no MongoDB
  conteudo      text not null,             -- texto que foi transformado em vetor
  embedding     vector(768) not null,      -- embedding gerado pelo Gemini (768 dimensões)
  atualizado_em timestamptz not null default now()
);

-- Índice HNSW para busca aproximada por similaridade de cosseno.
create index if not exists produtos_vec_embedding_idx
  on produtos_vec using hnsw (embedding vector_cosine_ops);

-- Segurança: bloqueia acesso pela API pública (anon key) do Supabase.
-- O app acessa a tabela direto pelo Postgres (DATABASE_URL), que ignora o RLS.
alter table produtos_vec enable row level security;
