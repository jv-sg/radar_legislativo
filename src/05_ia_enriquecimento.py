import os
import time
import urllib.parse
import numpy as np
import pandas as pd
from dotenv import load_dotenv
from google import genai
from sqlalchemy import create_engine, text

load_dotenv()

# 1. Ligação ao Supabase
user = os.getenv("DB_USER")
password = urllib.parse.quote_plus(os.getenv("DB_PASSWORD", ""))
host = os.getenv("DB_HOST")
port = os.getenv("DB_PORT", "5432")
dbname = os.getenv("DB_NAME", "postgres")
sslmode = os.getenv("DB_SSLMODE", "require")

DATABASE_URL = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{dbname}?sslmode={sslmode}"
engine = create_engine(DATABASE_URL)

# 2. Cliente Google Gemini
api_key = os.getenv("GEMINI_API_KEY")
if not api_key or "sua_chave" in api_key:
    raise ValueError("⚠️ Falta configurar a GEMINI_API_KEY real no ficheiro .env!")

client = genai.Client(api_key=api_key)

def gerar_embedding(texto: str) -> list[float]:
    for tentativa in range(4):
        try:
            resposta = client.models.embed_content(
                model="gemini-embedding-001",
                contents=texto
            )
            return resposta.embeddings[0].values
        except Exception as e:
            if "503" in str(e) or "429" in str(e):
                time.sleep(3 * (tentativa + 1))
            else:
                raise
    raise RuntimeError("Servidor ocupado nos embeddings após várias tentativas.")

def similaridade_cosseno(vec_a: list[float], vec_b: list[float]) -> float:
    a, b = np.array(vec_a), np.array(vec_b)
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))

def classificar_tema(ementa: str, vetores_temas: dict) -> str:
    vetor_ementa = gerar_embedding(ementa)
    melhor_tema = None
    maior_similaridade = -1.0

    for tema, vetor_tema in vetores_temas.items():
        score = similaridade_cosseno(vetor_ementa, vetor_tema)
        if score > maior_similaridade:
            maior_similaridade = score
            melhor_tema = tema

    return melhor_tema

def gerar_resumo_executivo(ementa: str) -> str:
    prompt = f"""
    Atue como um analista de inteligência legislativa da consultoria Bússola Pública.
    Resuma a proposição legislativa abaixo em EXATAMENTE 3 linhas curtas e diretas,
    em linguagem executiva para empresários e tomadores de decisão. Sem introduções.

    Ementa: {ementa}
    """
    modelos = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-3-flash-preview"]
    for tentativa in range(4):
        modelo_atual = modelos[tentativa % len(modelos)]
        try:
            resposta = client.models.generate_content(
                model=modelo_atual,
                contents=prompt
            )
            return resposta.text.strip()
        except Exception as e:
            if "503" in str(e) or "429" in str(e) or "404" in str(e):
                print(f"⏳ Servidor ocupado em {modelo_atual}, a tentar alternativa...")
                time.sleep(3)
            else:
                raise
    raise RuntimeError("Não foi possível gerar o resumo após várias tentativas.")

if __name__ == "__main__":
    print("Gerando vetores de referência para os temas com Gemini...")
    temas_alvo = {
        "Saúde": "Saúde pública, hospitais, medicamentos, SUS, planos de saúde e vigilância sanitária.",
        "Tributário": "Impostos, tributos, isenção fiscal, reforma tributária, receitas e orçamento.",
        "Tecnologia": "Inovação digital, inteligência artificial, internet, telecomunicações e dados.",
        "Educação": "Escolas, universidades, ensino básico, professores, bolsas de estudo e currículo."
    }
    vetores_temas = {tema: gerar_embedding(desc) for tema, desc in temas_alvo.items()}

    print("Buscando proposições pendentes na tabela 'proposicoes'...")
    query = """
        SELECT id, ementa
        FROM proposicoes
        WHERE ementa IS NOT NULL
          AND (tema_ia IS NULL OR resumo_executivo IS NULL)
        LIMIT 30;
    """
    df = pd.read_sql(query, engine)

    if df.empty:
        print("✅ Nenhuma proposição nova para processar!")
    else:
        print(f"Processando {len(df)} proposições com IA...")
        with engine.begin() as conn:
            for _, row in df.iterrows():
                prop_id = int(row["id"])
                ementa = str(row["ementa"])

                tema = classificar_tema(ementa, vetores_temas)
                resumo = gerar_resumo_executivo(ementa)

                update_sql = text("""
                    UPDATE proposicoes
                    SET tema_ia = :tema, resumo_executivo = :resumo
                    WHERE id = :id
                """)
                conn.execute(update_sql, {"tema": tema, "resumo": resumo, "id": prop_id})
                print(f"✅ ID {prop_id} atualizado -> Tema: {tema}")
                time.sleep(1)

        print("🎉 Enriquecimento concluído com sucesso!") 