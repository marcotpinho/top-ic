# Scripts dos experimentos do artigo

Os manifestos históricos apontam para os checkouts usados pelas buscas originais. Os scripts desta pasta operam sobre esses checkouts e permitem registrar novas saídas em diretórios separados.

## Execução

| Script | Função | Saída |
| --- | --- | --- |
| `chao_campaign_data.py` | Converte o benchmark Chao para o formato do TOP-ICC e registra o inventário. | `maps/chao/official/` e `results/manifests/` no checkout selecionado. |
| `build_chao_wide_manifest.py` e `chao_campaign.py` | Montam a grade wide29 com o arquivo de prioridade e os construtores dos jobs. | Manifesto JSON escolhido com `--output`. |
| `chao_campaign_jobs.py` e `resume_wide29.py` | Despacham os jobs, conciliam tentativas e reaproveitam conclusões já validadas. | Ledgers junto ao manifesto e diretórios de jobs sob `results/raw/` do checkout de execução. |
| `run_experiment.py` | Chama o solver C++ (`make -C cpp`) e registra uma busca. Por padrão (`--record-mode minimal`) grava só o registro mínimo; `--record-mode full` grava resultado, gráficos e README. `--meta` (JSON ou `@arquivo`) acrescenta campos à identificação. `run_record.py` monta o registro. | Padrão: `record.json.gz` (~3 KB; identification, effort, counters, checkpoints, front, definitions) em `--output-dir`. Modo `full`: resultado, logs, gráficos e metadados. |
| `campaign_validate.py` e `campaign_physics.py` | Conferem a factibilidade das soluções gravadas. | `independent-validation.json` ao lado do resultado. |
| `topcc_baseline/comparison_runner.py` e `topcc_baseline/matched_adapter.py` | Executam TOP-CC-native e TOP-CC-matched com o código do checkout externo. | Resultado e logs em `--output-dir`. |
| `prepare_sisr_top.py` e `run_sisr_top.py` | Compilam o SISR-TOP na revisão registrada e executam o baseline. | Binário em `<source-dir>/build/solver` e resultados em `--output-dir`. |
| `run_illustrative_cases.py` e `verify_illustrative_runs.py` | Preparam as instâncias com orçamentos de 90 m e 465 m, executam as buscas das Figuras 1 e 2 e reavaliam as rotas escolhidas. | Mapas e buscas em `--output`. A auditoria grava um JSON no caminho indicado. |

Execute os scripts a partir da raiz do projeto. A variável `TOPICC_CHECKOUT` seleciona o checkout do solver, e `TOPCC_RERUN_ROOT` seleciona o checkout do TOP-CC. Use o ambiente Python do solver correspondente. A reprodução da wide29 usa TOP-ICC `d045467`, TOP-CC `63d97df` e SISR-TOP `90e1f7d`. As duas ilustrações usam TOP-ICC `fa9ba074`. Os comandos exatos das buscas originais constam nos manifestos e nos arquivos de reprodução arquivados.

## Análise

```sh
.venv/bin/python src/scripts/analyze_paper.py \
  --analyses audit sisr \
  --output results/analysis/paper-reproduction
```

O comando lê o recorte de `results/analysis/paper-refresh-20261212/` por padrão. Use `--snapshot` para outro diretório com os quatro arquivos do recorte e `--checkout` para selecionar a localização do checkout histórico. O destino de `--output` é um novo diretório. Sem `--analyses`, o comando executa os grupos abaixo.

| Grupo | Análise | Saída relativa ao destino |
| --- | --- | --- |
| `audit` | Identidade do recorte e conferência independente dos pares de recompensa. | `verified-cohort.json` e `independent-reward-pairs.json` |
| `reward-length` | Recompensa e comprimento de rota por raio e regime. | `E1/` |
| `deadline-coverage` | Recompensa por prazo, ganhos C3–C0, retenção das rotas Off e cobertura espacial. | `extended/` |
| `planning-filter` | Planejamento direto versus filtragem de rotas salvas. | `planning/` |
| `sisr` | Comparação Off–SISR, replay, checkpoints e tarefas alcançáveis. | `sisr-losses/` |
| `topcc` | Recompensa, hipervolume e checkpoints contra TOP-CC. | `E3/` e `e3-checkpoints/` |
| `relay` | Comparação das três políticas de relay sobre as mesmas trajetórias. | `relay/` |
| `free-waypoints` | Replay e agregação da remoção de free waypoints nas rotas salvas. | `tables/free-waypoints/` |

As entradas incluem `manifest.json`, `ledger.json`, `validated_jobs.json`, `inventory.csv`, os resultados brutos e os caches históricos usados nas análises do artigo. O hull lê `extended/team_hull_legacy_matched.csv` no recorte. O planejamento lê `results/analysis/paper131-age-planning/`, o replay de relay lê `results/analysis/paper-current/tables/E4/replay_entries.csv` e o replay de waypoints lê `results/analysis/paper-20261208-114839/tables/free-waypoints/runs.csv` no checkout histórico. Os replays que recalculam a dinâmica usam o solver `d045467`.

A geração das figuras do artigo usa `src/core/visualization/visualization.py`. O renderizador lê as tabelas e trajetórias salvas e escreve no diretório indicado por `--output`.
