# Radar Legislativo

Pipeline de engenharia de dados que coleta, valida e organiza dados públicos da [API de Dados Abertos da Câmara dos Deputados](https://dadosabertos.camara.leg.br/swagger/api.html): deputados, partidos, proposições, votações e despesas da cota parlamentar.

Projeto Integrador da Pós Xperiun. O cenário é a **Bússola Pública**, uma consultoria de inteligência legislativa que hoje monta relatórios lendo o site da Câmara à mão: sem base de dados, sem histórico e sem indicadores. O pipeline substitui esse trabalho manual por uma base organizada e atualizável.

## Status

| Etapa | Situação |
|---|---|
| 1. Exploração da API | ✅ `src/01_exploracao_api.ipynb` |
| 2. Extração com Python | ✅ `src/02_extracao_v_1.ipynb` |
| 3. Transformação com Pandas | ✅ `src/03_tratamento_da_base_bruta.ipynb` |
| 3. Carga no PostgreSQL | ⏳ próxima |
| 4. Camada de IA | ⏳ |
| 5. Automação com n8n | ⏳ |

## Arquitetura (até aqui)

```
API Câmara ──requests──▶ data/raw/*.json ──pandas──▶ data/normalise/*.parquet ──▶ (PostgreSQL)
             Etapa 2      JSON bruto       Etapa 3    tabelas validadas
```

## Como rodar

```bash
pip install -r requirements.txt
cd src
jupyter notebook
```

Execute os notebooks em ordem:

1. **`01_exploracao_api.ipynb`**: opcional. Documenta a API, as hipóteses e as decisões.
2. **`02_extracao_v_1.ipynb`**: ajuste `JANELA_DIAS` (padrão 30; teste antes com 7) e rode tudo. Os JSONs brutos são salvos em `data/raw/` como `entidade_AAAA-MM-DD_AAAA-MM-DD.json`.
3. **`03_tratamento_da_base_bruta.ipynb`**: lê todos os arquivos da Etapa 2, valida e gera um Parquet por tabela em `data/normalise/`. As linhas rejeitadas, com o motivo, ficam em `data/normalise/rejeitados/`.

A extração de 30 dias leva alguns minutos, porque as despesas são consultadas deputado por deputado.

## Resultado da última execução (janela 04/11/2026 a 03/12/2026)

| Tabela | Linhas brutas | Linhas válidas | Rejeitadas |
|---|---:|---:|---|
| deputados | 513 | 513 | 0 |
| partidos | 21 | 21 | 0 |
| proposicoes | 8.128 | 8.061 | 67 (ementa nula) |
| votacoes | 2.117 | 2.117 | 0 |
| despesas | 5.177 | 5.177 | 0 (sem estornos na janela) |

## Modelo de dados

**Dimensões**

| Tabela | Colunas |
|---|---|
| `deputados` | `id` (PK), `nome`, `sigla_partido`, `id_partido` (FK → partidos), `sigla_uf`, `id_legislatura`, `email`, `url_foto` |
| `partidos` | `id` (PK), `sigla`, `nome` |

**Fatos**

| Tabela | Colunas |
|---|---|
| `proposicoes` | `id` (PK), `sigla_tipo`, `cod_tipo`, `numero`, `ano`, `ementa`, `data_apresentacao` |
| `votacoes` | `id` (PK), `data`, `data_hora_registro`, `sigla_orgao`, `descricao`, `aprovacao`, `proposicao_objeto`, `id_proposicao_objeto` (FK → proposicoes) |
| `despesas` | `id_deputado` (FK → deputados), `ano`, `mes`, `tipo_despesa`, `cod_documento`, `tipo_documento`, `cod_tipo_documento`, `data_documento`, `num_documento`, `valor_documento`, `valor_glosa`, `valor_liquido`, `nome_fornecedor`, `cnpj_cpf_fornecedor`, `parcela` |

Relacionamentos: `deputados.id_partido → partidos.id` · `despesas.id_deputado → deputados.id` · `votacoes.id_proposicao_objeto → proposicoes.id`.

Votações podem se referir a proposições apresentadas antes da janela extraída, então nem toda votação tem a proposição correspondente na base.

## Validações (Etapa 3)

| Validação | Aplicação |
|---|---|
| Campos obrigatórios não nulos | todas as tabelas |
| Datas dentro do range válido | data de apresentação das proposições, data das votações, competência e data do documento das despesas, sempre contra a janela extraída |
| Valores monetários positivos | `valor_documento > 0` nas despesas. Estornos de passagem aérea são casados com a emissão correspondente e os dois saem da tabela, porque a despesa foi cancelada |
| Deduplicação | por `id` nas tabelas com chave. Nas despesas, por todos os campos de negócio |

## Decisões e por quê

- **Janela de 30 dias, parametrizável.** O desafio pede pelo menos 30 dias e recomenda começar com 7, sem baixar anos de histórico de uma vez.
- **Proposições filtradas pela data de apresentação** (`dataApresentacaoInicio/Fim`). Os filtros `dataInicio/dataFim` olham a tramitação e trazem proposições de décadas atrás (comparação no notebook 01).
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

## Estrutura

```
radar_legislativo/
├── data/
│   ├── raw/            # JSON bruto da API (Etapa 2)
│   └── normalise/      # Parquet validado (Etapa 3) + rejeitados/
├── sql/                # (Etapa 3 — carga no PostgreSQL)
├── src/
│   ├── 01_exploracao_api.ipynb
│   ├── 02_extracao_v_1.ipynb
│   └── 03_tratamento_da_base_bruta.ipynb
└── requirements.txt
```
