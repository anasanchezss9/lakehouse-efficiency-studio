"""
Motor de correções (design, seção 8): catálogo fechado de ações de baixo risco, cada uma com
leitura do estado (SP leitor), plano/diff, travas, aplicação (SP executor), conferência e
reversão. O LLM nunca chama este módulo: ele só pode sugerir um `tipo` do catálogo.

Travas de segurança, em ordem:
1. Ação no catálogo e implementada; automático ligado (global e por ação).
2. Travas estáticas do achado (gerenciado como código, SUBMIT_RUN, sem agendamento...).
3. Executor configurado para o host (em produção); em demo, objeto fora do hub vira simulado.
4. MODO DEMO: só age sobre objetos reais com a tag les_demo=true. Conferido no dry-run e de
   novo imediatamente antes de executar (o estado é relido com o SP leitor).
5. Aprovação humana registrada na auditoria antes de qualquer chamada de escrita.
"""

from __future__ import annotations

import copy
import datetime as dt
import threading
import os
import re
import uuid
from typing import Any, Protocol

import config as config_mod
from core import USER_AGENT, DatabricksError, norm_host
from rules.engine import tx

DEMO_TAG_KEY, DEMO_TAG_VALUE = "les_demo", "true"


class ApiAt(Protocol):
    def __call__(self, host: str, method: str, path: str, **kw: Any) -> dict[str, Any]: ...


class Blocked(Exception):
    def __init__(self, motivos: list[dict]):
        super().__init__("; ".join(m["msg"]["pt-BR"] for m in motivos))
        self.motivos = motivos


def motivo(k: str, pt: str, en: str) -> dict:
    return {"k": k, "msg": tx(pt, en)}


def _hoje() -> str:
    return dt.date.today().isoformat()


def _not_found(e: DatabricksError) -> bool:
    return e.status == 404 or "does not exist" in e.message.lower() or "RESOURCE_DOES_NOT_EXIST" in e.message \
        or "INVALID_PARAMETER_VALUE" in e.message


# =========================================================================== ações

class Acao:
    tipo = ""
    risco = "baixo"
    objetos: tuple[str, ...] = ()
    implementada = True
    titulo: dict = {}

    def ler(self, api: ApiAt, host: str, f: dict) -> dict: raise NotImplementedError
    def simular_estado(self, f: dict) -> dict: raise NotImplementedError
    def tags(self, estado: dict) -> dict: return {}
    def travas_estado(self, f: dict, estado: dict, simulado: bool) -> list[dict]: return []
    def planejar(self, f: dict, estado: dict, params: dict) -> dict: raise NotImplementedError
    def diff(self, antes: dict, depois: dict) -> list[dict]:
        return [{"campo": k, "antes": antes.get(k), "depois": v} for k, v in depois.items() if antes.get(k) != v]
    def impacto(self, f: dict, estado: dict) -> list[dict]: return []
    def reinicia(self, estado: dict) -> bool: return False
    def aplicar(self, ex: ApiAt, host: str, f: dict, antes: dict, depois: dict) -> None: raise NotImplementedError
    def conferir(self, estado: dict, depois: dict) -> bool:
        return all(estado.get(k) == v for k, v in depois.items())
    def reverter(self, ex: ApiAt, host: str, f: dict, antes: dict, depois: dict) -> None: raise NotImplementedError
    def reversao_texto(self, antes: dict) -> dict: return tx("Volta ao valor anterior.", "Restores the previous value.")


class DefinirAutoTermination(Acao):
    tipo, objetos = "definir_auto_termination", ("cluster",)
    titulo = tx("Definir auto-termination do cluster", "Set cluster auto-termination")

    def ler(self, api, host, f):
        c = api(host, "GET", "/api/2.1/clusters/get", params={"cluster_id": f["objeto_id"]})
        return {"cluster_name": c.get("cluster_name"), "autotermination_minutes": int(c.get("autotermination_minutes") or 0),
                "state": c.get("state"), "custom_tags": c.get("custom_tags") or {},
                "cluster_source": c.get("cluster_source")}

    def simular_estado(self, f):
        return {"cluster_name": f["objeto_nome"], "autotermination_minutes": int((f.get("acao") or {}).get("params", {}).get("atual") or 0),
                "state": "TERMINATED", "custom_tags": (f.get("extra") or {}).get("tags") or {}, "cluster_source": "UI"}

    def tags(self, estado):
        return estado.get("custom_tags") or {}

    def travas_estado(self, f, estado, simulado):
        if estado.get("cluster_source") not in (None, "UI", "API"):
            return [motivo("nao_all_purpose", "Não é um cluster all-purpose.", "Not an all-purpose cluster.")]
        return []

    def planejar(self, f, estado, params):
        m = int(params.get("minutos") or (f.get("acao") or {}).get("params", {}).get("minutos") or 60)
        if not 10 <= m <= 240:
            raise ValueError("auto-termination deve ficar entre 10 e 240 minutos")
        atual = int(estado.get("autotermination_minutes") or 0)
        if atual and m >= atual:
            raise ValueError(f"o novo auto-termination ({m} min) precisa ser menor que o atual ({atual} min)")
        return {"autotermination_minutes": m}

    def reinicia(self, estado):
        return estado.get("state") in ("RUNNING", "RESIZING", "PENDING")

    def impacto(self, f, estado):
        out = []
        if self.reinicia(estado):
            out.append(tx("O cluster está ligado: editar a configuração reinicia o cluster. Combine uma janela com os usuários.",
                          "The cluster is running: editing its configuration restarts it. Agree on a window with its users."))
        else:
            out.append(tx("O cluster está desligado: a mudança vale na próxima vez que ele for ligado; nada é reiniciado agora.",
                          "The cluster is terminated: the change applies the next time it starts; nothing restarts now."))
        jobs = (f.get("extra") or {}).get("exemplos_jobs") or []
        if jobs:
            out.append(tx(f"Jobs que usam este cluster: {', '.join(map(str, jobs[:5]))}.",
                          f"Jobs using this cluster: {', '.join(map(str, jobs[:5]))}."))
        return out

    def _update(self, ex, host, cid, minutos):
        ex(host, "POST", "/api/2.1/clusters/update",
           json={"cluster_id": cid, "update_mask": "autotermination_minutes", "cluster": {"autotermination_minutes": minutos}})

    def aplicar(self, ex, host, f, antes, depois):
        self._update(ex, host, f["objeto_id"], depois["autotermination_minutes"])

    def reverter(self, ex, host, f, antes, depois):
        self._update(ex, host, f["objeto_id"], antes["autotermination_minutes"])

    def reversao_texto(self, antes):
        v = antes.get("autotermination_minutes")
        return tx(f"Volta o auto-termination para {v or 'desligado (0)'} min.", f"Sets auto-termination back to {v or 'off (0)'} min.")


class PausarJob(Acao):
    tipo, objetos = "pausar_job", ("job",)
    titulo = tx("Pausar o agendamento do job", "Pause the job schedule")
    _TRIGGERS = ("schedule", "trigger", "continuous")

    def ler(self, api, host, f):
        j = jobs_get(api, host, f["objeto_id"])
        s = j.get("settings", {})
        est = {"name": s.get("name"), "tags": s.get("tags") or {}, "description": s.get("description") or "",
               "deployment_kind": (s.get("deployment") or {}).get("kind"), "dono": j.get("creator_user_name"),
               "run_as": j.get("run_as_user_name")}
        for k in self._TRIGGERS:
            if s.get(k):
                est[k] = s[k]
        try:
            runs = api(host, "GET", "/api/2.2/jobs/runs/list", params={"job_id": f["objeto_id"], "limit": 10, "completed_only": "true"})
            est["ultimas_execucoes"] = [{"run_id": r.get("run_id"), "resultado": (r.get("state") or {}).get("result_state")
                                         or (r.get("status") or {}).get("termination_details", {}).get("code"),
                                         "mensagem": ((r.get("state") or {}).get("state_message") or "")[:160],
                                         "inicio": r.get("start_time")} for r in runs.get("runs", [])]
        except DatabricksError:
            est["ultimas_execucoes"] = None  # sem leitura: a trava de sucesso recente não tem como valer
        est["dispara"] = sorted({str(t["run_job_task"]["job_id"]) for t in s.get("tasks") or [] if t.get("run_job_task")})
        est["disparado_por"], est["dependentes_completo"] = self._disparado_por(api, host, str(f["objeto_id"]))
        return est

    @staticmethod
    def _disparado_por(api, host, job_id: str, paginas: int = 10) -> tuple[list[dict], bool]:
        """Jobs que disparam este via run_job_task. Só enxerga os jobs que o SP leitor pode ver."""
        out, token = [], None
        for _ in range(paginas):
            try:
                r = api(host, "GET", "/api/2.2/jobs/list", params={"expand_tasks": "true", "limit": 100,
                                                                  **({"page_token": token} if token else {})})
            except DatabricksError:
                return out, False
            for j in r.get("jobs", []):
                for t in (j.get("settings") or {}).get("tasks") or []:
                    if str((t.get("run_job_task") or {}).get("job_id", "")) == job_id:
                        out.append({"job_id": str(j["job_id"]), "nome": (j.get("settings") or {}).get("name")})
            token = r.get("next_page_token")
            if not token:
                return out, True
        return out, False

    def simular_estado(self, f):
        return {"name": f["objeto_nome"], "tags": {}, "description": "", "deployment_kind": None, "dispara": [],
                "disparado_por": [], "dependentes_completo": True,
                "dono": (f.get("extra") or {}).get("dono"), "run_as": (f.get("extra") or {}).get("run_as"),
                "schedule": {"quartz_cron_expression": "0 0 */6 * * ?", "timezone_id": "America/Sao_Paulo", "pause_status": "UNPAUSED"},
                "ultimas_execucoes": []}

    def tags(self, estado):
        return estado.get("tags") or {}

    def _pause_field(self, estado) -> str | None:
        return next((k for k in self._TRIGGERS if estado.get(k)), None)

    def travas_estado(self, f, estado, simulado):
        out = []
        if (estado.get("deployment_kind") or "").upper() == "BUNDLE":
            out.append(motivo("bundle", "Job gerenciado por Asset Bundle: a próxima implantação desfaria a pausa.",
                              "Job managed by an Asset Bundle: the next deployment would undo the pause."))
        campo = self._pause_field(estado)
        if not campo:
            out.append(motivo("sem_agendamento", "O job não tem agendamento no Databricks para pausar.",
                              "The job has no Databricks schedule to pause."))
        elif (estado[campo] or {}).get("pause_status") == "PAUSED":
            out.append(motivo("ja_pausado", "O agendamento já está pausado.", "The schedule is already paused."))
        if estado.get("ultimas_execucoes") is None:
            out.append(motivo("sem_execucoes", "Não foi possível ler as últimas execuções do job: sem isso não dá para confirmar que ele "
                                               "continua falhando.",
                              "Could not read the job's latest runs: without them it is not possible to confirm it keeps failing."))
        ok = [r for r in estado.get("ultimas_execucoes") or [] if r.get("resultado") == "SUCCESS"]
        if ok:
            out.append(motivo("sucesso_recente", "Houve execução com sucesso recente: o job saiu da regra de 100% de falha.",
                              "There was a recent successful run: the job no longer fails 100%."))
        return out

    def planejar(self, f, estado, params):
        campo = self._pause_field(estado)
        if not campo:
            raise ValueError("sem agendamento para pausar")
        if (estado.get("dispara") or estado.get("disparado_por") or not estado.get("dependentes_completo", True)) \
                and not params.get("aceito_dependentes"):
            nomes = [d["nome"] or d["job_id"] for d in estado.get("disparado_por") or []] + list(estado.get("dispara") or [])
            raise ValueError(f"O job tem dependências via run_job ({', '.join(map(str, nomes[:5]))}): confira com os donos e "
                             "marque o aceite das dependências para gerar a proposta.")
        novo = dict(estado[campo])
        novo["pause_status"] = "PAUSED"
        n = (f.get("acao") or {}).get("params", {}).get("falhas") or ""
        linha = (f"Pausado pelo Lakehouse Efficiency Studio em {_hoje()} após {n} falhas seguidas. "
                 f"Mudança {params.get('_change_id', '')}").strip()
        desc = (estado.get("description") or "").rstrip()
        return {campo: novo, "tags": {**(estado.get("tags") or {}), "les-pausado": _hoje()},
                "description": (desc + "\n" if desc else "") + linha}

    def impacto(self, f, estado):
        dono = estado.get("dono") or "—"
        out = [tx(f"Novas execuções agendadas deixam de acontecer até alguém reativar. Dono: {dono}.",
                  f"Scheduled runs stop until someone resumes the job. Owner: {dono}.")]
        falhas = [r for r in estado.get("ultimas_execucoes") or []][:3]
        for r in falhas:
            out.append(tx(f"Execução {r['run_id']}: {r['resultado']} {r['mensagem']}", f"Run {r['run_id']}: {r['resultado']} {r['mensagem']}"))
        por = [d["nome"] or d["job_id"] for d in estado.get("disparado_por") or []]
        dispara = estado.get("dispara") or []
        if por:
            out.append(tx(f"Disparado por {', '.join(map(str, por[:5]))} (run_job): pausar o agendamento não impede essas execuções.",
                          f"Triggered by {', '.join(map(str, por[:5]))} (run_job): pausing the schedule does not stop those runs."))
        if dispara:
            out.append(tx(f"Dispara os jobs {', '.join(dispara[:5])} (run_job): eles deixam de rodar junto.",
                          f"Triggers jobs {', '.join(dispara[:5])} (run_job): they stop running too."))
        if not por and not dispara:
            out.append(tx("Nenhum job visível ao app dispara este nem é disparado por ele (run_job). A busca não vê gatilho por "
                          "chegada de tabela, quem lê as tabelas que ele escreve nem DAGs de orquestrador externo: confira com o dono."
                          + ("" if estado.get("dependentes_completo", True) else " A busca não cobriu todos os jobs do workspace."),
                          "No job visible to the app triggers this one or is triggered by it (run_job). The search does not see "
                          "table-arrival triggers, who reads the tables it writes or external orchestrator DAGs: check with the owner."
                          + ("" if estado.get("dependentes_completo", True) else " The search did not cover every job in the workspace.")))
        return out

    def aplicar(self, ex, host, f, antes, depois):
        ex(host, "POST", "/api/2.2/jobs/update", json={"job_id": int(f["objeto_id"]), "new_settings": depois})

    def conferir(self, estado, depois):
        campo = next(k for k in self._TRIGGERS if k in depois)
        return (estado.get(campo) or {}).get("pause_status") == "PAUSED" and "les-pausado" in (estado.get("tags") or {})

    def reverter(self, ex, host, f, antes, depois):
        campo = next(k for k in self._TRIGGERS if k in depois)
        _reset_campos_job(ex, host, f["objeto_id"], {campo: antes[campo], "tags": antes.get("tags") or {},
                                                     "description": antes.get("description") or ""})

    def reversao_texto(self, antes):
        return tx("Volta o agendamento para o estado anterior (não pausado), remove a tag les-pausado e restaura a descrição.",
                  "Restores the previous schedule state (unpaused), removes the les-pausado tag and the description line.")

    @staticmethod
    def mensagem_dono(f: dict, estado: dict, change_id: str) -> dict:
        n = (f.get("acao") or {}).get("params", {}).get("falhas") or "?"
        return tx(f"Olá! O job \"{estado.get('name')}\" falhou em todas as {n} execuções dos últimos 30 dias e teve o agendamento "
                  f"pausado pelo Lakehouse Efficiency Studio (mudança {change_id}). Nada foi apagado. Quando corrigir a causa, "
                  f"reative o agendamento no job ou peça a reversão no app.",
                  f"Hi! Job \"{estado.get('name')}\" failed in all {n} runs of the last 30 days and its schedule was paused by "
                  f"Lakehouse Efficiency Studio (change {change_id}). Nothing was deleted. Once the cause is fixed, resume the "
                  f"schedule in the job or ask for a rollback in the app.")


class AplicarTag(Acao):
    tipo, objetos = "aplicar_tag", ("job", "cluster")
    titulo = tx("Aplicar tag de chargeback", "Apply chargeback tag")

    def ler(self, api, host, f):
        if f["objeto_tipo"] == "cluster":
            c = api(host, "GET", "/api/2.1/clusters/get", params={"cluster_id": f["objeto_id"]})
            return {"custom_tags": c.get("custom_tags") or {}, "state": c.get("state"), "cluster_source": c.get("cluster_source")}
        j = jobs_get(api, host, f["objeto_id"])
        s = j.get("settings", {})
        return {"tags": s.get("tags") or {}, "deployment_kind": (s.get("deployment") or {}).get("kind")}

    def simular_estado(self, f):
        return {"custom_tags": {}, "state": "TERMINATED"} if f["objeto_tipo"] == "cluster" else {"tags": {}, "deployment_kind": None}

    def _campo(self, f):
        return "custom_tags" if f["objeto_tipo"] == "cluster" else "tags"

    def tags(self, estado):
        return estado.get("custom_tags") or estado.get("tags") or {}

    def travas_estado(self, f, estado, simulado):
        if (estado.get("deployment_kind") or "").upper() == "BUNDLE":
            return [motivo("bundle", "Job gerenciado por Asset Bundle: aplique a tag no databricks.yml.",
                           "Job managed by an Asset Bundle: add the tag in databricks.yml.")]
        return []

    def planejar(self, f, estado, params):
        p = (f.get("acao") or {}).get("params", {})
        chave, valor = p.get("chave"), str(params.get("valor") or "").strip()
        permitidos = p.get("valores_permitidos") or []
        if not valor:
            raise ValueError("escolha o valor da tag")
        if not permitidos:
            raise ValueError("defina a lista de valores permitidos da tag (tag_chargeback.valores) antes de aplicar pelo app")
        if valor not in permitidos:
            raise ValueError(f"valor fora da lista permitida: {permitidos}")
        campo = self._campo(f)
        return {campo: {**(estado.get(campo) or {}), chave: valor}}

    def reinicia(self, estado):
        # clusters/update num cluster ligado reinicia o cluster (derruba os streams e as tarefas em curso).
        return estado.get("state") in ("RUNNING", "RESIZING", "PENDING") and "custom_tags" in estado

    def impacto(self, f, estado):
        if f["objeto_tipo"] == "cluster" and self.reinicia(estado):
            return [tx("O cluster está ligado: editar as tags reinicia o cluster e derruba o que estiver rodando nele (streams, "
                       "tarefas de jobs). Combine uma janela com os usuários.",
                       "The cluster is running: editing its tags restarts the cluster and drops whatever runs on it (streams, job "
                       "tasks). Agree on a window with its users.")]
        return [tx("A tag passa a aparecer no billing (custom_tags) a partir das próximas execuções.",
                   "The tag shows up in billing (custom_tags) from the next runs on.")]

    def _set(self, ex, host, f, tags):
        if f["objeto_tipo"] == "cluster":
            ex(host, "POST", "/api/2.1/clusters/update",
               json={"cluster_id": f["objeto_id"], "update_mask": "custom_tags", "cluster": {"custom_tags": tags}})
        else:
            ex(host, "POST", "/api/2.2/jobs/update", json={"job_id": int(f["objeto_id"]), "new_settings": {"tags": tags}})

    def aplicar(self, ex, host, f, antes, depois):
        self._set(ex, host, f, depois[self._campo(f)])

    def reverter(self, ex, host, f, antes, depois):
        if f["objeto_tipo"] == "cluster":
            self._set(ex, host, f, antes.get("custom_tags") or {})
        else:
            _reset_campos_job(ex, host, f["objeto_id"], {"tags": antes.get("tags") or {}})


def _reset_campos_job(ex: ApiAt, host: str, job_id: str, campos: dict) -> None:
    """jobs/update mescla o mapa de tags e não remove chaves; para voltar exatamente ao estado
    anterior, relê as configurações atuais e faz reset trocando só os campos da mudança."""
    atual = jobs_get(ex, host, job_id)["settings"]
    atual.update(campos)
    ex(host, "POST", "/api/2.2/jobs/reset", json={"job_id": int(job_id), "new_settings": atual})


# --------------------------------------------------------------------------- ações de risco médio
# Pedido da Ana (24/11): migrar job de all-purpose para job compute e ligar Photon entram no MVP
# como risco médio, com aprovação obrigatória. Ambas trocam as settings inteiras do job com
# jobs/reset (o jobs/update mescla tasks e job_clusters por chave) e revertem com as anteriores.

# Campos do cluster all-purpose que viram a especificação equivalente do job cluster.
_SPEC = ("spark_version", "node_type_id", "driver_node_type_id", "num_workers", "autoscale", "spark_conf",
         "spark_env_vars", "custom_tags", "policy_id", "data_security_mode", "runtime_engine", "aws_attributes",
         "azure_attributes", "gcp_attributes", "enable_elastic_disk", "init_scripts", "instance_pool_id",
         "driver_instance_pool_id", "enable_local_disk_encryption", "kind", "is_single_node", "use_ml_runtime")


def spec_equivalente(c: dict) -> dict:
    spec = {k: copy.deepcopy(c[k]) for k in _SPEC if c.get(k) not in (None, {}, [])}
    if "autoscale" in spec:
        spec.pop("num_workers", None)
    elif "num_workers" not in spec:
        spec["num_workers"] = 0
    # single_user_name fica de fora: num job cluster dedicado quem roda é o run_as do job.
    spec["custom_tags"] = dict(spec.get("custom_tags") or {})
    return spec


def _limpar_settings(s: dict) -> dict:
    """Settings prontas para jobs/reset: run_as omitido (mantém o atual; definir outro exige
    permissão de quem chama) e campos só de leitura fora."""
    s = copy.deepcopy(s)
    for k in ("run_as", "deployment", "edit_mode"):
        s.pop(k, None)
    return s


class _AcaoSettingsJob(Acao):
    risco, objetos = "medio", ("job",)

    def _ler_job(self, api, host, f):
        j = jobs_get(api, host, f["objeto_id"])
        s = j.get("settings", {})
        return {"settings": s, "tags": s.get("tags") or {}, "deployment_kind": (s.get("deployment") or {}).get("kind"),
                "dono": j.get("creator_user_name"), "run_as": j.get("run_as_user_name")}

    def tags(self, estado):
        return estado.get("tags") or {}

    def _trava_codigo(self, estado):
        if (estado.get("deployment_kind") or "").upper() == "BUNDLE":
            return [motivo("bundle", "Job gerenciado por Asset Bundle: a próxima implantação desfaria a mudança. Altere o databricks.yml.",
                           "Job managed by an Asset Bundle: the next deployment would undo the change. Edit databricks.yml.")]
        tf = [k for k, v in (estado.get("tags") or {}).items() if k.lower().startswith(("terraform", "managed_by", "managedby"))
              or str(v).lower() == "terraform"]
        if tf:
            return [motivo("terraform", "Job gerenciado por Terraform: altere o código.", "Job managed by Terraform: change the code.")]
        return []

    def aplicar(self, ex, host, f, antes, depois):
        ex(host, "POST", "/api/2.2/jobs/reset", json={"job_id": int(f["objeto_id"]), "new_settings": _limpar_settings(depois["settings"])})

    def reverter(self, ex, host, f, antes, depois):
        ex(host, "POST", "/api/2.2/jobs/reset", json={"job_id": int(f["objeto_id"]), "new_settings": _limpar_settings(antes["settings"])})

    def reversao_texto(self, antes):
        return tx("Restaura as configurações anteriores do job inteiras (jobs/reset), inclusive o cluster de antes.",
                  "Restores the job's previous settings in full (jobs/reset), including the previous cluster.")


class MigrarJobCompute(_AcaoSettingsJob):
    tipo = "migrar_job_compute"
    titulo = tx("Migrar o job de all-purpose para job compute", "Move the job from all-purpose to job compute")

    def ler(self, api, host, f):
        est = self._ler_job(api, host, f)
        est["clusters"], est["bibliotecas"] = {}, {}
        for cid in {t["existing_cluster_id"] for t in est["settings"].get("tasks", []) if t.get("existing_cluster_id")}:
            try:
                est["clusters"][cid] = api(host, "GET", "/api/2.1/clusters/get", params={"cluster_id": cid})
            except DatabricksError as e:
                est["clusters"][cid] = {"_erro": e.message[:200]}
            try:
                st = api(host, "GET", "/api/2.0/libraries/cluster-status", params={"cluster_id": cid})
                est["bibliotecas"][cid] = [x["library"] for x in st.get("library_statuses", []) if x.get("library")]
            except DatabricksError:
                est["bibliotecas"][cid] = []
        return est

    def simular_estado(self, f):
        cid = (f.get("extra") or {}).get("cluster_id") or "cluster-sintetico"
        s = {"name": f["objeto_nome"], "tags": {}, "tasks": [{"task_key": "main", "existing_cluster_id": cid,
                                                              "notebook_task": {"notebook_path": "/Shared/sintetico"}}]}
        return {"settings": s, "tags": {}, "deployment_kind": None, "dono": None,
                "clusters": {cid: {"cluster_id": cid, "cluster_source": "UI", "spark_version": "15.4.x-scala2.12",
                                   "node_type_id": "n2-standard-8", "num_workers": 2, "custom_tags": {}}},
                "bibliotecas": {cid: []}}

    def travas_estado(self, f, estado, simulado):
        out = self._trava_codigo(estado)
        cls = estado.get("clusters") or {}
        if not cls:
            out.append(motivo("sem_cluster_existente", "Nenhuma tarefa do job usa cluster existente: nada a migrar.",
                              "No task uses an existing cluster: nothing to migrate."))
        for cid, c in cls.items():
            if c.get("_erro"):
                out.append(motivo("cluster_ilegivel", f"Não consegui ler o cluster {cid} com a identidade de leitura: {c['_erro']}",
                                  f"Could not read cluster {cid} with the read identity: {c['_erro']}"))
            elif c.get("cluster_source") not in (None, "UI", "API"):
                out.append(motivo("nao_all_purpose", f"O cluster {cid} não é all-purpose.", f"Cluster {cid} is not all-purpose."))
        return out

    @staticmethod
    def _chave(cid: str) -> str:
        return "les_job_" + "".join(ch if ch.isalnum() else "_" for ch in cid)[-16:]

    def planejar(self, f, estado, params):
        novo = copy.deepcopy(estado["settings"])
        jcs = novo.setdefault("job_clusters", [])
        chaves = {jc["job_cluster_key"] for jc in jcs}
        for cid, c in (estado.get("clusters") or {}).items():
            if c.get("_erro"):
                continue
            k = self._chave(cid)
            if k not in chaves:
                jcs.append({"job_cluster_key": k, "new_cluster": spec_equivalente(c)})
                chaves.add(k)
        for t in novo.get("tasks", []):
            cid = t.pop("existing_cluster_id", None)
            if not cid:
                continue
            t["job_cluster_key"] = self._chave(cid)
            libs = t.setdefault("libraries", [])
            for lib in (estado.get("bibliotecas") or {}).get(cid, []):
                if lib not in libs:
                    libs.append(lib)
            if not libs:
                t.pop("libraries")
        return {"settings": novo}

    def diff(self, antes, depois):
        a, d = antes["settings"], depois["settings"]
        out = []
        for ta, td in zip(a.get("tasks", []), d.get("tasks", [])):
            if ta.get("existing_cluster_id") != td.get("existing_cluster_id") or ta.get("job_cluster_key") != td.get("job_cluster_key"):
                out.append({"campo": f"tasks[{ta['task_key']}].compute",
                            "antes": {"existing_cluster_id": ta.get("existing_cluster_id")},
                            "depois": {"job_cluster_key": td.get("job_cluster_key")}})
        novos = [jc for jc in d.get("job_clusters", []) if jc not in a.get("job_clusters", [])]
        if novos:
            out.append({"campo": "job_clusters", "antes": a.get("job_clusters") or [], "depois": novos})
        return out

    def impacto(self, f, estado):
        out = [tx("Cada execução passa a subir um job cluster novo, com a mesma especificação (runtime, tipo de nó, workers, "
                  "Spark conf, tags e policy): conte 3 a 6 min de partida por execução.",
                  "Each run now starts a new job cluster with the same spec (runtime, node type, workers, Spark conf, tags and "
                  "policy): expect 3 to 6 min of startup per run.")]
        for cid, c in (estado.get("clusters") or {}).items():
            libs = (estado.get("bibliotecas") or {}).get(cid) or []
            if libs:
                out.append(tx(f"{len(libs)} biblioteca(s) instalada(s) no cluster {cid} foram copiadas para as tarefas.",
                              f"{len(libs)} library(ies) installed on cluster {cid} were copied to the tasks."))
            out.append(tx(f"O cluster all-purpose {c.get('cluster_name', cid)} continua existindo; se só servia a este job, "
                          f"desligue-o ou ajuste o auto-termination.",
                          f"All-purpose cluster {c.get('cluster_name', cid)} still exists; if it only served this job, "
                          f"terminate it or fix its auto-termination."))
        out.append(tx("A economia aparece no billing (system tables) com algumas horas de atraso.",
                      "Savings show up in billing (system tables) a few hours later."))
        return out

    def conferir(self, estado, depois):
        s = estado["settings"]
        chaves = {jc["job_cluster_key"] for jc in s.get("job_clusters", [])}
        return all(not t.get("existing_cluster_id") for t in s.get("tasks", [])) and \
            all(t.get("job_cluster_key") in chaves for t in s.get("tasks", []) if t.get("job_cluster_key"))


class LigarPhoton(_AcaoSettingsJob):
    tipo = "ligar_photon"
    titulo = tx("Ligar Photon nos job clusters", "Turn on Photon on the job clusters")

    def ler(self, api, host, f):
        est = self._ler_job(api, host, f)
        try:
            tipos = api(host, "GET", "/api/2.1/clusters/list-node-types").get("node_types", [])
            est["photon_ok"] = {t["node_type_id"] for t in tipos if t.get("photon_worker_capable") and t.get("photon_driver_capable")}
        except DatabricksError:
            est["photon_ok"] = None
        return est

    def simular_estado(self, f):
        s = {"name": f["objeto_nome"], "tags": {}, "job_clusters": [{"job_cluster_key": "main", "new_cluster": {
            "spark_version": "15.4.x-scala2.12", "node_type_id": "n2-standard-8", "num_workers": 4, "runtime_engine": "STANDARD"}}],
             "tasks": [{"task_key": "main", "job_cluster_key": "main", "notebook_task": {"notebook_path": "/Shared/sintetico"}}]}
        return {"settings": s, "tags": {}, "deployment_kind": None, "photon_ok": None}

    @staticmethod
    def _clusters(s: dict):
        for jc in s.get("job_clusters", []):
            yield jc["job_cluster_key"], jc["new_cluster"]
        for t in s.get("tasks", []):
            if t.get("new_cluster"):
                yield f"tasks[{t['task_key']}]", t["new_cluster"]

    def travas_estado(self, f, estado, simulado):
        out = self._trava_codigo(estado)
        cls = list(self._clusters(estado["settings"]))
        if not cls:
            out.append(motivo("sem_job_compute", "O job não usa job compute classic (all-purpose ou serverless): fora desta ação.",
                              "The job does not use classic job compute (all-purpose or serverless): out of scope."))
        elif all(c.get("runtime_engine") == "PHOTON" or "photon" in str(c.get("spark_version", "")) for _, c in cls):
            out.append(motivo("ja_photon", "Os job clusters já usam Photon.", "The job clusters already use Photon."))
        ok = estado.get("photon_ok")
        for k, c in cls:
            for nt in {c.get("node_type_id"), c.get("driver_node_type_id")} - {None}:
                if ok is not None and nt not in ok:
                    out.append(motivo("no_sem_photon", f"O tipo de nó {nt} ({k}) não suporta Photon.", f"Node type {nt} ({k}) does not support Photon."))
        return out

    def planejar(self, f, estado, params):
        novo = copy.deepcopy(estado["settings"])
        for _, c in self._clusters(novo):
            c["runtime_engine"] = "PHOTON"
        return {"settings": novo}

    def diff(self, antes, depois):
        a = dict(self._clusters(antes["settings"]))
        return [{"campo": f"{k}.runtime_engine", "antes": a.get(k, {}).get("runtime_engine") or "STANDARD", "depois": c["runtime_engine"]}
                for k, c in self._clusters(depois["settings"]) if (a.get(k, {}).get("runtime_engine") or "STANDARD") != c["runtime_engine"]]

    def impacto(self, f, estado):
        x = f.get("extra") or {}
        fator, eq = x.get("fator"), x.get("equilibrio")
        out = [tx(f"Com Photon o consumo de DBU por hora fica {fator:.1f}x maior nesta cloud: o custo só cai se a duração cair "
                  f"mais de {eq:.0%}. Compare a duração da próxima execução com a de hoje." if fator else
                  "Com Photon o consumo de DBU por hora fica maior: compare a duração e o custo da próxima execução.",
                  f"With Photon DBU consumption per hour is {fator:.1f}x higher on this cloud: cost only drops if duration falls more "
                  f"than {eq:.0%}. Compare the next run's duration with today's." if fator else
                  "With Photon DBU consumption per hour is higher: compare the next run's duration and cost.")]
        out.append(tx("UDFs Python e algumas operações não rodam no Photon e voltam para o motor padrão; o resultado não muda.",
                      "Python UDFs and some operations do not run on Photon and fall back to the standard engine; results do not change."))
        out.append(tx("O efeito no custo aparece no billing (system tables) com algumas horas de atraso.",
                      "The cost effect shows up in billing (system tables) a few hours later."))
        return out

    def conferir(self, estado, depois):
        return all(c.get("runtime_engine") == "PHOTON" for _, c in self._clusters(estado["settings"]))


class ModoPerformanceStandard(_AcaoSettingsJob):
    """C41: troca só `performance_target` (campo de topo das settings, não mexe em tasks) com jobs/update,
    que mescla campos de topo. Reverte para o valor lido no dry-run."""
    tipo = "modo_performance_standard"
    titulo = tx("Rodar o job serverless em modo standard", "Run the serverless job in standard mode")

    def ler(self, api, host, f):
        est = self._ler_job(api, host, f)
        s = est["settings"]
        est["performance_target"] = s.get("performance_target") or "PERFORMANCE_OPTIMIZED"
        est["classic"] = bool(s.get("job_clusters")) or any(t.get("existing_cluster_id") or t.get("new_cluster") or t.get("job_cluster_key")
                                                             for t in s.get("tasks") or [])
        est["agendado"] = any(s.get(k) for k in ("schedule", "trigger"))
        return est

    def simular_estado(self, f):
        return {"settings": {"name": f["objeto_nome"], "tags": {}}, "tags": {}, "deployment_kind": None,
                "performance_target": "PERFORMANCE_OPTIMIZED", "classic": False, "agendado": True}

    def travas_estado(self, f, estado, simulado):
        out = self._trava_codigo(estado)
        if estado.get("classic"):
            out.append(motivo("nao_serverless", "O job usa compute classic: o modo de performance só vale para serverless.",
                              "The job uses classic compute: the performance mode only applies to serverless."))
        if not estado.get("agendado"):
            out.append(motivo("sem_agendamento", "O job não tem agendamento: disparos manuais ou por API costumam ter prazo de partida.",
                              "The job has no schedule: manual or API triggers usually have a startup deadline."))
        if estado.get("performance_target") == "STANDARD":
            out.append(motivo("ja_standard", "O job já roda em modo standard.", "The job already runs in standard mode."))
        return out

    def planejar(self, f, estado, params):
        return {"performance_target": "STANDARD"}

    def diff(self, antes, depois):
        return [{"campo": "performance_target", "antes": antes.get("performance_target"), "depois": depois["performance_target"]}]

    def impacto(self, f, estado):
        return [tx("Cada execução passa a esperar a partida do modo standard (4 a 6 min a mais). As tarefas, o agendamento e os "
                   "resultados não mudam.",
                   "Each run now waits for the standard-mode startup (4 to 6 min more). Tasks, schedule and results do not change."),
                tx("O efeito no DBU aparece no billing (system tables) com algumas horas de atraso: compare o custo por execução.",
                   "The DBU effect shows up in billing (system tables) a few hours later: compare the cost per run.")]

    def _set(self, ex, host, f, valor):
        ex(host, "POST", "/api/2.2/jobs/update", json={"job_id": int(f["objeto_id"]), "new_settings": {"performance_target": valor}})

    def aplicar(self, ex, host, f, antes, depois):
        self._set(ex, host, f, depois["performance_target"])

    def reverter(self, ex, host, f, antes, depois):
        self._set(ex, host, f, antes.get("performance_target") or "PERFORMANCE_OPTIMIZED")

    def reversao_texto(self, antes):
        v = antes.get("performance_target") or "PERFORMANCE_OPTIMIZED"
        return tx(f"Volta performance_target para {v}.", f"Sets performance_target back to {v}.")


def _cron_campos(cron: str | None) -> tuple[str, int, str]:
    """Segundo, minuto de referência e campo de hora de um cron Quartz (para manter a fase atual)."""
    partes = (cron or "").split()
    seg = partes[0] if partes and partes[0].isdigit() else "0"
    mi = partes[1] if len(partes) > 1 else "0"
    m = re.match(r"^(\d+)", mi)
    hora = partes[2] if len(partes) > 2 else "*"
    return seg, int(m.group(1)) if m else 0, hora


def hora_no_fuso(hora: int, de: str, para: str, dia: dt.date | None = None) -> int:
    """Hora do dia de um fuso em outro (a hora da leitura sai no fuso da instalação; o cron roda no timezone_id do job)."""
    from zoneinfo import ZoneInfo
    try:
        d = dt.datetime.combine(dia or dt.date.today(), dt.time(int(hora)), tzinfo=ZoneInfo(de or "UTC"))
        return d.astimezone(ZoneInfo(para or "UTC")).hour
    except (KeyError, ValueError):
        return int(hora)


def cron_cadencia(minutos: int, atual: str | None = None, hora_leitura: int | None = None) -> str:
    """Cron Quartz para a cadência-padrão, mantendo o segundo e o minuto do agendamento atual. Diária: uma hora
    antes da primeira leitura do consumidor limitante, quando conhecida."""
    seg, mi, hora = _cron_campos(atual)
    if minutos < 60 and 60 % minutos == 0:
        return f"{seg} {mi % minutos}/{minutos} * * * ?"
    if minutos == 60:
        return f"{seg} {mi % 60} * * * ?"
    if minutos % 60 == 0 and minutos < 1440 and 24 % (minutos // 60) == 0:
        return f"{seg} {mi % 60} 0/{minutos // 60} * * ?"
    if minutos == 1440:
        h = (hora_leitura - 1) % 24 if hora_leitura is not None else (int(hora) if hora.isdigit() else 0)
        return f"{seg} {mi % 60} {h} * * ?"
    raise ValueError(f"cadência sem cron padrão: {minutos} min")


class AjustarAgendamento(_AcaoSettingsJob):
    """C45: espaça o agendamento do job até a cadência necessária pelos consumidores (nunca acima dela).
    Troca só `schedule` (cron) ou `trigger.periodic` com jobs/update, que substitui o campo de topo inteiro;
    reverte para o valor lido no dry-run."""
    tipo = "ajustar_agendamento"
    titulo = tx("Ajustar o agendamento do job à cadência dos consumidores", "Align the job schedule with consumer cadence")

    @staticmethod
    def _cadencias() -> list[int]:
        return [int(c) for c in config_mod.thresholds()["C45"]["cadencias_min"]]

    def ler(self, api, host, f):
        est = self._ler_job(api, host, f)
        s = est["settings"]
        for k in ("schedule", "trigger", "continuous"):
            est[k] = copy.deepcopy(s.get(k))
        return est

    def simular_estado(self, f):
        p = (f.get("acao") or {}).get("params") or {}
        atual = int(round(float(p.get("atual_min") or 5)))
        cad = min(self._cadencias(), key=lambda c: abs(c - atual))
        sched = {"quartz_cron_expression": cron_cadencia(cad), "timezone_id": "UTC", "pause_status": "UNPAUSED"}
        return {"settings": {"name": f["objeto_nome"], "tags": {}, "schedule": sched}, "tags": (f.get("extra") or {}).get("tags") or {},
                "deployment_kind": None, "schedule": sched, "trigger": None, "continuous": None}

    @staticmethod
    def _campo(estado) -> str | None:
        if estado.get("schedule"):
            return "schedule"
        if (estado.get("trigger") or {}).get("periodic"):
            return "trigger"
        return None

    def travas_estado(self, f, estado, simulado):
        out = self._trava_codigo(estado)
        if estado.get("continuous"):
            out.append(motivo("continuo", "Job contínuo: a troca para triggered/availableNow é pelo passo a passo (muda o código do stream).",
                              "Continuous job: switching to triggered/availableNow goes through the step-by-step guide (it changes the stream code)."))
            return out
        campo = self._campo(estado)
        if not campo:
            out.append(motivo("sem_agendamento", "O job não tem agendamento por cron nem periódico no Databricks.",
                              "The job has no cron or periodic schedule in Databricks."))
        elif (estado.get(campo) or {}).get("pause_status") == "PAUSED":
            out.append(motivo("pausado", "O agendamento está pausado.", "The schedule is paused."))
        return out

    def planejar(self, f, estado, params):
        p = (f.get("acao") or {}).get("params") or {}
        need = p.get("necessaria_min")
        novo = int(params.get("minutos") or p.get("novo_min") or 0)
        if need is None:
            raise ValueError("sem cadência necessária conhecida: só passo a passo")
        if novo not in self._cadencias():
            raise ValueError(f"use uma cadência-padrão: {self._cadencias()} min")
        if novo > float(need) + 1e-9:
            raise ValueError(f"{novo} min passa da cadência necessária pelos consumidores ({float(need):.0f} min)")
        if p.get("atual_min") and novo <= float(p["atual_min"]):
            raise ValueError("a nova cadência precisa ser mais espaçada que a atual")
        campo = self._campo(estado)
        if campo == "schedule":
            atual = estado["schedule"].get("quartz_cron_expression")
            hora = p.get("hora_primeira_leitura")
            if hora is not None:
                hora = hora_no_fuso(hora, p.get("fuso_hora") or config_mod.get().get("fuso_horario") or "UTC",
                                    estado["schedule"].get("timezone_id") or "UTC")
            return {"schedule": {**estado["schedule"], "quartz_cron_expression": cron_cadencia(novo, atual, hora)}}
        if campo == "trigger":
            if novo < 60:
                raise ValueError("o gatilho periódico só aceita horas, dias ou semanas")
            per = {"interval": novo // 1440, "unit": "DAYS"} if novo % 1440 == 0 else {"interval": novo // 60, "unit": "HOURS"}
            return {"trigger": {**estado["trigger"], "periodic": per}}
        return {"schedule": copy.deepcopy(estado.get("schedule"))}  # sem agendamento ou contínuo: nada muda (as travas explicam)

    def diff(self, antes, depois):
        if "schedule" in depois and not depois["schedule"]:
            return []
        if "schedule" in depois:
            return [{"campo": "schedule.quartz_cron_expression", "antes": (antes.get("schedule") or {}).get("quartz_cron_expression"),
                     "depois": depois["schedule"]["quartz_cron_expression"]}]
        return [{"campo": "trigger.periodic", "antes": (antes.get("trigger") or {}).get("periodic"), "depois": depois["trigger"]["periodic"]}]

    def impacto(self, f, estado):
        p = (f.get("acao") or {}).get("params") or {}
        x = f.get("extra") or {}
        b = x.get("binding") or {}
        atual, novo, need = p.get("atual_min"), p.get("novo_min"), p.get("necessaria_min")
        out = [tx(f"Execuções por dia: ~{1440 / float(atual):.0f} → {1440 / float(novo):.0f}. A mudança vale a partir da próxima execução "
                  f"agendada; execuções em andamento não são interrompidas." if atual and novo else
                  "A mudança vale a partir da próxima execução agendada.",
                  f"Runs per day: ~{1440 / float(atual):.0f} → {1440 / float(novo):.0f}. The change applies from the next scheduled run; "
                  f"running executions are not interrupted." if atual and novo else "The change applies from the next scheduled run.")]
        rot = {"DASHBOARD": ("o dashboard", "dashboard"), "GENIE": ("o Genie space", "Genie space"), "QUERY": ("a query", "query"),
               "NOTEBOOK": ("o notebook", "notebook"), "USUARIO": ("o usuário", "user"), "BI_EXTERNO": ("a ferramenta de BI", "BI tool"),
               "JOB": ("o job", "job"), "PIPELINE": ("o pipeline", "pipeline")}.get(b.get("subtipo"), ("o consumidor", "consumer"))
        if need and b:
            out.append(tx(f"Cadência necessária pelos consumidores: {float(need):.0f} min, definida por {rot[0]} {b.get('nome', '')} "
                          f"(lê a cada ~{float(b.get('consumida_min') or need):.0f} min). A nova cadência fica dentro desse limite em todos os caminhos "
                          f"abaixo do job.",
                          f"Cadence needed by consumers: {float(need):.0f} min, set by the {rot[1]} {b.get('nome', '')} (reads every "
                          f"~{float(b.get('consumida_min') or need):.0f} min). The new cadence stays within that limit on every path below the job."))
        if x.get("caminho"):
            out.append(tx(f"Caminho do consumidor limitante: {' → '.join(map(str, x['caminho']))}. Valide com os donos dos consumidores antes de aprovar.",
                          f"Binding consumer path: {' → '.join(map(str, x['caminho']))}. Check with the consumer owners before approving."))
        return out

    def conferir(self, estado, depois):
        campo = next(iter(depois))
        if campo == "schedule":
            return (estado.get("schedule") or {}).get("quartz_cron_expression") == depois["schedule"]["quartz_cron_expression"]
        return (estado.get("trigger") or {}).get("periodic") == depois["trigger"]["periodic"]

    def _set(self, ex, host, f, campo, valor):
        ex(host, "POST", "/api/2.2/jobs/update", json={"job_id": int(f["objeto_id"]), "new_settings": {campo: valor}})

    def aplicar(self, ex, host, f, antes, depois):
        campo = next(iter(depois))
        self._set(ex, host, f, campo, depois[campo])

    def reverter(self, ex, host, f, antes, depois):
        campo = next(iter(depois))
        self._set(ex, host, f, campo, antes[campo])

    def reversao_texto(self, antes):
        cron = (antes.get("schedule") or {}).get("quartz_cron_expression")
        if cron:
            return tx(f"Volta o cron para {cron}.", f"Sets the cron back to {cron}.")
        return tx("Volta o gatilho periódico ao intervalo anterior.", "Sets the periodic trigger back to the previous interval.")


_WAREHOUSE = {"id": ""}


def _sql(api: ApiAt, host: str, stmt: str, params: list[dict] | None = None) -> list[list]:
    """Statement Execution API com a identidade de quem chama (leitor ou executor)."""
    wh = _WAREHOUSE["id"] or os.environ.get("DATABRICKS_WAREHOUSE_ID", "")
    if not wh:
        raise DatabricksError(500, "DATABRICKS_WAREHOUSE_ID não configurado.")
    r = api(host, "POST", "/api/2.0/sql/statements", json={"warehouse_id": wh, "statement": stmt, "parameters": params or [],
                                                         "wait_timeout": "30s", "on_wait_timeout": "CANCEL"})
    st = (r.get("status") or {})
    if st.get("state") != "SUCCEEDED":
        raise DatabricksError(500, ((st.get("error") or {}).get("message") or st.get("state") or "SQL falhou")[:300])
    return (r.get("result") or {}).get("data_array") or []


_NOME_UC = re.compile(r"^[A-Za-z0-9_\-]+(\.[A-Za-z0-9_\-]+){1,2}$")


def _uc_nome(nome: str, partes: int) -> str:
    if not _NOME_UC.match(nome or "") or nome.count(".") != partes - 1:
        raise ValueError(f"Nome inválido: {nome}")
    return ".".join(f"`{p}`" for p in nome.split("."))


def _uc_tags(api: ApiAt, host: str, nome: str, tipo: str) -> dict:
    cat = nome.split(".")[0]
    if tipo == "table":
        c, sc, t = nome.split(".")
        rows = _sql(api, host, f"SELECT tag_name, tag_value FROM `{cat}`.information_schema.table_tags "
                               "WHERE schema_name = :s AND table_name = :t",
                    [{"name": "s", "value": sc}, {"name": "t", "value": t}])
    else:
        c, sc = nome.split(".")
        rows = _sql(api, host, f"SELECT tag_name, tag_value FROM `{cat}`.information_schema.schema_tags WHERE schema_name = :s",
                    [{"name": "s", "value": sc}])
    return {r[0]: r[1] for r in rows}


class AutoStopWarehouse(Acao):
    tipo, objetos = "auto_stop_warehouse", ("warehouse",)
    titulo = tx("Reduzir auto-stop do warehouse", "Lower warehouse auto-stop")
    _CAMPOS = ("name", "cluster_size", "min_num_clusters", "max_num_clusters", "auto_stop_mins", "enable_photon",
               "enable_serverless_compute", "warehouse_type", "spot_instance_policy", "channel", "tags")

    def ler(self, api, host, f):
        w = api(host, "GET", f"/api/2.0/sql/warehouses/{f['objeto_id']}")
        tags = {t["key"]: t.get("value") for t in ((w.get("tags") or {}).get("custom_tags") or [])}
        return {"auto_stop_mins": int(w.get("auto_stop_mins") or 0), "state": w.get("state"), "custom_tags": tags,
                "warehouse_type": w.get("warehouse_type"), "enable_serverless_compute": w.get("enable_serverless_compute"),
                "_spec": {k: w.get(k) for k in self._CAMPOS if w.get(k) is not None}}

    def simular_estado(self, f):
        return {"auto_stop_mins": int((f.get("acao") or {}).get("params", {}).get("atual") or 0), "state": "STOPPED",
                "custom_tags": (f.get("extra") or {}).get("tags") or {}, "_spec": {}}

    def tags(self, estado):
        return estado.get("custom_tags") or {}

    def planejar(self, f, estado, params):
        m = int(params.get("minutos") or (f.get("acao") or {}).get("params", {}).get("minutos") or 10)
        serverless = estado.get("enable_serverless_compute") or estado.get("warehouse_type") == "SERVERLESS"
        if not (5 if serverless else 10) <= m <= 120:
            raise ValueError("auto-stop deve ficar entre 5 (serverless) ou 10 (classic) e 120 minutos")
        atual = int(estado.get("auto_stop_mins") or 0)
        if atual and m >= atual:
            raise ValueError(f"o novo auto-stop ({m} min) precisa ser menor que o atual ({atual} min)")
        return {"auto_stop_mins": m}

    def impacto(self, f, estado):
        return [tx("Consultas em andamento não são interrompidas. Depois do auto-stop, a próxima consulta espera o warehouse ligar "
                   "(segundos no serverless, alguns minutos no classic).",
                   "Running queries are not interrupted. After auto-stop, the next query waits for the warehouse to start "
                   "(seconds on serverless, a few minutes on classic).")]

    def _edit(self, ex, host, f, spec, minutos):
        corpo = {**{k: v for k, v in spec.items() if k != "name" or v}, "auto_stop_mins": minutos}
        ex(host, "POST", f"/api/2.0/sql/warehouses/{f['objeto_id']}/edit", json=corpo)

    def aplicar(self, ex, host, f, antes, depois):
        spec = self.ler(ex, host, f)["_spec"]
        self._edit(ex, host, f, spec, depois["auto_stop_mins"])

    def reverter(self, ex, host, f, antes, depois):
        spec = self.ler(ex, host, f)["_spec"]
        self._edit(ex, host, f, spec, antes["auto_stop_mins"])

    def reversao_texto(self, antes):
        return tx(f"Volta o auto-stop para {antes.get('auto_stop_mins')} min.", f"Sets auto-stop back to {antes.get('auto_stop_mins')} min.")


class MinClustersWarehouse(AutoStopWarehouse):
    """C40: min_num_clusters → 1 no warehouse (o autoscaling continua subindo até o máximo sob demanda)."""
    tipo, objetos = "min_clusters_warehouse", ("warehouse",)
    titulo = tx("Reduzir o mínimo de clusters do warehouse para 1", "Lower the warehouse minimum clusters to 1")

    def ler(self, api, host, f):
        est = super().ler(api, host, f)
        est["min_num_clusters"] = int(est["_spec"].get("min_num_clusters") or 1)
        est["max_num_clusters"] = int(est["_spec"].get("max_num_clusters") or est["min_num_clusters"])
        return est

    def simular_estado(self, f):
        atual = int((f.get("acao") or {}).get("params", {}).get("atual") or 2)
        return {**super().simular_estado(f), "min_num_clusters": atual, "max_num_clusters": max(atual, 2)}

    def travas_estado(self, f, estado, simulado):
        if int(estado.get("min_num_clusters") or 1) <= 1:
            return [motivo("ja_minimo", "O warehouse já tem min_num_clusters = 1.", "The warehouse already has min_num_clusters = 1.")]
        return []

    def planejar(self, f, estado, params):
        return {"min_num_clusters": 1}

    def impacto(self, f, estado):
        return [tx(f"Com pouca carga, o warehouse fica com 1 cluster em vez de {estado.get('min_num_clusters')}; sob fila, o autoscaling "
                   f"sobe até {estado.get('max_num_clusters')} clusters. Consultas em andamento não são interrompidas.",
                   f"Under light load the warehouse keeps 1 cluster instead of {estado.get('min_num_clusters')}; under a queue, autoscaling "
                   f"goes up to {estado.get('max_num_clusters')} clusters. Running queries are not interrupted."),
                tx("O primeiro pico depois de um período calmo pode esperar alguns segundos a mais enquanto um cluster novo sobe.",
                   "The first peak after a quiet period may wait a few more seconds while a new cluster starts.")]

    def _edit_min(self, ex, host, f, valor):
        spec = self.ler(ex, host, f)["_spec"]
        corpo = {**{k: v for k, v in spec.items() if k != "name" or v}, "min_num_clusters": valor}
        ex(host, "POST", f"/api/2.0/sql/warehouses/{f['objeto_id']}/edit", json=corpo)

    def aplicar(self, ex, host, f, antes, depois):
        self._edit_min(ex, host, f, depois["min_num_clusters"])

    def reverter(self, ex, host, f, antes, depois):
        self._edit_min(ex, host, f, antes["min_num_clusters"])

    def reversao_texto(self, antes):
        return tx(f"Volta min_num_clusters para {antes.get('min_num_clusters')}.", f"Sets min_num_clusters back to {antes.get('min_num_clusters')}.")


class QuarentenaTabela(Acao):
    """Marca a tabela (tag + comentário). Não revoga acesso, não apaga e não para o produtor:
    é o primeiro passo do processo de desativação, reversível sem perda."""
    tipo, objetos = "quarentena_tabela", ("tabela",)
    titulo = tx("Tag de quarentena e comentário", "Quarantine tag and comment")
    TAG = "les_quarentena"

    def ler(self, api, host, f):
        nome = f["objeto_id"]
        _uc_nome(nome, 3)
        t = api(host, "GET", f"/api/2.1/unity-catalog/tables/{nome}")
        return {"comentario": t.get("comment") or "", "uc_tags": _uc_tags(api, host, nome, "table"),
                "table_type": t.get("table_type"), "owner": t.get("owner")}

    def simular_estado(self, f):
        return {"comentario": "", "uc_tags": {}, "table_type": "MANAGED", "owner": "—"}

    def tags(self, estado):
        return estado.get("uc_tags") or {}

    def travas_estado(self, f, estado, simulado):
        if (estado.get("uc_tags") or {}).get(self.TAG):
            return [motivo("ja_quarentena", "A tabela já está em quarentena.", "The table is already quarantined.")]
        return []

    def planejar(self, f, estado, params):
        data = _hoje()
        cid = params.get("_change_id", "")
        marca = f"[QUARENTENA {data}: sem leitura na linhagem; mudança {cid}. Fale com o dono antes de apagar.]"
        return {"uc_tags": {**(estado.get("uc_tags") or {}), self.TAG: data},
                "comentario": (marca + " " + (estado.get("comentario") or "")).strip()}

    def impacto(self, f, estado):
        return [tx("Nada para de funcionar: o acesso continua e o produtor continua escrevendo. A tag e o comentário avisam quem "
                   "usa a tabela; se ninguém reclamar no prazo combinado, o dono decide desligar o produtor.",
                   "Nothing stops working: access stays and the producer keeps writing. The tag and comment warn users; if nobody "
                   "objects within the agreed period, the owner decides to turn off the producer.")]

    def _comentar(self, ex, host, nome, texto):
        _sql(ex, host, f"COMMENT ON TABLE {_uc_nome(nome, 3)} IS :c", [{"name": "c", "value": texto}])

    def aplicar(self, ex, host, f, antes, depois):
        nome = f["objeto_id"]
        _sql(ex, host, f"ALTER TABLE {_uc_nome(nome, 3)} SET TAGS ('{self.TAG}' = '{depois['uc_tags'][self.TAG]}')")
        self._comentar(ex, host, nome, depois["comentario"])

    def conferir(self, estado, depois):
        return (estado.get("uc_tags") or {}).get(self.TAG) == depois["uc_tags"][self.TAG] and estado.get("comentario") == depois["comentario"]

    def reverter(self, ex, host, f, antes, depois):
        nome = f["objeto_id"]
        _sql(ex, host, f"ALTER TABLE {_uc_nome(nome, 3)} UNSET TAGS ('{self.TAG}')")
        self._comentar(ex, host, nome, antes.get("comentario") or "")

    def reversao_texto(self, antes):
        return tx("Remove a tag de quarentena e volta o comentário anterior.", "Removes the quarantine tag and restores the previous comment.")


class PredictiveOptimization(Acao):
    # Risco médio: liga manutenção serverless sem teto de custo no schema inteiro, e o VACUUM que ela roda é irreversível.
    tipo, objetos, risco = "predictive_optimization", ("schema",), "medio"
    titulo = tx("Ativar predictive optimization no schema", "Enable predictive optimization on the schema")

    def ler(self, api, host, f):
        nome = f["objeto_id"]
        _uc_nome(nome, 2)
        s = api(host, "GET", f"/api/2.1/unity-catalog/schemas/{nome}")
        efetivo = (s.get("effective_predictive_optimization_flag") or {}).get("value")
        return {"enable_predictive_optimization": s.get("enable_predictive_optimization") or "INHERIT",
                "efetivo": efetivo, "uc_tags": _uc_tags(api, host, nome, "schema")}

    def simular_estado(self, f):
        return {"enable_predictive_optimization": "INHERIT", "efetivo": "DISABLE", "uc_tags": {}}

    def tags(self, estado):
        return estado.get("uc_tags") or {}

    def travas_estado(self, f, estado, simulado):
        if estado.get("enable_predictive_optimization") == "ENABLE":
            return [motivo("ja_ligado", "Predictive optimization já está ligada neste schema.", "Predictive optimization is already on for this schema.")]
        if estado.get("efetivo") == "ENABLE":
            # Herdada do catálogo ou do padrão da conta: a falta de OPTIMIZE em 30 dias não quer dizer que está desligada.
            return [motivo("ja_efetivo", "Predictive optimization já está ativa por herança (catálogo ou padrão da conta): nada a mudar.",
                           "Predictive optimization is already active by inheritance (catalog or account default): nothing to change.")]
        return []

    def planejar(self, f, estado, params):
        return {"enable_predictive_optimization": "ENABLE"}

    def impacto(self, f, estado):
        return [tx("A Databricks passa a rodar OPTIMIZE, VACUUM e ANALYZE em todas as tabelas gerenciadas do schema quando valer a "
                   "pena, em serverless (cobrado como predictive optimization, sem teto: acompanhe o custo nas primeiras semanas).",
                   "Databricks starts running OPTIMIZE, VACUUM and ANALYZE on every managed table in the schema when worthwhile, on "
                   "serverless (billed as predictive optimization, with no cap: watch the cost in the first weeks)."),
                tx("O VACUUM automático respeita a retenção da tabela (7 dias por padrão), mas apaga de vez os arquivos antigos: "
                   "a reversão desliga a predictive optimization, não traz de volta o que o VACUUM já removeu.",
                   "Automatic VACUUM honors the table retention (7 days by default) but permanently deletes old files: rolling back "
                   "turns predictive optimization off, it does not restore what VACUUM already removed.")]

    def _set(self, ex, host, f, valor):
        ex(host, "PATCH", f"/api/2.1/unity-catalog/schemas/{f['objeto_id']}", json={"enable_predictive_optimization": valor})

    def aplicar(self, ex, host, f, antes, depois):
        self._set(ex, host, f, depois["enable_predictive_optimization"])

    def reverter(self, ex, host, f, antes, depois):
        self._set(ex, host, f, antes["enable_predictive_optimization"])

    def reversao_texto(self, antes):
        return tx(f"Volta para {antes.get('enable_predictive_optimization')}.", f"Sets it back to {antes.get('enable_predictive_optimization')}.")


class NaoImplementada(Acao):
    implementada = False

    def __init__(self, tipo: str, titulo: dict):
        self.tipo, self.titulo = tipo, titulo


CATALOGO: dict[str, Acao] = {a.tipo: a for a in (DefinirAutoTermination(), PausarJob(), AplicarTag(), MigrarJobCompute(),
                                                  LigarPhoton(), AutoStopWarehouse(), QuarentenaTabela(), PredictiveOptimization(),
                                                  ModoPerformanceStandard(), MinClustersWarehouse(), AjustarAgendamento())}


# =========================================================================== motor

class Motor:
    def __init__(self, cfg: dict, store, reader_api: ApiAt, executor, hub_host: str):
        self.cfg, self.store, self.read, self.executor = cfg, store, reader_api, executor
        self._lock = threading.RLock()
        self.hub = norm_host(hub_host or cfg.get("workspace_hub", ""))
        _WAREHOUSE["id"] = cfg.get("warehouse_id") or ""

    # ---- disponibilidade (sem chamadas) -----------------------------------
    def disponibilidade(self, f: dict) -> dict:
        motivos: list[dict] = []
        a = f.get("acao") or {}
        acao = CATALOGO.get(a.get("tipo", ""))
        if not acao:
            motivos.append(motivo("sem_acao", "Este achado não tem correção automática no catálogo: use o passo a passo.",
                                  "This finding has no automatic fix in the catalog: use the step-by-step guide."))
        elif not acao.implementada:
            motivos.append(motivo("nao_implementada", "Correção automática não implementada.", "Automatic fix not implemented."))
        if acao and acao.implementada and acao.risco not in ("baixo", "medio"):
            motivos.append(motivo("risco", "Risco alto: só passo a passo.", "High risk: step by step only."))
        if self.cfg["modo"] == "demo" and f.get("origem") == "real" and not (f.get("extra") or {}).get("les_demo"):
            motivos.append(motivo("real_fora_demo", "Recurso real que não é do demo: só passo a passo (o automático exige a tag les_demo=true).",
                                  "Real resource outside the demo: step by step only (automatic requires the les_demo=true tag)."))
        if acao and not config_mod.auto_enabled(self.cfg, acao.tipo):
            motivos.append(motivo("desligado", "Modo automático desligado pelo administrador para esta ação.",
                                  "Automatic mode turned off by the administrator for this action."))
        motivos.extend(f.get("travas") or [])
        host = norm_host(f.get("workspace_url", ""))
        if self.cfg["modo"] == "producao" and acao and acao.implementada and not self.executor.enabled_for(host):
            motivos.append(motivo("executor", "A identidade de execução não está configurada neste workspace.",
                                  "The execution identity is not configured for this workspace."))
        return {"passo_a_passo": True, "automatico": not motivos, "motivos": motivos,
                "acao": a.get("tipo"), "risco": acao.risco if acao else None,
                "titulo": acao.titulo if acao else None, "simulado_provavel": self._simulado_por_host(host)}

    def _simulado_por_host(self, host: str) -> bool:
        return self.cfg["modo"] == "demo" and (host != self.hub or not self.executor.enabled_for(host))

    # ---- leitura do estado -------------------------------------------------
    def _estado(self, acao: Acao, f: dict) -> tuple[dict, bool]:
        host = norm_host(f.get("workspace_url", ""))
        if self._simulado_por_host(host):
            return acao.simular_estado(f), True
        try:
            return acao.ler(self.read, host, f), False
        except DatabricksError as e:
            if self.cfg["modo"] == "demo" and _not_found(e):
                return acao.simular_estado(f), True
            raise

    def _trava_cluster_ligado(self, acao: Acao, f: dict, estado: dict, simulado: bool) -> list[dict]:
        """Conta do cliente: configuração de cluster só com ele desligado. Editar um cluster ligado reinicia o cluster e
        derruba streams e tarefas em curso; um aceite genérico não basta para isso (AC8)."""
        if self.cfg["modo"] != "producao" or simulado or f.get("objeto_tipo") != "cluster":
            return []
        if estado.get("state") in ("RUNNING", "RESIZING", "PENDING", "RESTARTING"):
            return [motivo("cluster_ligado", "O cluster está ligado: na conta do cliente o app só altera cluster desligado. Combine a "
                                             "janela com os usuários e aplique com ele parado.",
                           "The cluster is running: on the customer account the app only changes stopped clusters. Agree on a "
                           "window with its users and apply while it is stopped.")]
        return []

    def _trava_demo(self, acao: Acao, estado: dict, simulado: bool) -> list[dict]:
        """MODO DEMO: só recursos criados pelo app de demo, marcados com les_demo=true."""
        if self.cfg["modo"] != "demo" or simulado:
            return []
        if str((acao.tags(estado) or {}).get(DEMO_TAG_KEY, "")).lower() != DEMO_TAG_VALUE:
            return [motivo("demo_tag", "Modo demo: o app só altera recursos criados pelo próprio demo (tag les_demo=true). "
                                       "Este objeto existe no workspace e não tem a tag.",
                           "Demo mode: the app only changes resources created by the demo itself (tag les_demo=true). "
                           "This object exists in the workspace and lacks the tag.")]
        return []

    # ---- dry-run ------------------------------------------------------------
    def dry_run(self, f: dict, params: dict, pessoa: dict) -> dict:
        disp = self.disponibilidade(f)
        if not disp["automatico"]:
            raise Blocked(disp["motivos"])
        acao = CATALOGO[f["acao"]["tipo"]]
        change_id = "les-" + uuid.uuid4().hex[:12]
        estado, simulado = self._estado(acao, f)
        bloqueios = self._trava_demo(acao, estado, simulado) + self._trava_cluster_ligado(acao, f, estado, simulado) \
            + acao.travas_estado(f, estado, simulado)
        depois = acao.planejar(f, estado, {**(params or {}), "_change_id": change_id})
        antes = {k: copy.deepcopy(estado.get(k)) for k in depois}
        risco = acao.risco
        duas = risco in (self.cfg["aprovacao"].get("duas_pessoas_riscos") or [])
        exige = duas or risco in (self.cfg["aprovacao"].get("aprovacao_obrigatoria_riscos") or [])
        ch = {
            "change_id": change_id, "finding_id": f["id"], "check_id": f["check_id"], "acao": acao.tipo, "risco": risco,
            "titulo": acao.titulo, "workspace_id": f["workspace_id"], "workspace_nome": f.get("workspace_nome"),
            "host": norm_host(f.get("workspace_url", "")), "objeto_tipo": f["objeto_tipo"], "objeto_id": f["objeto_id"],
            "objeto_nome": f["objeto_nome"], "modo": "automatico", "simulado": simulado,
            "estado": "bloqueada" if bloqueios else "proposta", "bloqueios": bloqueios,
            "antes": antes, "depois": depois, "diff": acao.diff(antes, depois), "estado_lido": _resumo_estado(estado),
            "impacto": acao.impacto(f, estado), "reinicia": acao.reinicia(estado), "reversao": acao.reversao_texto(antes),
            "params": {k: v for k, v in (params or {}).items() if not k.startswith("_")},
            "duas_pessoas": duas, "exige_aprovacao": exige, "solicitante": _p(pessoa), "aprovador": None, "executor": None,
            "numero_mudanca": None, "resultado": None, "criado_em": _now(), "user_agent": f"{USER_AGENT} change_id={change_id}",
            "mensagem_dono": PausarJob.mensagem_dono(f, estado, change_id) if acao.tipo == "pausar_job" else None,
            "finding": _finding_ref(f),
        }
        self.store.save_change(ch)
        self.store.audit("dry_run", pessoa=pessoa, change_id=change_id, finding_id=f["id"], modo="automatico",
                         detalhes={"acao": acao.tipo, "simulado": simulado, "diff": ch["diff"], "bloqueios": bloqueios})
        return ch

    # ---- confirmação e aprovação -----------------------------------------
    def _vigente(self, ch: dict) -> None:
        """O modo automático vale em todo passo (desligar corta também as propostas já feitas) e a proposta vence: o
        estado lido no dry-run envelhece."""
        if not config_mod.auto_enabled(self.cfg, ch["acao"]):
            raise Blocked([motivo("automatico_desligado", "O modo automático desta ação foi desligado depois do dry-run.",
                                  "Automatic mode for this action was turned off after the dry-run.")])
        try:
            idade_h = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(ch["criado_em"])).total_seconds() / 3600
        except (KeyError, ValueError, TypeError):
            idade_h = 0.0
        if idade_h > VALIDADE_PROPOSTA_H:
            raise Blocked([motivo("expirada", f"Proposta com mais de {VALIDADE_PROPOSTA_H} h: gere um novo dry-run.",
                                  f"Proposal older than {VALIDADE_PROPOSTA_H} h: create a new dry-run.")])

    def confirmar(self, change_id: str, pessoa: dict, numero_mudanca: str | None = None, aceite_reinicio: bool = False) -> dict:
        with self._lock:
            return self._confirmar(change_id, pessoa, numero_mudanca, aceite_reinicio)

    def _confirmar(self, change_id: str, pessoa: dict, numero_mudanca: str | None, aceite_reinicio: bool) -> dict:
        ch = self._get(change_id, ("proposta",))
        self._vigente(ch)
        if self.cfg["aprovacao"].get("exigir_numero_mudanca") and not (numero_mudanca or "").strip():
            raise ValueError("Informe o número da mudança (gestão de mudanças).")
        if pessoa.get("email") != ch["solicitante"]["email"]:
            raise PermissionError("Só quem pediu confirma a proposta; outra pessoa aprova pelo fluxo de aprovação.")
        if ch.get("reinicia") and not aceite_reinicio:
            raise ValueError("O cluster está ligado e vai reiniciar: confirme o aceite do reinício.")
        ch["numero_mudanca"] = (numero_mudanca or "").strip() or None
        if ch.get("exige_aprovacao") or ch["duas_pessoas"]:
            ch["estado"] = "aguardando_aprovacao"
            self.store.save_change(ch)
            self.store.audit("enviada_para_aprovacao", pessoa=pessoa, change_id=change_id, finding_id=ch["finding_id"], modo="automatico")
            return ch
        return self._executar(ch, aprovador=pessoa)

    def aprovar(self, change_id: str, pessoa: dict, papeis: set[str]) -> dict:
        # Um aprovador por vez: dois aprovando a mesma mudança ao mesmo tempo executariam duas vezes.
        with self._lock:
            return self._aprovar(change_id, pessoa, papeis)

    def _aprovar(self, change_id: str, pessoa: dict, papeis: set[str]) -> dict:
        ch = self._get(change_id, ("aguardando_aprovacao",))
        self._vigente(ch)
        if "aprovador" not in papeis:
            raise PermissionError("Só o grupo de aprovadores pode aprovar.")
        if ch["duas_pessoas"] and pessoa.get("email") == ch["solicitante"]["email"]:
            raise PermissionError("Regra de duas pessoas: quem aprova precisa ser diferente de quem pediu.")
        return self._executar(ch, aprovador=pessoa)

    def rejeitar(self, change_id: str, pessoa: dict) -> dict:
        ch = self._get(change_id, ("proposta", "aguardando_aprovacao"))
        ch["estado"] = "rejeitada"
        self.store.save_change(ch)
        self.store.audit("rejeitada", pessoa=pessoa, change_id=change_id, finding_id=ch["finding_id"], modo="automatico")
        return ch

    # ---- execução -------------------------------------------------------------
    def _exec_api(self, change_id: str) -> ApiAt:
        def call(host: str, method: str, path: str, **kw):
            return self.executor.api(host, method, path, change_id, **kw)
        return call

    def _executar(self, ch: dict, aprovador: dict) -> dict:
        acao = CATALOGO[ch["acao"]]
        f = ch["finding"]
        ch["aprovador"] = _p(aprovador)
        ch["executor"] = "simulado" if ch["simulado"] else (self.executor.client_id or "sp-executor")
        # Auditoria obrigatória ANTES de qualquer escrita: se não gravar, não executa.
        self.store.audit("aprovada", pessoa=aprovador, change_id=ch["change_id"], finding_id=ch["finding_id"], modo="automatico",
                         executor=ch["executor"], detalhes={"solicitante": ch["solicitante"], "numero_mudanca": ch["numero_mudanca"]})
        try:
            if ch["simulado"]:
                ch["resultado"] = tx("Simulado: objeto só existe nos dados sintéticos; nenhuma chamada de escrita foi feita.",
                                     "Simulated: the object exists only in synthetic data; no write call was made.")
            else:
                estado_agora, sim = self._estado(acao, f)
                bloqueios = self._trava_demo(acao, estado_agora, sim) + self._trava_cluster_ligado(acao, f, estado_agora, sim) \
                    + acao.travas_estado(f, estado_agora, sim)
                if sim or bloqueios:
                    raise Blocked(bloqueios or [motivo("sumiu", "O objeto não foi encontrado na releitura.", "Object not found on re-read.")])
                if any(estado_agora.get(k) != v for k, v in ch["antes"].items()):
                    raise Blocked([motivo("mudou", "O estado do objeto mudou desde o dry-run: gere um novo.",
                                          "The object state changed since the dry-run: create a new one.")])
                if acao.reinicia(estado_agora) and not ch.get("reinicia"):
                    raise Blocked([motivo("ligou", "O cluster ligou depois do dry-run e a mudança agora o reiniciaria: gere um novo "
                                                   "dry-run e aceite o reinício.",
                                          "The cluster started after the dry-run and the change would now restart it: create a new "
                                          "dry-run and accept the restart.")])
                ch["escrita_tentada"] = True  # daqui em diante pode ter escrito: uma falha ainda permite reverter
                acao.aplicar(self._exec_api(ch["change_id"]), ch["host"], f, ch["antes"], ch["depois"])
                depois_lido = acao.ler(self.read, ch["host"], f)
                if not acao.conferir(depois_lido, ch["depois"]):
                    raise DatabricksError(500, "A releitura não confirmou o novo estado.")
                ch["estado_apos"] = _resumo_estado(depois_lido)
                ch["resultado"] = tx("Aplicada e conferida na releitura.", "Applied and confirmed on re-read.")
            ch["estado"] = "aplicada"
            evento = "aplicada"
        except Blocked as b:
            ch["estado"], ch["bloqueios"], evento = "bloqueada", b.motivos, "bloqueada"
            ch["resultado"] = tx("Bloqueada na conferência antes de executar.", "Blocked by the pre-execution check.")
        except DatabricksError as e:
            ch["estado"], evento = "falhou", "falhou"
            ch["resultado"] = tx(f"Falhou: {e.message[:300]}", f"Failed: {e.message[:300]}")
        self.store.save_change(ch)
        self.store.audit(evento, pessoa=aprovador, change_id=ch["change_id"], finding_id=ch["finding_id"], modo="automatico",
                         executor=ch["executor"], detalhes={"simulado": ch["simulado"], "antes": ch["antes"], "depois": ch["depois"],
                                                            "resultado": ch["resultado"], "user_agent": ch["user_agent"]})
        return ch

    def reverter(self, change_id: str, pessoa: dict, papeis: set[str] | None = None) -> dict:
        with self._lock:
            return self._reverter(change_id, pessoa, papeis)

    def _reverter(self, change_id: str, pessoa: dict, papeis: set[str] | None) -> dict:
        ch = self._get(change_id, ("aplicada", "falhou"))
        if ch["estado"] == "falhou" and not ch.get("escrita_tentada"):
            raise ValueError("A mudança falhou antes de escrever: não há o que reverter.")
        envolvidos = {(ch.get("solicitante") or {}).get("email"), (ch.get("aprovador") or {}).get("email")}
        if papeis is not None and pessoa.get("email") not in envolvidos and not ({"aprovador", "admin"} & set(papeis)):
            raise PermissionError("Só quem pediu, quem aprovou, um aprovador ou um admin reverte a mudança.")
        acao = CATALOGO[ch["acao"]]
        f = ch["finding"]
        self.store.audit("reversao_solicitada", pessoa=pessoa, change_id=change_id, finding_id=ch["finding_id"], modo="automatico",
                         executor=ch["executor"])
        try:
            if not ch["simulado"]:
                estado_agora, sim = self._estado(acao, f)
                bloqueios = self._trava_demo(acao, estado_agora, sim)
                if sim or bloqueios:
                    raise Blocked(bloqueios or [motivo("sumiu", "Objeto não encontrado.", "Object not found.")])
                # Deriva: o dono mudou o objeto depois da aplicação. Voltar o "antes" apagaria o que ele fez.
                if ch["estado"] == "aplicada" and not acao.conferir(estado_agora, ch["depois"]):
                    raise Blocked([motivo("mudou_depois", "O objeto mudou depois da aplicação: reverter apagaria a mudança feita por "
                                                          "outra pessoa. Reverta à mão, conferindo o estado atual.",
                                          "The object changed after the change was applied: rolling back would erase someone else's "
                                          "change. Roll back by hand, checking the current state.")])
                acao.reverter(self._exec_api(change_id), ch["host"], f, ch["antes"], ch["depois"])
                ch["estado_apos_reversao"] = _resumo_estado(acao.ler(self.read, ch["host"], f))
            ch["estado"] = "revertida"
            ch["revertido_por"] = _p(pessoa)
            ch["resultado"] = tx("Revertida: estado anterior restaurado.", "Rolled back: previous state restored.") if not ch["simulado"] \
                else tx("Reversão simulada.", "Simulated rollback.")
            evento = "revertida"
        except (Blocked, DatabricksError) as e:
            evento = "reversao_falhou"
            ch["resultado"] = tx(f"Reversão falhou: {e}", f"Rollback failed: {e}")
        self.store.save_change(ch)
        self.store.audit(evento, pessoa=pessoa, change_id=change_id, finding_id=ch["finding_id"], modo="automatico",
                         executor=ch["executor"], detalhes={"antes": ch["antes"], "simulado": ch["simulado"]})
        return ch

    def _get(self, change_id: str, estados: tuple[str, ...]) -> dict:
        ch = self.store.get_change(change_id)
        if not ch:
            raise KeyError(f"Mudança {change_id} não encontrada.")
        if ch["estado"] not in estados:
            raise ValueError(f"Mudança em estado '{ch['estado']}'; esperado: {', '.join(estados)}.")
        return ch


def _p(pessoa: dict | None) -> dict | None:
    return {"email": pessoa.get("email", ""), "id": pessoa.get("id", "")} if pessoa else None


_ARRAYS_JOB = ("tasks", "job_clusters", "parameters", "environments")


VALIDADE_PROPOSTA_H = 24  # horas entre o dry-run e a confirmação ou aprovação


def jobs_get(api: ApiAt, host: str, job_id: Any) -> dict:
    """jobs/get 2.2 com todas as páginas: a API pagina tasks, job_clusters, parameters e environments acima de 100,
    e um jobs/reset com só a primeira página apagaria o resto do job."""
    j = api(host, "GET", "/api/2.2/jobs/get", params={"job_id": job_id})
    s = j.setdefault("settings", {})
    token, voltas = j.get("next_page_token"), 0
    while token and voltas < 100:
        prox = api(host, "GET", "/api/2.2/jobs/get", params={"job_id": job_id, "page_token": token})
        for k in _ARRAYS_JOB:
            if (prox.get("settings") or {}).get(k):
                s[k] = (s.get(k) or []) + prox["settings"][k]
        token, voltas = prox.get("next_page_token"), voltas + 1
    j.pop("next_page_token", None)
    return j


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _resumo_estado(e: dict) -> dict:
    return {k: v for k, v in e.items() if k != "ultimas_execucoes" and not k.startswith("_")} | (
        {"ultimas_execucoes": e["ultimas_execucoes"][:5]} if e.get("ultimas_execucoes") else {})


def _finding_ref(f: dict) -> dict:
    keep = ("id", "check_id", "workspace_id", "workspace_nome", "workspace_url", "objeto_tipo", "objeto_id", "objeto_nome",
            "acao", "travas", "extra", "titulo")
    return {k: f.get(k) for k in keep}
