# Scripts dos experimentos do artigo

Os manifestos históricos apontam para os checkouts usados pelas buscas originais. Os scripts desta pasta operam sobre esses checkouts e permitem registrar novas saídas em diretórios separados.

## Execução

| Script | Função | Saída |
| --- | --- | --- |
| `chao_campaign_data.py` | Converte o benchmark Chao para o formato do TOP-ICC e registra o inventário. | `maps/chao/official/` e `results/manifests/` no checkout selecionado. |
| `chao_campaign.py` | Monta a grade wide29 com o arquivo de prioridade e os construtores dos jobs. | Manifesto JSON escolhido com `--output`. |
| `chao_campaign_jobs.py` | Despacha os jobs, concilia tentativas e reaproveita conclusões já validadas. | Ledgers junto ao manifesto e diretórios de jobs sob `results/raw/` do checkout de execução. |
| `run_experiment.py` | Chama o solver C++ (`make -C cpp`) e registra uma busca. Por padrão (`--record-mode minimal`) grava só o registro mínimo; `--record-mode full` grava resultado, gráficos e README. `--meta` (JSON ou `@arquivo`) acrescenta campos à identificação. `experiment_record.py` monta o registro. | Padrão: `record.json.gz` (~3 KB; identification, effort, counters, checkpoints, front, definitions) em `--output-dir`. Modo `full`: resultado, logs, gráficos e metadados. |
| `campaign_validate.py` e `campaign_physics.py` | Conferem a factibilidade das soluções gravadas. | `independent-validation.json` ao lado do resultado. |
| `top_cc_baseline/run_top_cc.py` | Executa o binário C++ `top_cc` (`TOP_CC_BIN`, padrão `cpp/build/top_cc`; `make -C cpp build/top_cc`) nos modos TOP-CC-native, TOP-CC-matched e matched reward-only, e grava `run-info.json`, gráficos, README e `reproduce.sh`. | `result.json.gz`, `result_neighborhoods.json` e metadados em `--output-dir`. |
| `prepare_sisr_top.py` e `run_sisr_top.py` | Compilam o SISR-TOP na revisão registrada e executam o baseline. | Binário em `<source-dir>/build/solver` e resultados em `--output-dir`. |

Execute os scripts a partir da raiz do projeto. A variável `TOPICC_CHECKOUT` seleciona o checkout do solver. Use o ambiente Python do solver correspondente. A reprodução da wide29 usa TOP-ICC `d045467`, TOP-CC `63d97df` e SISR-TOP `90e1f7d`. As duas ilustrações usam TOP-ICC `fa9ba074`. Os comandos exatos das buscas originais constam nos manifestos e nos arquivos de reprodução arquivados.

## Figuras

A geração das figuras do artigo usa `scripts/top_icc/core/visualization/visualization.py`. O renderizador lê as tabelas e trajetórias salvas e escreve no diretório indicado por `--output`.
