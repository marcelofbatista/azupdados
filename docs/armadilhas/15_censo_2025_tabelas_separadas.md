# 15 — Censo 2025: o arquivo único virou seis tabelas

**Problema.** Até 2024 o zip do Censo Escolar trazia um único `microdados_ed_basica_<ano>.csv`, com uma
linha por escola e tudo junto (cadastro, infraestrutura, matrículas, turmas, docentes). No Censo 2025
(publicado em julho de 2026, zip `microdados_censo_escolar_2025_.zip`, com um sublinhado a mais no nome)
o INEP dividiu o conteúdo em `Tabela_<Tema>_2025_V2.csv`:

| Tabela | Linhas | Colunas | O que tem |
|---|---|---|---|
| Escola | 214.192 | 290 | cadastro e infraestrutura (todas as situações de funcionamento) |
| Matricula | 178.766 | 263 | `QT_MAT_*` por escola |
| Turma | 178.772 | 218 | `QT_TUR_*` por escola |
| Docente | 178.772 | 184 | `QT_DOC_*` por escola |
| Gestor_Escolar | — | — | gestores |
| Curso_Tecnico | — | — | cursos técnicos |

As quatro primeiras têm uma linha por escola e a chave `CO_ENTIDADE`. O md5 oficial vem num único
`md5_microdados_ed_basica_2025.txt`, uma linha por tabela.

Também saíram do arquivo de escolas: `CO_CEP`, `NO_BAIRRO`, `DS_ENDERECO`, `NU_ENDERECO`,
`DS_COMPLEMENTO`, `NU_DDD`, `NU_TELEFONE` e as meso/microrregiões. **Sem bairro e CEP, a região
administrativa do DF (regra por endereço) não pode ser calculada para 2025.**

**Correção.** `baixar_censo_inep.py` reconhece o layout e extrai as tabelas para
`data/landing/censo_escolar/tabelas_<ano>/`. `make bronze-censo-tabelas ANO=2025` confere o md5 de cada
uma, carrega cada tema em `bronze.censo_escolar_tabela_<tema>_<ano>` e monta
`bronze.censo_escolar_escola_<ano>` = Escola LEFT JOIN Matricula, Turma e Docente por `co_entidade`,
sem repetir as colunas de identificação. O script aborta se algum tema tiver mais de uma linha por
escola (o join multiplicaria matrículas). Com isso a silver une 2025 aos anos anteriores sem mudança.

**Como conferir.** Depois da carga: colunas de 2024 ausentes na linha larga de 2025 (devem sobrar só as
de endereço/contato), e total de matrículas de 2025 contra o número oficial do INEP.
