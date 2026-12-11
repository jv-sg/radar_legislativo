"""
Radar Legislativo - Etapa 4: camada de IA.

Enriquece a tabela `proposicoes` em três passos. Antes deles, garante os
embeddings dos temas: são poucos e, sem eles, nada é classificado. Por isso
têm prioridade na cota diária.

1. Embeddings (Caminho A): gera o embedding de cada ementa com o Gemini e
   guarda no banco (pgvector). Em lotes de 100 ementas por chamada.
2. Classificação temática (Caminho A): compara cada embedding com os
   embeddings dos temas por similaridade de cosseno. O tema mais parecido
   vence; abaixo do limiar, a proposição fica como "Outros". Como os
   embeddings ficam salvos, mudar a lista de temas ou o limiar não exige
   chamar a API de novo para as proposições.
3. Resumo executivo (Caminho B): para os tipos normativos (PL, PLP, PEC...),
   pede ao LLM um resumo em 3 linhas e uma nota de impacto empresarial.

Cada passo é incremental: só processa o que falta. Chamadas e tokens de cada
execução vão para a tabela `ia_execucoes` (controle de custo).

Pré-requisitos: sql/04_camada_ia.txt aplicado e GEMINI_API_KEY no .env.

Uso (a partir da raiz do projeto):
    python src/05_ia_enriquecimento.py                      # tudo; 10 resumos (teste)
    python src/05_ia_enriquecimento.py --limite-resumos 200 # mais resumos
    python src/05_ia_enriquecimento.py --sem-resumos        # só embeddings + temas
    python src/05_ia_enriquecimento.py --calibrar           # mostra a distribuição das similaridades
"""

import argparse
import os
import time
import urllib.parse

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, text

load_dotenv()

# ---------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------
MODELO_EMBEDDING = "gemini-embedding-001"
DIMENSOES_EMBEDDING = 768  # precisa bater com vector(768) em sql/04_camada_ia.txt
MODELOS_RESUMO = os.getenv(
    "GEMINI_MODELOS_RESUMO", "gemini-3.5-flash-lite,gemini-3.5-flash"
).split(",")
RESUMOS_POR_MINUTO = int(os.getenv("GEMINI_RPM", "10"))  # respeita a cota gratuita
# Na cota gratuita, cada texto de um lote conta como uma requisição, e o limite é
# 100 por minuto. Por isso, um lote de 100 ementas por minuto.
LOTE_EMBEDDINGS = 100
SEGUNDOS_POR_LOTE = float(os.getenv("GEMINI_SEG_POR_LOTE_EMBEDDING", "62"))

# Abaixo deste valor de similaridade, nenhum tema é próximo o suficiente e a
# proposição vira "Outros". Vale para a similaridade centralizada (ver
# carregar_similaridades), calibrada com 1.000 ementas (--calibrar e README).
LIMIAR_OUTROS = float(os.getenv("IA_LIMIAR_OUTROS", "0.08"))

# Versão do prompt de resumo. Ao mudar o prompt, suba a versão: o script
# refaz os resumos gerados com a versão anterior.
VERSAO_PROMPT = "v2"

# Tipos sem conteúdo normativo: a ementa é só um título ("Ata da Sessão nº 187").
# Não vale gastar IA com eles; recebem o tema "Administrativo".
TIPOS_ADMINISTRATIVOS = ("ATA", "DOC", "RPDR", "REL-A")

# Tipos que criam ou alteram normas: são eles que interessam ao cliente e
# recebem resumo executivo. Requerimentos, emendas e indicações ganham tema,
# mas não resumo.
TIPOS_COM_RESUMO = ("PL", "PLP", "PEC", "MPV", "PLV", "PDL", "PLN", "PRC")

# Temas e descrições usadas para gerar o embedding de referência de cada um.
# A descrição lista palavras que aparecem nas ementas daquele tema: quanto
# mais concreta, melhor a separação entre os temas.
TEMAS = {
    "Saúde": "Saúde pública, SUS, hospitais, médicos, enfermagem, medicamentos, vacinas, planos de saúde, "
             "Anvisa, vigilância sanitária, doenças, saúde mental e atendimento a pacientes.",
    "Educação": "Educação, escolas, ensino básico e superior, universidades, professores, alunos, "
                "merenda escolar, bolsas de estudo, Fies, currículo escolar e alfabetização.",
    "Tributário": "Impostos e tributos: IR, ICMS, ISS, IPI, IBS, CBS, contribuições, alíquotas, isenção e "
                  "benefício fiscal, reforma tributária, Simples Nacional e dívida tributária.",
    "Orçamento e Finanças Públicas": "Orçamento da União, LOA, LDO, PPA, crédito extraordinário ou suplementar, "
                                     "emendas parlamentares ao orçamento, gasto público, dívida pública e responsabilidade fiscal.",
    "Trabalho e Previdência": "Trabalho e emprego, CLT, salário mínimo, direitos trabalhistas, jornada, sindicatos, "
                              "FGTS, seguro-desemprego, aposentadoria, INSS e previdência social.",
    "Tecnologia e Comunicações": "Tecnologia, inteligência artificial, internet, dados pessoais, LGPD, plataformas digitais, "
                                 "telecomunicações, radiodifusão, rádio e televisão, outorga de emissoras e inovação.",
    "Meio Ambiente": "Meio ambiente, desmatamento, Amazônia, clima, emissões de carbono, licenciamento ambiental, "
                     "resíduos sólidos, saneamento básico, recursos hídricos e proteção animal.",
    "Energia e Mineração": "Energia elétrica, tarifas de energia, petróleo, gás natural, combustíveis, biocombustíveis, "
                           "energia solar e eólica, mineração e setor elétrico.",
    "Agropecuária": "Agricultura, pecuária, agronegócio, crédito rural, produtores rurais, defensivos agrícolas, "
                    "reforma agrária, pesca e abastecimento de alimentos.",
    "Segurança Pública e Justiça": "Segurança pública, polícia, crimes, Código Penal, penas, sistema prisional, armas, "
                                   "violência, crime organizado, processo judicial e Poder Judiciário.",
    "Economia, Indústria e Comércio": "Empresas, indústria, comércio, defesa do consumidor, sistema financeiro, bancos, "
                                      "crédito, concorrência, micro e pequenas empresas e comércio exterior.",
    "Infraestrutura e Transportes": "Infraestrutura, rodovias, ferrovias, portos, aeroportos, transporte público, trânsito, "
                                    "mobilidade urbana, habitação, obras públicas e concessões.",
    "Direitos e Cidadania": "Direitos humanos, mulheres, crianças e adolescentes, idosos, pessoas com deficiência, "
                            "igualdade racial, assistência social, cultura e esporte.",
    "Política e Administração Pública": "Eleições, partidos, Câmara dos Deputados, regimento interno, ética parlamentar, "
                                        "servidores públicos, administração pública, licitações, fiscalização e controle, TCU.",
}

SYSTEM_PROMPT = (
    "Você é analista de inteligência legislativa da Bússola Pública, consultoria que acompanha "
    "o Congresso para empresas, escritórios de advocacia e áreas de Relações Governamentais."
)

PROMPT_RESUMO = """Resuma a proposição abaixo para um executivo.

Regras:
- Exatamente 3 frases curtas: (1) o que a proposição faz; (2) quem é afetado; (3) por que importa para empresas ou o que acompanhar.
- Use somente informações da ementa. Não invente valores, prazos, setores ou efeitos que ela não menciona. Se a ementa não permitir afirmar algo, diga isso diretamente.
- Linguagem clara, sem juridiquês e sem introduções.
- impacto_empresarial:
  "alto" se cria ou altera tributo, obrigação, regulação setorial ou custo para empresas;
  "medio" se afeta um setor de forma indireta ou limitada;
  "baixo" se é homenagem, denominação, outorga de rádio comunitária, crédito orçamentário pontual ou não afeta empresas.

Tipo: {sigla_tipo} {numero}/{ano}
Tema (classificação automática): {tema}
Ementa: {ementa}"""


class ResumoExecutivo(BaseModel):
    resumo: list[str] = Field(description="Exatamente 3 frases curtas.")
    impacto_empresarial: str = Field(description="alto, medio ou baixo")


# ---------------------------------------------------------------------
# Conexões
# ---------------------------------------------------------------------
def criar_engine():
    user = os.getenv("DB_USER")
    password = urllib.parse.quote_plus(os.getenv("DB_PASSWORD", ""))
    host = os.getenv("DB_HOST")
    port = os.getenv("DB_PORT", "5432")
    dbname = os.getenv("DB_NAME", "postgres")
    sslmode = os.getenv("DB_SSLMODE", "require")
    url = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{dbname}?sslmode={sslmode}"
    return create_engine(url)


def criar_cliente_gemini():
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or "sua_chave" in api_key:
        raise ValueError("Configure a GEMINI_API_KEY no arquivo .env (modelo em .env.example).")
    return genai.Client(api_key=api_key)


def registrar_execucao(engine, etapa, modelo, registros, chamadas, tokens_in, tokens_out, inicio):
    if chamadas == 0:
        return
    with engine.begin() as conn:
        conn.execute(
            text("""
                INSERT INTO ia_execucoes
                    (etapa, modelo, registros, chamadas_api, tokens_entrada, tokens_saida, duracao_seg)
                VALUES (:etapa, :modelo, :registros, :chamadas, :tin, :tout, :dur)
            """),
            {"etapa": etapa, "modelo": modelo, "registros": registros, "chamadas": chamadas,
             "tin": tokens_in, "tout": tokens_out, "dur": round(time.time() - inicio, 1)},
        )


def erro_temporario(e: Exception) -> bool:
    msg = str(e)
    return any(codigo in msg for codigo in ("429", "500", "503", "RESOURCE_EXHAUSTED", "UNAVAILABLE"))


class CotaEsgotada(Exception):
    pass


def cota_diaria_esgotada(e: Exception) -> bool:
    # A API identifica a cota como "...PerDay..." (quotaId) ou "per day" (mensagem).
    return "429" in str(e) and "perday" in str(e).lower().replace(" ", "")


# ---------------------------------------------------------------------
# Passo 1: embeddings
# ---------------------------------------------------------------------
def gerar_embeddings(client, textos: list[str]) -> list[list[float]]:
    """Gera embeddings para uma lista de textos numa única chamada, com retry."""
    for tentativa in range(5):
        try:
            resposta = client.models.embed_content(
                model=MODELO_EMBEDDING,
                contents=textos,
                config=types.EmbedContentConfig(
                    task_type="CLASSIFICATION",
                    output_dimensionality=DIMENSOES_EMBEDDING,
                ),
            )
            return [e.values for e in resposta.embeddings]
        except Exception as e:
            if cota_diaria_esgotada(e):
                raise CotaEsgotada("cota diária de embeddings do plano gratuito esgotada.") from e
            if not erro_temporario(e) or tentativa == 4:
                raise
            espera = 30 * (tentativa + 1)
            print(f"  API ocupada nos embeddings ({e.__class__.__name__}); nova tentativa em {espera}s...")
            time.sleep(espera)


def vetor_para_pg(vetor) -> str:
    return "[" + ",".join(f"{v:.7f}" for v in vetor) + "]"


def passo_embeddings(engine, client, limite: int | None):
    df = pd.read_sql(
        text("""
            SELECT id, ementa FROM proposicoes
            WHERE embedding_ementa IS NULL
              AND sigla_tipo NOT IN :admin
            ORDER BY data_apresentacao DESC
        """).bindparams(admin=TIPOS_ADMINISTRATIVOS),
        engine,
    )
    if limite:
        df = df.head(limite)
    print(f"[1/3] Embeddings: {len(df)} ementas pendentes.")
    if df.empty:
        return

    inicio, chamadas, caracteres, feitos = time.time(), 0, 0, 0
    for i in range(0, len(df), LOTE_EMBEDDINGS):
        if i:
            time.sleep(SEGUNDOS_POR_LOTE)  # respeita o limite por minuto da cota gratuita
        lote = df.iloc[i:i + LOTE_EMBEDDINGS]
        textos = lote["ementa"].str.strip().tolist()
        try:
            vetores = gerar_embeddings(client, textos)
        except CotaEsgotada as e:
            print(f"  Interrompido: {e} As {len(df) - feitos} ementas restantes ficam para a próxima execução.")
            break
        chamadas += 1
        caracteres += sum(len(t) for t in textos)
        with engine.begin() as conn:
            conn.execute(
                text("""
                    UPDATE proposicoes p
                    SET embedding_ementa = v.emb::vector
                    FROM unnest(CAST(:ids AS integer[]), CAST(:embs AS text[])) AS v(id, emb)
                    WHERE p.id = v.id
                """),
                {"ids": lote["id"].astype(int).tolist(), "embs": [vetor_para_pg(v) for v in vetores]},
            )
        feitos += len(lote)
        print(f"  {feitos}/{len(df)} ementas")

    # A API de embeddings não devolve contagem de tokens; estimamos ~4 caracteres por token.
    registrar_execucao(engine, "embedding", MODELO_EMBEDDING, feitos, chamadas, caracteres // 4, 0, inicio)


# ---------------------------------------------------------------------
# Passo 2: classificação temática por similaridade de cosseno
# ---------------------------------------------------------------------
def normalizar(matriz: np.ndarray) -> np.ndarray:
    return matriz / np.linalg.norm(matriz, axis=1, keepdims=True)


def centralizar(matriz: np.ndarray) -> np.ndarray:
    """Remove do conjunto o vetor médio, ou seja, o que todos os textos têm em comum."""
    matriz = normalizar(matriz)
    return normalizar(matriz - matriz.mean(axis=0))


def ler_temas(engine) -> dict:
    """Temas salvos em ia_temas cuja descrição continua igual à de TEMAS."""
    salvos = pd.read_sql("SELECT tema, descricao, embedding::text AS emb FROM ia_temas", engine)
    return {
        r.tema: np.fromstring(r.emb.strip("[]"), sep=",")
        for r in salvos.itertuples() if TEMAS.get(r.tema) == r.descricao
    }


def garantir_temas(engine, client):
    """Gera e salva os embeddings dos temas novos ou com descrição alterada."""
    salvos = ler_temas(engine)
    faltando = [t for t in TEMAS if t not in salvos]
    if faltando:
        print(f"[0/3] Temas: gerando embedding de {len(faltando)} temas novos ou alterados.")
        inicio = time.time()
        vetores = gerar_embeddings(client, [TEMAS[t] for t in faltando])
        with engine.begin() as conn:
            for tema, vetor in zip(faltando, vetores):
                conn.execute(
                    text("""
                        INSERT INTO ia_temas (tema, descricao, embedding) VALUES (:t, :d, CAST(:e AS vector))
                        ON CONFLICT (tema) DO UPDATE
                        SET descricao = EXCLUDED.descricao, embedding = EXCLUDED.embedding, atualizado_em = now()
                    """),
                    {"t": tema, "d": TEMAS[tema], "e": vetor_para_pg(vetor)},
                )
        registrar_execucao(engine, "embedding", MODELO_EMBEDDING, len(faltando), 1,
                           sum(len(TEMAS[t]) for t in faltando) // 4, 0, inicio)
        time.sleep(SEGUNDOS_POR_LOTE)  # libera a cota do minuto para o passo seguinte

    with engine.begin() as conn:  # temas removidos do dicionário saem da tabela
        conn.execute(text("DELETE FROM ia_temas WHERE tema NOT IN :temas").bindparams(temas=tuple(TEMAS)))


def carregar_similaridades(engine):
    """Devolve (ids, matriz de similaridade proposições x temas, nomes dos temas).

    Toda ementa tem o mesmo jargão ("Altera a Lei nº..."), o que deixa os vetores muito
    parecidos: sem centralizar, todas as similaridades ficam entre 0,71 e 0,86 e metade
    das ementas cai em "Política e Administração Pública". Por isso, ementas e temas são
    centralizados antes do cálculo do cosseno.
    """
    nomes = list(TEMAS)
    temas = ler_temas(engine)
    vetores_temas = centralizar(np.array([temas[t] for t in nomes]))

    df = pd.read_sql(
        "SELECT id, embedding_ementa::text AS emb FROM proposicoes WHERE embedding_ementa IS NOT NULL",
        engine,
    )
    if df.empty:
        return df["id"], np.empty((0, len(nomes))), nomes
    vetores = centralizar(np.array([np.fromstring(e.strip("[]"), sep=",") for e in df["emb"]]))
    return df["id"], vetores @ vetores_temas.T, nomes


def passo_administrativos(engine):
    """Marca os tipos sem conteúdo normativo. Não usa a API, então não depende da cota."""
    with engine.begin() as conn:
        conn.execute(
            text("""
                UPDATE proposicoes
                SET tema_ia = 'Administrativo', tema_similaridade = NULL, ia_processado_em = now()
                WHERE sigla_tipo IN :admin AND tema_ia IS DISTINCT FROM 'Administrativo'
            """).bindparams(admin=TIPOS_ADMINISTRATIVOS)
        )


def passo_classificacao(engine):
    ids, sims, nomes = carregar_similaridades(engine)
    print(f"[2/3] Classificação: {len(ids)} proposições com embedding, {len(nomes)} temas, limiar {LIMIAR_OUTROS}.")

    if len(ids):
        melhor = sims.argmax(axis=1)
        score = sims.max(axis=1)
        temas = [nomes[m] if s >= LIMIAR_OUTROS else "Outros" for m, s in zip(melhor, score)]
        with engine.begin() as conn:
            conn.execute(
                text("""
                    UPDATE proposicoes p
                    SET tema_ia = v.tema, tema_similaridade = v.sim, ia_processado_em = now()
                    FROM unnest(CAST(:ids AS integer[]), CAST(:temas AS text[]), CAST(:sims AS real[]))
                         AS v(id, tema, sim)
                    WHERE p.id = v.id
                      AND (p.tema_ia IS DISTINCT FROM v.tema OR p.tema_similaridade IS DISTINCT FROM v.sim)
                """),
                {"ids": ids.astype(int).tolist(), "temas": temas, "sims": [round(float(s), 4) for s in score]},
            )

    resumo = pd.read_sql("SELECT tema_ia, count(*) AS n FROM proposicoes GROUP BY 1 ORDER BY 2 DESC", engine)
    print(resumo.to_string(index=False))


def calibrar(engine, client):
    """Mostra a distribuição da similaridade máxima e exemplos para escolher o limiar."""
    garantir_temas(engine, client)
    ids, sims, nomes = carregar_similaridades(engine)
    if not len(ids):
        print("Nenhum embedding no banco. Rode antes sem --calibrar.")
        return
    ementas = pd.read_sql("SELECT id, sigla_tipo, ementa FROM proposicoes", engine).set_index("id")
    df = pd.DataFrame({"id": ids, "score": sims.max(axis=1), "tema": [nomes[m] for m in sims.argmax(axis=1)]})
    df = df.join(ementas, on="id")
    print("Percentis da similaridade máxima:")
    print(df["score"].describe(percentiles=[.05, .1, .25, .5, .75]).round(3).to_string())
    for faixa, sub in df.groupby(pd.cut(df["score"], bins=[-1, .06, .08, .1, .15, 1])):
        print(f"\n--- score em {faixa}: {len(sub)} proposições ---")
        for _, r in sub.sample(min(6, len(sub)), random_state=1).iterrows():
            print(f"  {r.score:.3f} {r.tema:<32} {r.sigla_tipo:<4} {r.ementa[:110]}")


# ---------------------------------------------------------------------
# Passo 3: resumo executivo
# ---------------------------------------------------------------------
def gerar_resumo(client, linha) -> tuple[ResumoExecutivo, str, int, int]:
    prompt = PROMPT_RESUMO.format(
        sigla_tipo=linha.sigla_tipo, numero=linha.numero, ano=linha.ano,
        tema=linha.tema_ia or "não classificado", ementa=linha.ementa.strip(),
    )
    for tentativa in range(6):
        modelo = MODELOS_RESUMO[tentativa % len(MODELOS_RESUMO)].strip()
        try:
            resposta = client.models.generate_content(
                model=modelo,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    temperature=0.2,
                    response_mime_type="application/json",
                    response_schema=ResumoExecutivo,
                ),
            )
            uso = resposta.usage_metadata
            return (resposta.parsed, modelo,
                    (uso.prompt_token_count or 0) if uso else 0,
                    (uso.candidates_token_count or 0) if uso else 0)
        except Exception as e:
            if "404" in str(e):
                continue  # modelo indisponível: tenta o próximo da lista
            if not erro_temporario(e):
                raise
            espera = 15 * (tentativa + 1)
            print(f"  {modelo} ocupado ou sem cota; nova tentativa em {espera}s...")
            time.sleep(espera)
    raise CotaEsgotada("A API não respondeu após várias tentativas (cota esgotada ou modelos indisponíveis; confira GEMINI_MODELOS_RESUMO).")


def formatar_resumo(r: ResumoExecutivo) -> tuple[str, str]:
    frases = [f.strip().lstrip("-•* ").strip() for f in r.resumo if f.strip()][:3]
    impacto = r.impacto_empresarial.strip().lower().replace("é", "e")
    if impacto not in ("alto", "medio", "baixo"):
        impacto = None
    return "\n".join(frases), impacto


def passo_resumos(engine, client, limite: int):
    # Resumos de tipos fora do escopo (gerados pela versão anterior do script) são removidos:
    # a ementa deles é só um título e o LLM acabava inventando conteúdo.
    with engine.begin() as conn:
        apagados = conn.execute(
            text("""
                UPDATE proposicoes
                SET resumo_executivo = NULL, impacto_empresarial = NULL, ia_prompt_versao = NULL
                WHERE sigla_tipo NOT IN :tipos AND resumo_executivo IS NOT NULL
            """).bindparams(tipos=TIPOS_COM_RESUMO)
        ).rowcount
    if apagados:
        print(f"  {apagados} resumos de tipos fora do escopo removidos.")

    df = pd.read_sql(
        text("""
            SELECT id, sigla_tipo, numero, ano, ementa, tema_ia FROM proposicoes
            WHERE sigla_tipo IN :tipos
              AND ia_prompt_versao IS DISTINCT FROM :versao
            ORDER BY data_apresentacao DESC
            LIMIT :limite
        """).bindparams(tipos=TIPOS_COM_RESUMO, versao=VERSAO_PROMPT, limite=limite),
        engine,
    )
    print(f"[3/3] Resumos executivos: processando {len(df)} (limite {limite}).")
    if df.empty:
        return

    inicio, feitos, tokens_in, tokens_out, modelo_usado = time.time(), 0, 0, 0, MODELOS_RESUMO[0]
    intervalo = 60 / RESUMOS_POR_MINUTO
    try:
        for linha in df.itertuples():
            t0 = time.time()
            resultado, modelo_usado, tin, tout = gerar_resumo(client, linha)
            resumo, impacto = formatar_resumo(resultado)
            with engine.begin() as conn:  # grava um a um: se a cota acabar, o que foi feito fica salvo
                conn.execute(
                    text("""
                        UPDATE proposicoes
                        SET resumo_executivo = :resumo, impacto_empresarial = :impacto,
                            ia_prompt_versao = :versao, ia_processado_em = now()
                        WHERE id = :id
                    """),
                    {"resumo": resumo, "impacto": impacto, "versao": VERSAO_PROMPT, "id": int(linha.id)},
                )
            feitos += 1
            tokens_in += tin
            tokens_out += tout
            print(f"  {feitos}/{len(df)} {linha.sigla_tipo} {linha.numero}/{linha.ano} -> impacto {impacto}")
            time.sleep(max(0.0, intervalo - (time.time() - t0)))
    except CotaEsgotada as e:
        print(f"  Interrompido: {e} O restante fica para a próxima execução.")
    finally:
        registrar_execucao(engine, "resumo", modelo_usado, feitos, feitos, tokens_in, tokens_out, inicio)
        if feitos:
            print(f"  Tokens: {tokens_in} de entrada, {tokens_out} de saída "
                  f"(média {tokens_in // feitos} + {tokens_out // feitos} por resumo).")


# ---------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Camada de IA do Radar Legislativo.")
    parser.add_argument("--limite-resumos", type=int, default=10,
                        help="Máximo de resumos nesta execução (padrão 10: teste antes de escalar).")
    parser.add_argument("--limite-embeddings", type=int, default=None,
                        help="Máximo de ementas para gerar embedding (padrão: todas as pendentes).")
    parser.add_argument("--sem-resumos", action="store_true", help="Só embeddings e classificação.")
    parser.add_argument("--calibrar", action="store_true",
                        help="Só mostra a distribuição das similaridades para escolher o limiar.")
    args = parser.parse_args()

    engine = criar_engine()
    client = criar_cliente_gemini()

    if args.calibrar:
        calibrar(engine, client)
        return

    passo_administrativos(engine)
    try:
        garantir_temas(engine, client)  # antes das ementas, que podem esgotar a cota do dia
        passo_embeddings(engine, client, args.limite_embeddings)
        passo_classificacao(engine)
    except CotaEsgotada as e:
        print(f"[1/3 e 2/3] Embeddings e classificação adiados: {e}")
    if not args.sem_resumos:
        passo_resumos(engine, client, args.limite_resumos)
    print("Concluído.")


if __name__ == "__main__":
    main()
