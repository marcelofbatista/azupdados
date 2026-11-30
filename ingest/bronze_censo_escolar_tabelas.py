"""Carga BRONZE do Censo Escolar no layout de tabelas separadas (desde 2025, armadilha 15).

Até 2024 o INEP publicava um único `microdados_ed_basica_<ano>.csv` (uma linha por escola, com
cadastro, infraestrutura, matrículas, turmas e docentes juntos). Em 2025 o mesmo conteúdo veio
dividido em `Tabela_<Tema>_<ano>_v2.csv`, todas com uma linha por escola e a chave CO_ENTIDADE.

Este script:
  1. confere o md5 de cada tabela com o arquivo md5 oficial que vem no zip;
  2. carrega cada tema como está, em `bronze.censo_escolar_tabela_<tema>_<ano>` (fora do padrão censo_escolar_escola_% que a silver une) (todas as colunas TEXT) e em Parquet;
  3. monta `bronze.censo_escolar_escola_<ano>` = Escola LEFT JOIN Matricula, Turma e Docente por
     co_entidade, sem repetir as colunas de identificação. É a mesma "linha larga por escola" dos anos
     anteriores, então a silver (`stg_censo_escolar__escola`) une 2025 sem mudança.
  Gestor_Escolar e Curso_Tecnico ficam só como tabelas próprias (não são uma linha por escola).

O join é feito no Postgres, não em memória: o servidor é compartilhado e as quatro tabelas somam ~450 MB.

Uso:
  python ingest/bronze_censo_escolar_tabelas.py --ano 2025
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import psycopg
from psycopg import sql

import bronze_censo_escolar as bce

ORIGEM = Path("data/landing/censo_escolar")
# temas que entram na linha larga por escola, na ordem de prioridade das colunas repetidas
TEMAS_ESCOLA = ("escola", "matricula", "turma", "docente")
TEMAS_PROPRIOS = ("gestor_escolar", "curso_tecnico")


def md5s_oficiais(ano: int) -> dict[str, str]:
    """Lê md5_microdados_ed_basica_<ano>.txt: linhas '<HASH> *Tabela_X_<ano>_v2.csv'."""
    arqs = sorted((ORIGEM / "md5").glob(f"*{ano}*"))
    oficiais = {}
    for a in arqs:
        for m in re.finditer(r"\b([0-9a-fA-F]{32})\b\s+\*?(\S+\.csv)", a.read_text(errors="ignore")):
            oficiais[m.group(2).lower()] = m.group(1).lower()
    return oficiais


def tema_de(arquivo: Path, ano: int) -> str:
    m = re.match(rf"tabela_([a-z_]+?)_{ano}(_v\d+)?\.csv$", arquivo.name.lower())
    if not m:
        sys.exit(f"nome inesperado: {arquivo.name}")
    return m.group(1)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--ano", required=True, type=int)
    p.add_argument("--sem-parquet", action="store_true")
    args = p.parse_args()
    ano = args.ano

    pasta = ORIGEM / f"tabelas_{ano}"
    arquivos = sorted(pasta.glob("*.csv"))
    if not arquivos:
        sys.exit(f"nenhum CSV em {pasta} — rode antes: make censo-baixar ANO={ano} URL=<link>")
    oficiais = md5s_oficiais(ano)
    print(f"{len(arquivos)} tabelas em {pasta}; {len(oficiais)} md5 oficiais")

    carregadas: dict[str, tuple[str, list[str]]] = {}
    for arq in arquivos:
        tema = tema_de(arq, ano)
        md5 = bce.md5_arquivo(arq)
        oficial = oficiais.get(arq.name.lower())
        md5_ok = None if oficial is None else (oficial == md5)
        if md5_ok is False:
            sys.exit(f"{arq.name}: md5 {md5} NÃO confere com o oficial {oficial}. Abortando.")
        enc_py, enc_pg = bce.detectar_encoding(arq)
        colunas = bce.ler_cabecalho(arq, enc_py)
        if not args.sem_parquet:
            bce.gravar_parquet(arq, colunas, enc_py, ano, nome=f"tabela_{tema}")
        tabela, linhas = bce.carregar_postgres(arq, colunas, enc_pg, ano, tabela=f"bronze.censo_escolar_tabela_{tema}_{ano}")
        bce.registrar_carga(ano, arq.name, md5, md5_ok, tabela, linhas, len(colunas))
        carregadas[tema] = (tabela, colunas)
        print(f"  {tema:15s} md5 {'ok' if md5_ok else 'n/d'}  {linhas:>8,} linhas × {len(colunas)} colunas → {tabela}")

    faltam = [t for t in TEMAS_ESCOLA if t not in carregadas]
    if faltam:
        sys.exit(f"faltam temas para a linha por escola: {faltam}")

    with psycopg.connect(bce.conninfo_pg()) as conn, conn.cursor() as cur:
        # cada tema precisa ter uma linha por escola, senão o join multiplica linhas
        for tema in TEMAS_ESCOLA:
            t = carregadas[tema][0]
            cur.execute(f"SELECT count(*), count(DISTINCT co_entidade) FROM {t}")
            n, d = cur.fetchone()
            if n != d:
                sys.exit(f"{t}: {n} linhas para {d} escolas — não é uma linha por escola. Abortando o join.")

        vistas: set[str] = set()
        selecao = []
        for i, tema in enumerate(TEMAS_ESCOLA):
            alias = f"t{i}"
            for c in carregadas[tema][1]:
                if c in vistas:
                    continue
                vistas.add(c)
                selecao.append(sql.SQL("{}.{}").format(sql.Identifier(alias), sql.Identifier(c)))
        if len(selecao) > 1600:
            sys.exit(f"{len(selecao)} colunas passam do limite do Postgres (1600)")

        destino = f"bronze.censo_escolar_escola_{ano}"
        juncoes = sql.SQL(" ").join(
            sql.SQL("LEFT JOIN {} {} USING (co_entidade)").format(sql.SQL(carregadas[t][0]), sql.Identifier(f"t{i}"))
            for i, t in enumerate(TEMAS_ESCOLA) if i > 0
        )
        cur.execute(f"DROP TABLE IF EXISTS {destino} CASCADE")
        cur.execute(sql.SQL("CREATE TABLE {} AS SELECT {} FROM {} t0 {}").format(
            sql.SQL(destino), sql.SQL(", ").join(selecao), sql.SQL(carregadas["escola"][0]), juncoes))
        cur.execute(f"SELECT count(*) FROM {destino}")
        linhas = cur.fetchone()[0]
        cur.execute(sql.SQL("COMMENT ON TABLE {} IS {}").format(sql.SQL(destino), sql.Literal(
            f"BRONZE — Censo {ano} no layout de tabelas (armadilha 15): Escola LEFT JOIN Matricula, Turma e "
            "Docente por co_entidade, colunas como publicadas (TEXT), sem as de identificação repetidas.")))
        conn.commit()
    print(f"\n{destino}: {linhas:,} linhas × {len(selecao)} colunas (linha larga por escola, como até 2024)")
    print("Próximo passo: conferir colunas de 2024 que não vieram em 2025 e rodar make dbt-build")


if __name__ == "__main__":
    main()
