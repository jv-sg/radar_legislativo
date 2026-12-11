# Radar Legislativo

Pipeline de dados que coleta, valida, organiza e enriquece com IA os dados públicos da [API de Dados Abertos da Câmara dos Deputados](https://dadosabertos.camara.leg.br/swagger/api.html): deputados, partidos, proposições, votações e despesas da cota parlamentar. Toda segunda-feira, um workflow no n8n envia por e-mail os cinco destaques da semana anterior a quem se cadastrou num formulário.

![Boletim semanal recebido por e-mail](n8n/resultado_e-mail.png)

## O problema

Projeto Integrador da Pós Xperiun. O cenário é a **Bússola Pública**, uma consultoria fictícia de inteligência legislativa. Dois analistas leem o site da Câmara o dia inteiro para montar um relatório semanal, e isso não escala:

| Gargalo | Como o projeto responde |
|---|---|
| Não existe base de dados nem histórico | PostgreSQL no Supabase, com carga que pode ser repetida sem duplicar |
| Cada analista classifica os temas do seu jeito | Classificação por embeddings, com uma lista única de 14 temas |
| Os alertas dependem da memória do analista | Boletim semanal automático por e-mail, com cadastro dos leitores por formulário (n8n) |
| Nenhum indicador é medido | Tabelas fato e dimensão prontas para consulta em SQL |

## Status

Situação conferida em 11/12/2026.

| Etapa | Situação | Onde |
|---|---|---|
| 1. Exploração da API | ✅ Concluída | `src/01_exploracao_api.ipynb` |
| 2. Extração com Python | ✅ Concluída | `src/02_extracao_v_1.ipynb` |
| 3. Transformação com Pandas e carga no PostgreSQL | ✅ Concluída | `src/03_tratamento_da_base_bruta.ipynb`, `src/04_carga_postgres.ipynb`, `sql/` |
| 4. Camada de IA | 🟡 Em andamento: 58% das ementas classificadas, limitado pela cota diária gratuita | `src/05_ia_enriquecimento.py`, `sql/04_camada_ia.txt` |
| 5. Automação com n8n | 🟡 Boletim e formulário testados; falta publicar o workflow | `n8n/boletim-legislativo.json` |

O que falta está em [Pendências](#pendências).

## Arquitetura

```mermaid
flowchart LR
    API[API da Câmara] -->|"requests (Etapa 2)"| RAW[("data/raw<br/>JSON bruto")]
    RAW -->|"Pandas (Etapa 3)"| PAR[("data/normalise<br/>Parquet validado")]
    PAR -.->|linhas reprovadas| REJ[("rejeitados<br/>com motivo")]
    PAR -->|"SQLAlchemy (Etapa 3)"| PG[("PostgreSQL<br/>Supabase + pgvector")]
    PG <-->|"Etapa 4: embeddings,<br/>tema e resumo"| IA[Google Gemini]
    FORM[Formulário de cadastro] -->|n8n| PG
    PG -->|"segunda-feira, 8h"| N8N["n8n (Etapa 5)<br/>ranking + resumo Gemini"]
    N8N --> MAIL[Boletim por e-mail<br/>para cada inscrito]
```

As Etapas 2 a 4 são executadas manualmente. O workflow do n8n lê o banco, mas não faz a ingestão: **rode as Etapas 2 a 4 antes de cada segunda-feira** para o boletim ter dados da semana.

## Como rodar

Pré-requisitos: Python 3.10 ou superior, um projeto no Supabase, uma chave do Google AI Studio e uma conta no n8n.

```bash
git clone https://github.com/jv-sg/radar_legislativo.git
cd radar_legislativo
pip install -r requirements.txt
```

Configure o banco e o `.env` (seção abaixo) e execute em ordem:

1. **`src/01_exploracao_api.ipynb`**: opcional. Documenta a API, as hipóteses e as decisões.
2. **`src/02_extracao_v_1.ipynb`**: ajuste `JANELA_DIAS` (padrão 30; teste antes com 7) e rode tudo. Os JSONs brutos vão para `data/raw/` como `entidade_AAAA-MM-DD_AAAA-MM-DD.json`. A pasta não é versionada, então esta etapa é obrigatória antes da 3. Leva alguns minutos, porque as despesas são consultadas deputado por deputado.
3. **`src/03_tratamento_da_base_bruta.ipynb`**: valida os JSONs e gera um Parquet por tabela em `data/normalise/`. As linhas rejeitadas ficam em `data/normalise/rejeitados/`.
4. **`src/04_carga_postgres.ipynb`**: carrega os Parquet no PostgreSQL. Se a extração avisou sobre falhas, refaça-a antes: a carga substitui os meses de despesas presentes no arquivo.
5. **`src/05_ia_enriquecimento.py`**: camada de IA (ver [Etapa 4](#etapa-4--camada-de-ia)).
6. **`n8n/boletim-legislativo.json`**: boletim semanal (ver [Etapa 5](#etapa-5--boletim-semanal-com-n8n)).

Os notebooks usam caminhos relativos a `src/`. Abra-os pelo Jupyter nessa pasta (`cd src` e `jupyter notebook`).

Para testar sem criar um banco, os Parquet da última execução já estão em `data/normalise/`.

### Configuração do banco (Supabase)

1. Crie um projeto no [Supabase](https://supabase.com).
2. No **SQL Editor**, rode em ordem:
   - `sql/01_criar_tabelas.txt`: tabelas, chaves e índices;
   - `sql/02_seguranca_somente_leitura.txt`: ativa RLS e deixa o acesso público somente leitura;
   - `sql/04_camada_ia.txt`: pgvector, colunas de IA em `proposicoes` e tabelas `ia_temas` e `ia_execucoes`.
3. Copie `.env.example` para `.env` e preencha com os dados de **Connect → Session pooler** e com a chave do [Google AI Studio](https://aistudio.google.com/apikey) em `GEMINI_API_KEY`. O `.env` está no `.gitignore`.
4. Rode `src/04_carga_postgres.ipynb`.
5. Opcional: confira a carga com `sql/03_conferencia.txt`.

A carga pode ser repetida sem duplicar dados:

- tabelas com `id` usam *upsert* (`INSERT ... ON CONFLICT DO UPDATE`);
- `despesas` substitui as competências (`ano`/`mes`) presentes no arquivo;
- tudo roda numa única transação: se algo falhar, nada é gravado.

## Resultado da última carga completa

Janela de 12/11/2026 a 11/12/2026 (30 dias):

| Tabela | Linhas brutas | Linhas válidas | Rejeitadas |
|---|---:|---:|---|
| deputados | 513 | 513 | 0 |
| partidos | 21 | 21 | 0 |
| proposicoes | 8.397 | 2.620 | 5.715 documentos acessórios (fora do escopo) + 62 com ementa nula |
| votacoes | 1.707 | 1.707 | 0 |
| despesas | 8.189 | 8.182 | 3 despesas canceladas por estorno + 4 estornos |

O banco acumula as cargas anteriores. Em 11/12/2026, ele cobria 38 dias (04/11 a 11/12): 3.271 proposições, 2.608 votações e 8.182 despesas.

## Modelo de dados

**Dimensões**

| Tabela | Colunas |
|---|---|
| `deputados` | `id` (PK), `nome`, `sigla_partido`, `id_partido` (FK → partidos), `sigla_uf`, `id_legislatura`, `email`, `url_foto` |
| `partidos` | `id` (PK), `sigla`, `nome` |

**Fatos**

| Tabela | Colunas |
|---|---|
| `proposicoes` | `id` (PK), `sigla_tipo`, `cod_tipo`, `numero`, `ano`, `ementa`, `data_apresentacao` + colunas de IA: `tema_ia`, `tema_similaridade`, `embedding_ementa` (vector 768), `resumo_executivo`, `impacto_empresarial`, `ia_prompt_versao`, `ia_processado_em` |
| `votacoes` | `id` (PK), `data`, `data_hora_registro`, `sigla_orgao`, `descricao`, `aprovacao`, `proposicao_objeto`, `id_proposicao_objeto` (relacionamento lógico com proposicoes, sem FK) |
| `despesas` | `id` (PK gerada no banco), `id_deputado` (FK → deputados), `ano`, `mes`, `tipo_despesa`, `cod_documento`, `tipo_documento`, `cod_tipo_documento`, `data_documento`, `num_documento`, `valor_documento`, `valor_glosa`, `valor_liquido`, `nome_fornecedor`, `cnpj_cpf_fornecedor`, `parcela` |

Relacionamentos: `deputados.id_partido → partidos.id` · `despesas.id_deputado → deputados.id` · `votacoes.id_proposicao_objeto → proposicoes.id`.

Votações podem se referir a proposições apresentadas antes da janela extraída, então nem toda votação tem a proposição correspondente na base.

**Apoio à camada de IA**

| Tabela | Colunas |
|---|---|
| `ia_temas` | `tema` (PK), `descricao`, `embedding`, `atualizado_em` |
| `ia_execucoes` | `id` (PK), `executado_em`, `etapa`, `modelo`, `registros`, `chamadas_api`, `tokens_entrada`, `tokens_saida`, `duracao_seg` |

**Apoio ao boletim**

| Tabela | Colunas |
|---|---|
| `inscritos` | `id` (PK), `nome`, `email` (único), `ativo`, `criado_em` |

A tabela `inscritos` foi criada direto no Supabase e é preenchida pelo formulário do n8n.

## Validações (Etapa 3)

| Validação | Aplicação |
|---|---|
| Campos obrigatórios não nulos | todas as tabelas |
| Datas dentro do range válido | data de apresentação das proposições, data das votações, competência e data do documento das despesas, sempre contra a janela extraída |
| Valores monetários positivos | `valor_documento > 0` nas despesas. Estornos de passagem aérea são casados com a emissão correspondente e os dois saem da tabela, porque a despesa foi cancelada |
| Deduplicação | por `id` nas tabelas com chave. Nas despesas, por todos os campos de negócio |
| Escopo | proposições com `ano = 0` (documentos acessórios) são excluídas |

## Etapa 4 — Camada de IA

O script `src/05_ia_enriquecimento.py` primeiro garante os vetores dos temas e depois trabalha em três passos, todos incrementais:

1. **Embeddings.** Gera o vetor de cada ementa com `gemini-embedding-001` (768 dimensões) e salva no pgvector.
2. **Classificação temática (Caminho A).** Compara cada ementa com a descrição de 14 temas por similaridade de cosseno. Vence o tema mais próximo. Abaixo do limiar (0,08), a proposição fica como `Outros`. Atas, ofícios e similares recebem `Administrativo` sem gastar IA.
3. **Resumo executivo (Caminho B).** Para os tipos normativos (PL, PLP, PEC, MPV, PLV, PDL, PLN e PRC), gera um resumo em três frases e uma nota de impacto empresarial (`alto`, `medio` ou `baixo`).

**Temas:** Saúde · Educação · Tributário · Orçamento e Finanças Públicas · Trabalho e Previdência · Tecnologia e Comunicações · Meio Ambiente · Energia e Mineração · Agropecuária · Segurança Pública e Justiça · Economia, Indústria e Comércio · Infraestrutura e Transportes · Direitos e Cidadania · Política e Administração Pública.

### Como executar

A partir da raiz do projeto:

```bash
python src/05_ia_enriquecimento.py --sem-resumos         # embeddings + temas
python src/05_ia_enriquecimento.py                       # tudo, com 10 resumos (teste)
python src/05_ia_enriquecimento.py --limite-resumos 200  # mais resumos
python src/05_ia_enriquecimento.py --calibrar            # distribuição das similaridades
```

O plano gratuito aceita cerca de 1.000 textos por dia para embeddings. Quando a cota acaba, o script classifica o que já tem vetor e deixa o resto para a próxima execução. Repita o comando nos dias seguintes até zerar as pendências.

### Calibração da similaridade

Todas as ementas usam o mesmo jargão ("Altera a Lei nº..."), o que deixa os vetores muito parecidos. Por isso, o script subtrai o vetor médio das ementas e o dos temas antes de calcular o cosseno. Resultado numa simulação com 1.000 ementas:

| | Cosseno direto | Com centralização |
|---|---:|---:|
| Menor e maior similaridade | 0,71 a 0,86 | 0,04 a 0,42 |
| Ementas em "Política e Administração Pública" | 507 | 74 |
| Temas sem nenhuma ementa | 1 | 0 |

Com o limiar de 0,08, 125 das 1.000 ementas ficam como `Outros`. São principalmente textos sem assunto, como "Requer adição de texto no corpo da lei". A classificação não é perfeita: similaridades próximas do limiar merecem conferência.

### Cobertura em 11/12/2026

| Item | Feito | Total |
|---|---:|---:|
| Vetores dos temas | 14 | 14 |
| Proposições com tema | 2.441 | 3.271 |
| Resumos com o prompt atual (`v2`) | 210 | 879 normativas |

Das 2.441 proposições com tema, 535 são `Administrativo` e 251 ficaram como `Outros`. As 830 ainda sem tema aguardam a cota diária de embeddings. Os resumos cobrem todas as proposições normativas a partir de 02/12/2026.

### Custo medido

As execuções ficam registradas em `ia_execucoes`. Resumos com `gemini-3.5-flash-lite`:

| | 200 resumos (medido) | 669 pendentes (estimado) |
|---|---:|---:|
| Tokens de entrada | 65.509 | ~219 mil |
| Tokens de saída | 22.398 | ~75 mil |
| Tempo | 20 min | ~70 min |

Os embeddings de 900 ementas usaram cerca de 52 mil tokens, em uma chamada por minuto. Todo o processamento foi feito no plano gratuito. Na prática, o limite é a cota diária, e não o preço.

### Prompts

<details>
<summary><b>Resumo executivo</b> (<code>src/05_ia_enriquecimento.py</code>, versão v2)</summary>

Instrução de sistema:

```text
Você é analista de inteligência legislativa da Bússola Pública, consultoria que acompanha o Congresso para empresas, escritórios de advocacia e áreas de Relações Governamentais.
```

Prompt:

```text
Resuma a proposição abaixo para um executivo.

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
Ementa: {ementa}
```

A resposta é um JSON com `resumo` (lista de três frases) e `impacto_empresarial`.

</details>

<details>
<summary><b>Boletim semanal</b> (nó Gemini do n8n)</summary>

```text
Escreva o texto de um destaque para um boletim legislativo lido por empresas, em português do Brasil.

Regras:
- Até duas frases, com no máximo 45 palavras no total.
- Comece pela mudança principal. Diga quem é afetado, se isso estiver claro na ementa.
- Use apenas informações da ementa. O resumo da análise serve de apoio: se divergir da ementa, vale a ementa.
- A medida ainda é um projeto: use "propõe" ou "prevê" e nunca afirme que já virou lei.
- Preserve os termos técnicos e, quando necessário, explique-os em linguagem simples.
- Entregue somente o texto, sem título, lista ou Markdown.

Tipo: {{ $json.sigla_tipo }} {{ $json.numero }}/{{ $json.ano }}
Tema: {{ $json.tema_ia || 'não classificado' }}
Ementa: {{ $json.ementa }}
Resumo da análise: {{ $json.resumo_executivo || 'não disponível' }}
```

</details>

## Etapa 5 — Boletim semanal com n8n

![Workflow no n8n: envio semanal e formulário de cadastro](n8n/exec_boletim.png)

O workflow tem dois fluxos.

**Cadastro.** Um formulário do n8n pede nome e e-mail e grava o inscrito na tabela `inscritos`. Se o e-mail já existir, o cadastro é atualizado em vez de duplicado.

**Envio semanal**, às segundas-feiras, às 8h:

1. **Schedule Trigger:** inicia o fluxo.
2. **Postgres:** busca as proposições normativas apresentadas na semana anterior, de segunda a domingo, e escolhe até cinco.
3. **Gemini:** escreve cada destaque em até duas frases, com base na ementa, no tema e no resumo da Etapa 4.
4. **Code (JavaScript):** monta um único HTML com título, tema, impacto, texto e link para a ficha na Câmara. Se o Gemini falhar, usa o resumo salvo no banco ou a ementa.
5. **Postgres:** lista os inscritos ativos.
6. **Gmail:** envia o boletim para cada inscrito.

A prioridade vem da camada de IA. As palavras-chave da ementa só complementam. Em caso de empate, vem primeiro a proposição mais recente.

| Critério | Pontos |
|---|---:|
| Impacto empresarial alto / médio / baixo | 6 / 3 / 0 |
| Impacto ainda não avaliado pela IA | 1 |
| Tema de interesse das empresas: Tributário, Trabalho e Previdência, Tecnologia e Comunicações, Energia e Mineração ou Economia, Indústria e Comércio | +2 |
| Ementa cita tributos, regulação ou obrigatoriedade | +1 |
| Homenagens, denominações, datas comemorativas e outorgas de rádio | −3 |

### Como executar

1. Crie no Supabase a tabela `inscritos`, com as colunas do [modelo de dados](#modelo-de-dados).
2. Importe o [workflow](n8n/boletim-legislativo.json) no n8n.
3. Configure as credenciais do Postgres, do Gemini e do Gmail.
4. Confirme em **Settings → Timezone** o fuso `America/Sao_Paulo`, que já vem no JSON.
5. Antes do envio, rode as Etapas 2 a 4 para a semana anterior, com `--limite-resumos 200`. Sem proposições no período, o fluxo termina sem enviar e-mail. Sem a Etapa 4, a seleção usa só as palavras-chave.
6. Cadastre o seu e-mail pelo formulário e execute o envio manualmente antes de publicar.

Depois de publicado, o formulário fica em [jhon-squad.app.n8n.cloud/form/662d66e9-8b22-4ff2-b21e-218626362202](https://jhon-squad.app.n8n.cloud/form/662d66e9-8b22-4ff2-b21e-218626362202). O endereço com `form-test` só funciona enquanto o editor do n8n está aguardando um teste.

### Evidência de execução

Em 11/12/2026, o envio de teste selecionou cinco proposições, todas do tema Tributário e com impacto alto, e entregou o boletim ao inscrito cadastrado pelo formulário. O e-mail recebido está no [início desta página](#radar-legislativo), e o workflow, no print acima.

Nessa execução, o nó do Gemini devolveu erro e o boletim usou os resumos da Etapa 4, como previsto. A credencial do Gemini foi trocada em seguida.

## Decisões e por quê

- **Janela de 30 dias, parametrizável.** O desafio pede pelo menos 30 dias e recomenda começar com 7, sem baixar anos de histórico de uma vez.
- **Proposições filtradas pela data de apresentação** (`dataApresentacaoInicio/Fim`). Os filtros `dataInicio/dataFim` olham a tramitação e trazem proposições de décadas atrás (comparação no notebook 01).
- **Documentos acessórios fora do escopo.** A API também devolve como "proposição" pareceres (PRL, PAR), requerimentos de pauta (RPD), emendas e substitutivos. Eles vêm com `ano = 0`, por não terem numeração anual própria. Não são proposições novas e eram cerca de 2/3 dos registros da janela. Excluí-los mantém correto o indicador de proposições por semana e reduz o custo da camada de IA. As linhas excluídas ficam em `data/normalise/rejeitados/proposicoes.parquet`.
- **Consultas divididas por mês calendário**, para nenhuma requisição atravessar a virada de mês ou de ano.
- **JSON bruto salvo antes de transformar.** Se a transformação quebrar, não é preciso chamar a API de novo.
- **Tratamento de erros:** até 3 tentativas com espera crescente. Erros 4xx não são repetidos. Falhas de um bloco não derrubam a extração e aparecem num resumo no fim.
- **Despesas:**
  - `codDocumento = "0"` significa "sem documento" (telefonia), então não serve como chave.
  - O sinal de `valorLiquido` vem inconsistente da API e é padronizado pelo sinal de `valorDocumento`.
- **Nada é descartado em silêncio.** Toda linha rejeitada vai para `data/normalise/rejeitados/` com o motivo.
- **Limitações conhecidas:**
  - A lista de deputados é a dos deputados em exercício, então despesas de quem saiu do mandato na janela ficam de fora.
  - O mês mais recente de despesas fica incompleto por causa do prazo de entrega das notas.
- **Google Gemini no lugar da OpenAI.** O desafio sugere a OpenAI, mas o plano gratuito do Gemini atende aos dois caminhos da Etapa 4 sem custo.
- **Embeddings para classificar, LLM só para resumir.** A comparação por cosseno aplica sempre o mesmo critério, resolve a inconsistência entre analistas e gasta menos tokens. Com os vetores salvos, mudar um tema ou o limiar não exige reprocessar as ementas.
- **Resumo só para tipos normativos.** São os que criam ou alteram normas. Em atas e ofícios a ementa é só um título, e o LLM tendia a inventar conteúdo.
- **Prompt versionado.** A coluna `ia_prompt_versao` permite refazer só os resumos gerados com um prompt antigo.
- **Boletim semanal por e-mail.** Entre as opções do desafio, é a que substitui diretamente o relatório que a Bússola Pública vende.

## Pendências

- [ ] Concluir embeddings, classificação e resumos da base: faltam 830 ementas e 669 resumos.
- [ ] Publicar o workflow no n8n, para o envio de segunda-feira e o link do formulário funcionarem.
- [ ] Automatizar a ingestão, hoje manual.
- [ ] Aplicar `sql/02_seguranca_somente_leitura.txt` no Supabase: as cinco tabelas principais estão sem a política de leitura.
- [ ] Publicar aqui o link do banco em modo leitura e um print das tabelas.
- [ ] Incluir a apresentação executiva (até 6 slides).

## Estrutura

```
radar_legislativo/
├── data/
│   ├── raw/                                  # JSON bruto da API (não versionado)
│   └── normalise/                            # Parquet validado + rejeitados/
├── n8n/
│   ├── boletim-legislativo.json              # workflow exportado
│   ├── exec_boletim.png                      # workflow: envio e formulário
│   └── resultado_e-mail.png                  # e-mail recebido
├── sql/
│   ├── 01_criar_tabelas.txt
│   ├── 02_seguranca_somente_leitura.txt
│   ├── 03_conferencia.txt
│   └── 04_camada_ia.txt
├── src/
│   ├── 01_exploracao_api.ipynb
│   ├── 02_extracao_v_1.ipynb
│   ├── 03_tratamento_da_base_bruta.ipynb
│   ├── 04_carga_postgres.ipynb
│   └── 05_ia_enriquecimento.py
├── .env.example
└── requirements.txt
```
